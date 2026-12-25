"""Copy an agent's memory folder to its home on a relaunch (spec: docs/specs/fleet-config.md, Memory Copy).

The copy only adds files. It never changes a source, never replaces a file at the target, and never raises for
a file it cannot copy, because the relaunch must go on without it.
"""

from __future__ import annotations

import os
import shutil
from dataclasses import dataclass, field
from pathlib import Path

from . import session_move
from .agent_target import Target
from .herdr import Seat


@dataclass(frozen=True)
class Copy:
    """The memory folders to copy from, in order, and the one the kind reads for the home."""

    sources: tuple[Path, ...]
    target: Path

    def shown(self) -> dict:
        """Return the folders for a report."""
        return {"from": [str(source) for source in self.sources], "to": str(self.target)}


@dataclass
class Result:
    """What one copy did: files added, files kept at the target, and paths that could not be copied."""

    copied: int = 0
    kept: list[str] = field(default_factory=list)
    failed: list[str] = field(default_factory=list)

    def shown(self) -> dict:
        """Return the counts for a report, with the lists that are not empty."""
        lists = {"kept": self.kept, "failed": self.failed}
        return {"copied": self.copied, **{key: value for key, value in lists.items() if value}}


def preview(io, target: Target, live: Seat, *, source: str | None) -> dict:
    """Return the folders of the copy a dry run shows, or nothing when there is none."""
    plan = _for_seat(io, target, live, Path(source) if source else None)
    return plan.shown() if plan else {}


def carry(io, target: Target, live: Seat, *, source: Path | None) -> dict:
    """Copy the memory once the agent is offline and return its report. A problem is a note, never a stop.

    source is the folder the session was moved from, when it was moved.
    """
    plan = _for_seat(io, target, live, source)
    if plan is None:
        return {}
    done = run(plan)
    if done.kept:
        print(f"Note: memory files already in {plan.target} were kept, and differ from the old ones: "
              f"{', '.join(done.kept)}", file=io.err)
    if done.failed:
        print(f"Note: some memory was not copied to {plan.target}; the old files are unchanged, so copy them by "
              f"hand: {', '.join(done.failed)}", file=io.err)
    return {"memory": {**plan.shown(), **done.shown()}}


def _for_seat(io, target: Target, live: Seat, transcripts: Path | None) -> Copy | None:
    """Return the copy for this seat. Another kind's memory is not this kind's, so a kind change has none."""
    if live.kind.casefold() != str(target.entry.get("kind") or "").casefold():
        return None
    return planned(target.spec, io.home, live.cwd, target.home, transcripts=transcripts)


def planned(spec: dict, user_home: Path, cwd: str, home: Path, *, transcripts: Path | None = None) -> Copy | None:
    """Return the copy a relaunch from cwd into home needs, or None when there is nothing to copy.

    transcripts is the folder the session is moved from, when it is known.
    """
    files = spec.get("session_files") or {}
    name = files.get("memory")
    if not name or not cwd:
        return None
    target = _folder(files, user_home, home)
    found = [_folder(files, user_home, Path(cwd)), *([transcripts / name] if transcripts else [])]
    sources = tuple(source for source in dict.fromkeys(found)
                    if source.is_dir() and source.resolve() != target.resolve())
    return Copy(sources, target) if sources else None


def run(plan: Copy) -> Result:
    """Copy each source in order. The first source that has a file wins over a later one."""
    result = Result()
    for source in plan.sources:
        _copy_tree(source, plan.target, result)
    return result


def project_root(folder: Path) -> Path:
    """Return the folder a kind files memory by: the main checkout of folder's git repository, else folder."""
    start = Path(folder).resolve()
    for root in (start, *start.parents):
        mark = root / ".git"
        if mark.exists():
            return _main_checkout(root, mark)
    return start


def _main_checkout(root: Path, mark: Path) -> Path:
    """Return the main checkout for a linked worktree's root, and root for any other checkout."""
    if not mark.is_file():
        return root
    try:
        text = mark.read_text(encoding="utf-8").strip()
    except (OSError, UnicodeDecodeError):
        return root
    # A linked worktree's .git file names <main>/.git/worktrees/<name>; a submodule's names .git/modules/<name>.
    git = (root / text.removeprefix("gitdir:").strip()).resolve()
    if git.parent.name == "worktrees" and git.parent.parent.name == ".git":
        return git.parent.parent.parent
    return root


def _folder(files: dict, user_home: Path, folder: Path) -> Path:
    return session_move.transcripts_folder(files, user_home, project_root(folder)) / files["memory"]


def _copy_tree(source: Path, target: Path, result: Result) -> None:
    def unreadable(error: OSError) -> None:
        result.failed.append(f"{error.filename}: {error.strerror}")

    for folder, folders, names in os.walk(source, onerror=unreadable):
        here = Path(folder)
        links = [name for name in folders if (here / name).is_symlink()]
        for name in sorted([*names, *links]):
            path = here / name
            if path.is_symlink() or not path.is_file():
                result.failed.append(f"{path}: not a regular file")
                continue
            _copy_file(path, target / path.relative_to(source), result)


def _copy_file(source: Path, target: Path, result: Result) -> None:
    """Create target from source. A target that exists is kept, and is reported when it differs."""
    try:
        content = source.read_bytes()
        target.parent.mkdir(parents=True, exist_ok=True)
        if target.is_symlink() or target.exists():
            if not target.is_file() or target.read_bytes() != content:
                result.kept.append(str(target))
            return
        if _create(source, target, content):
            result.copied += 1
        else:
            result.kept.append(str(target))
    except OSError as error:
        result.failed.append(f"{source}: {error.strerror or error}")


def _create(source: Path, target: Path, content: bytes) -> bool:
    """Write a new file, or return False when another process made one first. A failed write leaves no file."""
    try:
        descriptor = os.open(target, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    except FileExistsError:
        return False
    with os.fdopen(descriptor, "wb") as stream:
        try:
            stream.write(content)
            stream.flush()
        except OSError:
            target.unlink(missing_ok=True)
            raise
    shutil.copystat(source, target)
    return True

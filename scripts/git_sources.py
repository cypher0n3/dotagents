"""Clone and update the git repositories behind `url:` external skill sources.

scripts/external_skills.py imports this module; see docs/specs/external-skills.md, "Git Sources".
Standard library only. Nothing here runs code from a clone: git is called with fixed arguments,
hooks and submodules are off, and the protocols are limited to the ones the specification allows.
"""

from __future__ import annotations

import os
import re
import shutil
import subprocess
from collections.abc import Callable, Iterable, Mapping
from pathlib import Path, PurePosixPath
from typing import Any
from urllib.parse import urlsplit

# A git call that takes longer than this many seconds is stopped; it protects the install from a hung server.
GIT_TIMEOUT = 600
ALLOWED_PROTOCOLS = "file:https:ssh"
URL_SCHEMES = ("https", "ssh", "file")
SCP_URL = re.compile(r"[A-Za-z0-9._-]+@[A-Za-z0-9.-]+:[^\s:][^\s]*")
CLONE_NAME = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]*")
REF = re.compile(r"[A-Za-z0-9_][A-Za-z0-9._/-]*")
COMMIT = re.compile(r"[0-9a-f]{7,40}")
USERINFO = re.compile(r"://[^/@\s]*@")
UNSAFE = re.compile("[\x00-\x20\x7f-\x9f]")


CLONE_DIR_ENV = "DOTAGENTS_EXTERNAL_DIR"


class GitError(Exception):
    """A git call that failed; the message is one short line."""


def url_error(url: str) -> str | None:
    """Return why the URL is not allowed, or None.

    Allowed: https://, ssh://, file://, and the scp form user@host:path.
    A password is refused everywhere, and so is any user name on https:// and file://, because a token
    can sit in the user name slot. Only ssh:// and the scp form may name a user.
    """
    if UNSAFE.search(url) or url.startswith("-"):
        return "'url' must be one word and must not start with a hyphen"
    if SCP_URL.fullmatch(url):
        return None
    parts = urlsplit(url)
    if parts.scheme not in URL_SCHEMES:
        return f"'url' must start with {', '.join(scheme + '://' for scheme in URL_SCHEMES)} or be user@host:path"
    if parts.password is not None or (parts.scheme != "ssh" and "@" in parts.netloc):
        return "'url' must not contain a user name or password; use an ssh key or a git credential helper"
    return None


def redact(text: str) -> str:
    """Return text with the user name and password of any scheme://user:password@host URL removed."""
    return USERINFO.sub("://", text)


def ref_error(ref: str) -> str | None:
    """Return why the ref is not a plain branch, tag, or commit name, or None."""
    if not REF.fullmatch(ref) or ".." in ref or ref.endswith(("/", ".lock", ".")) or "//" in ref:
        return "'ref' must be a branch, tag, or commit name of letters, digits, '.', '_', '-', and '/'"
    return None


def subdir_error(subdir: str) -> str | None:
    """Return why the subdir is not a plain relative folder inside the clone, or None."""
    path = PurePosixPath(subdir)
    if UNSAFE.search(subdir) or "\\" in subdir or path.is_absolute() or ".." in path.parts:
        return "'subdir' must be a relative folder inside the repository, with no '..'"
    return None


def data_root() -> Path:
    """Return the default folder for clones: ${XDG_DATA_HOME:-~/.local/share}/dotagents/external."""
    xdg = os.environ.get("XDG_DATA_HOME", "").strip()
    return (Path(xdg) if xdg else Path.home() / ".local" / "share") / "dotagents" / "external"


def git_env() -> dict[str, str]:
    """Return the environment for a git call: never prompt, and allow only the listed protocols."""
    env = dict(os.environ)
    env.update(GIT_TERMINAL_PROMPT="0", GIT_ALLOW_PROTOCOL=ALLOWED_PROTOCOLS)
    env.setdefault("GIT_SSH_COMMAND", "ssh -o BatchMode=yes")
    return env


def run_git(*args: str, cwd: Path | None = None) -> str:
    """Run git with hooks, submodules, and the file monitor off, and return its output; raise GitError."""
    command = ["git", "-c", f"core.hooksPath={os.devnull}", "-c", "core.fsmonitor=false",
               "-c", "submodule.recurse=false", *args]
    try:
        result = subprocess.run(command, cwd=cwd, env=git_env(), capture_output=True, text=True,
                                check=False, timeout=GIT_TIMEOUT)
    except OSError as error:
        raise GitError(str(error)) from error
    except subprocess.TimeoutExpired as error:
        raise GitError(f"git {args[0]} took longer than {GIT_TIMEOUT} seconds") from error
    if result.returncode:
        lines = [line.strip() for line in result.stderr.splitlines() if line.strip()]
        lines = lines or [line.strip() for line in result.stdout.splitlines() if line.strip()]
        raise GitError(redact(" ".join(lines[-3:]) or f"git {args[0]} exited with status {result.returncode}"))
    return result.stdout.strip()


def resolve_target(clone: Path, ref: str) -> tuple[str, str]:
    """Return the commit to check out and its kind: branch, tag, or commit.

    A branch wins over a tag of the same name. Without a ref the remote's default branch is used.
    """
    if not ref:
        return run_git("rev-parse", "--verify", "--quiet", "refs/remotes/origin/HEAD^{commit}", cwd=clone), "branch"
    candidates = [(f"refs/remotes/origin/{ref}", "branch"), (f"refs/tags/{ref}", "tag")]
    if COMMIT.fullmatch(ref):
        candidates.append((ref, "commit"))
    for name, kind in candidates:
        try:
            return run_git("rev-parse", "--verify", "--quiet", f"{name}^{{commit}}", cwd=clone), kind
        except GitError:
            continue
    raise GitError(f"the repository has no branch, tag, or commit named '{ref}'")


def sync(url: str, ref: str, clone: Path) -> str:
    """Clone the repository when there is no clone, else fetch, then check out the wanted commit detached.

    A branch moves only forward: a branch that no longer contains the checked-out commit is an error,
    and so is a clone of another repository. Raises GitError, leaving any earlier clone as it was.
    Returns a one-line report when the checkout moved from an earlier commit, else an empty string.
    """
    fresh = not os.path.lexists(clone)
    try:
        if fresh:
            clone.parent.mkdir(parents=True, exist_ok=True)
            run_git("clone", "--quiet", "--no-recurse-submodules", "--", url, str(clone))
        elif not (clone / ".git").exists():
            raise GitError(f"{clone} is not a git clone; delete it to let the installer clone again")
        else:
            origin = run_git("remote", "get-url", "origin", cwd=clone)
            if origin != url:
                raise GitError(f"{clone} is a clone of {redact(origin)}, not {url}; delete it to let the installer"
                               " clone again")
            run_git("fetch", "--force", "--prune", "--no-recurse-submodules", "origin",
                    "+refs/heads/*:refs/remotes/origin/*", "+refs/tags/*:refs/tags/*", cwd=clone)
            if not ref:
                # Follow a renamed default branch; --prune just removed the old one.
                run_git("remote", "set-head", "origin", "--auto", cwd=clone)
        target, kind = resolve_target(clone, ref)
        head = run_git("rev-parse", "HEAD", cwd=clone)
        if head != target:
            if kind == "branch" and not fresh and not is_ancestor(clone, head, target):
                raise GitError(f"the branch no longer contains the checked-out commit {head[:12]};"
                               f" delete {clone} to clone again")
            run_git("checkout", "--quiet", "--detach", target, cwd=clone)
            return "" if fresh else move_report(clone, head, target)
        return ""
    except GitError:
        if fresh:
            shutil.rmtree(clone, ignore_errors=True)
        raise


def move_report(clone: Path, old: str, new: str) -> str:
    """Return the one-line report of a checkout that moved from old to new, with short hashes.

    A move forward reads "<old> -> <new>: N commits, newest: <subject>", where N is the commits of the new
    checkout that the old one lacks. When the old commit is not an ancestor of the new one, it reads
    "<old> -> <new>: not a fast-forward: rewound, M commits dropped", where M is the commits only the old one has.
    The subject is redacted first and then cut at 100 characters. When git fails, the report has the hashes only,
    because the checkout has already moved.
    """
    head = f"{old[:9]} -> {new[:9]}"
    try:
        if not is_ancestor(clone, old, new):
            dropped = run_git("rev-list", "--count", f"{new}..{old}", cwd=clone)
            return f"{head}: not a fast-forward: rewound, {dropped} commit{'' if dropped == '1' else 's'} dropped"
        count = run_git("rev-list", "--count", f"{old}..{new}", cwd=clone)
        subject = redact(run_git("log", "-1", "--format=%s", new, cwd=clone))
    except GitError:
        return head
    return f"{head}: {count} commit{'' if count == '1' else 's'}, newest: {subject[:100]}"


def is_ancestor(clone: Path, head: str, target: str) -> bool:
    """Return whether the checked-out commit is an ancestor of the commit to check out."""
    try:
        run_git("merge-base", "--is-ancestor", head, target, cwd=clone)
    except GitError:
        return False
    return True


def url_source_errors(entry: dict, where: str) -> list[str]:
    """Return every problem with the keys that only a `url:` source has."""
    errors = []
    checks = (("url", url_error), ("ref", ref_error), ("subdir", subdir_error))
    for key, check in checks:
        if key not in entry:
            continue
        if not isinstance(entry[key], str) or not entry[key]:
            errors.append(f"{where}: '{key}' must be a string")
        elif problem := check(entry[key]):
            errors.append(f"{where}: {problem}")
    name = entry.get("name")
    if isinstance(name, str) and name and not CLONE_NAME.fullmatch(name):
        errors.append(f"{where}: 'name' of a 'url' source names its clone folder, so it must start with a letter or"
                      " digit and have only letters, digits, '.', '_', and '-'")
    return errors


def clone_root(data: dict, environ: Mapping[str, str], expand: Callable[[str], Path], where: str,
               errors: list[str]) -> Path:
    """Return the folder the clones go in: the environment variable, then the file's clone_dir, then the default."""
    configured = data.get("clone_dir", "")
    if not isinstance(configured, str) or ("clone_dir" in data and not configured):
        errors.append(f"{where}: 'clone_dir' must be a folder name")
        configured = ""
    raw = environ.get(CLONE_DIR_ENV, "").strip() or configured
    return expand(raw) if raw else data_root()


def inside(path: Path, folder: Path) -> bool:
    """Return whether path, with links followed, is inside folder, also with links followed."""
    return Path(os.path.realpath(path)).is_relative_to(os.path.realpath(folder))


def update_clones(sources: Iterable[Any], warnings: list[str], notes: list[str], fetch: bool) -> None:
    """Clone or update the repository of each source that has a clone, or say what is missing when fetch is false.

    A source is a Source of external_skills.py.

    A failure is a warning, and an earlier clone stays in use. A checkout that moved is a note.
    """
    for source in sources:
        if source.clone is None:
            continue
        if not fetch:
            if not source.clone.exists():
                warnings.append(f"source {source.name}: {source.url} would be cloned to {source.clone}")
            continue
        try:
            moved = sync(source.url, source.ref, source.clone)
            if moved:
                notes.append(f"source {source.name}: updated {moved}")
        except GitError as error:
            kept = "; the earlier clone stays in use" if source.clone.is_dir() else "; the source is skipped"
            warnings.append(f"source {source.name}: could not update {source.url}: {error}{kept}")

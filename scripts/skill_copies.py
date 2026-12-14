"""The renamed copies of external skills in skills/: building, recognizing, and deleting them.

scripts/external_skills.py imports this module; see docs/draft_specs/external-skills.md,
"Stale External Skills". Standard library only.
"""

from __future__ import annotations

import errno
import hashlib
import importlib
import os
import shutil
import sys
import tempfile
from pathlib import Path

if str(Path(__file__).resolve().parent) not in sys.path:
    sys.path.insert(0, str(Path(__file__).resolve().parent))
private_skills = importlib.import_module("private_skills")
is_link, link_target = private_skills.is_link, private_skills.link_target
is_stray, contents = private_skills.is_stray, private_skills.contents

# A copy holds this file with its source, its installed name, and a digest of its contents, so a later
# install can tell an untouched copy of its own from one the user copied, renamed, or edited.
COPY_MARKER = ".dotagents-external-copy"


class CopyError(Exception):
    """A skill that cannot be installed as a renamed copy."""


def entry_kind(path: Path) -> str:
    """Classify a skills/ entry as missing, link, copy, or other; a folder of stray files counts as missing."""
    if is_link(path):
        return "link"
    if not os.path.lexists(path):
        return "missing"
    if (path / COPY_MARKER).is_file():
        return "copy"
    return "missing" if private_skills.is_leftover(path) else "other"


def copy_digest(folder: Path) -> str:
    """Return a digest of a copy's files, folders, and links, without its marker and Python's cached bytecode.

    Stray files, and folders without any other file, do not count.
    """
    digest = hashlib.sha256()
    for parent, folders, files in os.walk(folder):
        folders.sort()
        for name in sorted([*folders, *files]):
            path = Path(parent) / name
            cached = name.endswith(".pyc") and path.parent.name == "__pycache__" and path.is_file()
            if path == folder / COPY_MARKER or cached or (name == "__pycache__" and path.is_dir()):
                continue
            if is_stray(path) or (path.is_dir() and not is_link(path) and not contents(path)[1]):
                continue
            if is_link(path):
                kind, content = b"link", os.fsencode(link_target(path))
            elif path.is_dir():
                kind, content = b"folder", b""
            else:
                kind, content = b"file", path.read_bytes()
            for part in (kind, os.fsencode(path.relative_to(folder).as_posix()), content):
                digest.update(b"%d:" % len(part) + part)
    return digest.hexdigest()


def is_untouched(copy: Path) -> bool:
    """Return whether an installer-made copy still has the name and the contents it was installed with."""
    try:
        recorded = (copy / COPY_MARKER).read_text(encoding="utf-8").splitlines()[1:]
        return recorded == [f"name: {copy.name}", f"contents: {copy_digest(copy)}"]
    except (OSError, UnicodeDecodeError):
        return False


def rename_skill(skill_file: Path, name: str) -> None:
    """Set the front matter `name:` of a SKILL.md to the given name; raise CopyError without front matter.

    A SKILL.md that is a link becomes a file, so its target is never written.
    """
    lines = skill_file.read_text(encoding="utf-8").split("\n")
    if lines[0].strip() != "---":
        raise CopyError(f"{skill_file} has no front matter, so it cannot be renamed")
    end = next((index for index, line in enumerate(lines[1:], start=1) if line.strip() == "---"), len(lines))
    names = [index for index in range(1, end) if lines[index].startswith("name:")]
    if names:
        lines[names[0]] = f"name: {name}"
    else:
        lines.insert(1, f"name: {name}")
    private_skills.discard(skill_file)
    skill_file.write_text("\n".join(lines), encoding="utf-8")


def make_staging(skills_dir: Path, name: str) -> Path:
    """Return a new folder under .cache/, which git ignores and which is normally on the filesystem of skills/."""
    cache = skills_dir.parent / ".cache" / "external-skills"
    cache.mkdir(parents=True, exist_ok=True)
    return Path(tempfile.mkdtemp(prefix=f"{name}.", dir=cache))


def describe(error: OSError) -> str:
    """Return the error's text, or the remedy when skills/ and .cache/ cannot exchange folders."""
    return ".cache/ must be on the same filesystem as skills/" if error.errno == errno.EXDEV else str(error)


def install_copy(skills_dir: Path, name: str, source: Path) -> None:
    """Copy a source skill to skills/<name>, renamed and marked, replacing an earlier copy only once complete."""
    destination = skills_dir / name
    if entry_kind(destination) not in ("missing", "copy"):
        raise CopyError(f"{destination} exists and is not an installer-made copy")
    if entry_kind(destination) == "copy" and not is_untouched(destination):
        raise CopyError(f"{destination} was changed since it was installed; not replaced")
    staging = None
    try:
        staging = make_staging(skills_dir, name)
        built = staging / "new"
        shutil.copytree(source, built, symlinks=True, ignore=private_skills.stray_names)
        private_skills.report_omitted(source)
        private_skills.make_writable(built)
        rename_skill(built / "SKILL.md", name)
        private_skills.discard(built / COPY_MARKER)
        (built / COPY_MARKER).write_text(f"{source}\nname: {name}\ncontents: {copy_digest(built)}\n",
                                         encoding="utf-8")
        private_skills.replace_copy(skills_dir.parent, destination, staging)
    except UnicodeDecodeError as error:
        raise CopyError(f"copying {source} to {destination} failed: {error}") from error
    except OSError as error:
        raise CopyError(f"copying {source} to {destination} failed: {describe(error)}") from error
    finally:
        if staging:
            shutil.rmtree(staging, ignore_errors=True)


def remove_copy(skills_dir: Path, name: str) -> None:
    """Delete an installer-made copy; shutil.rmtree removes links inside it without following them.

    It is moved out of skills/ first, so a deletion that fails halfway leaves no partial copy there.
    Its stray files stay in skills/<name>.
    """
    path = skills_dir / name
    if entry_kind(path) != "copy":
        raise CopyError(f"{path} is not an installer-made copy; not removed")
    if not is_untouched(path):
        raise CopyError(f"{path} was changed since it was installed; not removed")
    staging = None
    try:
        staging = make_staging(skills_dir, name)
        private_skills.replace_copy(skills_dir.parent, path, staging)
    except OSError as error:
        raise CopyError(f"removing {path} failed: {describe(error)}") from error
    finally:
        if staging:
            shutil.rmtree(staging, ignore_errors=True)


def make_way(skills_dir: Path, name: str) -> None:
    """Move a folder of stray files out of the place of a link that is about to be made."""
    path = skills_dir / name
    if not private_skills.is_leftover(path):
        raise CopyError(f"{path} exists; not replaced by a link")
    try:
        path.rename(private_skills.keep_folder(skills_dir.parent, name) / name)
    except OSError as error:
        raise CopyError(f"moving {path} failed: {describe(error)}") from error

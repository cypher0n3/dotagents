#!/usr/bin/env python3
"""Private skills: overrides, addenda, merged copies, and Xorc native-root links.

scripts/external_skills.py imports this module; see docs/specs/private-forks.md.
A folder under private-skills/ named like a tracked skill overrides it with a full
SKILL.md, or extends it with a SKILL.addendum.md that is merged into a generated
copy under .cache/private-skills/. Standard library only.
"""

from __future__ import annotations

import contextlib
import importlib
import os
import re
import shutil
import sys
import tempfile
from dataclasses import dataclass, field
from pathlib import Path

CI_SCRIPTS = str(Path(__file__).resolve().parent.parent / ".ci_scripts")
if CI_SCRIPTS not in sys.path:
    sys.path.insert(0, CI_SCRIPTS)
tracked_skills = importlib.import_module("tracked_skills")
is_stray, list_entries = tracked_skills.is_stray, tracked_skills.list_entries

PRIVATE_DIR = "private-skills"
CACHE_DIR = Path(".cache") / "private-skills"
# Stray files of a copy that have no place in its replacement are moved here, never deleted.
KEPT_DIR = Path(".cache") / "kept-files"
SKILL_FILE = "SKILL.md"
ADDENDUM_FILE = "SKILL.addendum.md"
ADDENDUM_HEADING = "## Private Addendum"
# A merged copy holds this file, naming the tracked and private folders, so stale cleanup knows it made the copy.
COPY_MARKER = ".dotagents-generated-copy"
FENCE = re.compile(r"^\s{0,3}(`{3,}|~{3,})")
HEADING = re.compile(r"^(#{1,6})(\s|$)")


class BuildError(Exception):
    """A private folder that cannot be built into a merged copy."""


@dataclass
class PrivatePlan:
    """What the private-skills folder contributes, beyond ordinary skills."""

    overrides: dict[str, Path] = field(default_factory=dict)
    extends: dict[str, Path] = field(default_factory=dict)
    problems: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)
    # Every folder named like a tracked skill, whatever its mode; the ordinary clash rules skip them.
    handled: set[str] = field(default_factory=set)
    # Tracked names whose private folder has a problem; whatever is linked for them now stays.
    held: set[str] = field(default_factory=set)

    def targets(self, repo: Path) -> dict[str, Path]:
        """Return each overridden or extended name with the folder its tool links point at."""
        targets = dict(self.overrides)
        targets.update({name: cache_path(repo, name) for name in self.extends})
        return dict(sorted(targets.items()))


def is_link(path: Path) -> bool:
    """Return whether a path is a symbolic link or, on Windows, a directory junction."""
    is_junction = getattr(os.path, "isjunction", lambda _path: False)
    return path.is_symlink() or is_junction(path)


def link_target(path: Path) -> str:
    """Return a link's direct target, without the prefix Windows adds to a junction's."""
    target = os.readlink(path)
    return target[4:] if target.startswith("\\\\?\\") else target


def own_targets(repo: Path, name: str) -> set[str]:
    """Return the targets the installer gives a link of this name: the private folder or the merged copy.

    Both are named through the path the installer ran from, which can be a link to the clone.
    """
    roots = (repo, Path(os.path.realpath(repo)))
    return {str(root / folder / name) for root in roots for folder in (PRIVATE_DIR, CACHE_DIR)}


def cache_path(repo: Path, name: str) -> Path:
    """Return the merged copy's folder for a skill name."""
    return repo / CACHE_DIR / name


def front_matter_present(text: str) -> bool:
    """Return whether the text opens with a front matter fence."""
    return text.split("\n", 1)[0].strip() == "---"


def addendum_body(text: str, where: str) -> list[str]:
    """Return the addendum's lines without its H1, headings demoted one level; raise BuildError when invalid."""
    if front_matter_present(text):
        raise BuildError(f"{where} opens with front matter, which an addendum must not have")
    lines = text.splitlines()
    first = next((index for index, line in enumerate(lines) if line.strip()), None)
    if first is None or not lines[first].startswith("# "):
        raise BuildError(f"{where} must begin with one H1 line")
    body: list[str] = []
    fence = ""
    for line in lines[first + 1:]:
        match = FENCE.match(line)
        if match and (not fence or match.group(1).startswith(fence)):
            fence = "" if fence else match.group(1)[:3]
        heading = None if fence or match else HEADING.match(line)
        if heading and len(heading.group(1)) == 1:
            raise BuildError(f"{where} has a second H1 line: {line}")
        body.append("#" + line if heading else line)
    while body and not body[0].strip():
        body.pop(0)
    return body


def merged_skill_text(tracked_text: str, addendum_text: str, where: str) -> str:
    """Return the tracked SKILL.md followed by the fixed heading and the demoted addendum."""
    body = addendum_body(addendum_text, where)
    return "\n".join([tracked_text.rstrip("\n"), "", ADDENDUM_HEADING, "", *body]).rstrip("\n") + "\n"


def check_extendable(tracked: Path) -> str | None:
    """Return why the tracked skill cannot be extended, or None when it can."""
    skill_file = tracked / SKILL_FILE
    if not skill_file.is_file():
        return f"{tracked} has no {SKILL_FILE}, so it cannot be extended"
    if not front_matter_present(skill_file.read_text(encoding="utf-8")):
        return f"{skill_file} has no front matter, so it cannot be extended"
    return None


def classify(folder: Path, tracked: bool) -> str:
    """Return the folder's mode by the closed rule: override, extend, skill, both, orphan, empty, or none."""
    has_skill = (folder / SKILL_FILE).is_file()
    has_addendum = (folder / ADDENDUM_FILE).is_file()
    if has_skill and has_addendum and tracked:
        return "both"
    if has_addendum and not has_skill:
        return "extend" if tracked else "orphan"
    if has_skill:
        return "override" if tracked else "skill"
    if tracked and contents(folder)[1]:
        return "empty"
    return "none"


def plan_private(repo: Path, folder: Path, tracked: set[str], exclude: frozenset[str]) -> PrivatePlan:
    """Sort the private folder's tracked-name entries into overrides, addenda, and problems."""
    plan = PrivatePlan()
    for entry in list_entries(folder):
        if not entry.is_dir() or entry.name in exclude or entry.name.startswith((".", "_")):
            continue
        if entry.name in tracked:
            plan.handled.add(entry.name)
        try:
            plan_folder(plan, repo, entry, entry.name in tracked)
        except (OSError, UnicodeDecodeError) as error:
            # One unreadable folder never stops the others.
            plan.problems.append(f"{PRIVATE_DIR}/{entry.name} cannot be read: {error}; skipped")
            plan.held.add(entry.name)
    plan.held &= tracked
    return plan


def plan_folder(plan: PrivatePlan, repo: Path, entry: Path, tracked: bool) -> None:
    """Add one private folder to the plan."""
    mode = classify(entry, tracked)
    shown = f"{PRIVATE_DIR}/{entry.name}"
    if mode == "both":
        plan.problems.append(f"{shown} has both {SKILL_FILE} and {ADDENDUM_FILE}; skipped")
        plan.held.add(entry.name)
    elif mode == "orphan":
        plan.problems.append(f"{shown}/{ADDENDUM_FILE} extends no tracked skill; skipped")
    elif mode == "empty":
        plan.warnings.append(f"{shown} has neither {SKILL_FILE} nor {ADDENDUM_FILE}; ignored")
    elif mode == "override":
        plan.overrides[entry.name] = entry
    elif mode == "extend":
        add_extend(plan, repo, entry)


def add_extend(plan: PrivatePlan, repo: Path, entry: Path) -> None:
    """Record an addendum, or the reason it cannot be built."""
    reason = check_extendable(repo / "skills" / entry.name)
    if reason:
        plan.warnings.append(f"{reason}; {PRIVATE_DIR}/{entry.name} skipped")
        plan.held.add(entry.name)
        return
    addendum = entry / ADDENDUM_FILE
    try:
        addendum_body(addendum.read_text(encoding="utf-8"), f"{PRIVATE_DIR}/{entry.name}/{ADDENDUM_FILE}")
    except BuildError as error:
        plan.problems.append(f"{error}; skipped")
        plan.held.add(entry.name)
        return
    plan.extends[entry.name] = entry


def discard(path: Path) -> None:
    """Delete a path of a staged copy, without following a link."""
    if is_link(path) or path.is_file():
        path.unlink()
    elif path.is_dir():
        shutil.rmtree(path)


def clear_the_way(private: Path, tracked: Path, built: Path) -> None:
    """Make every path the private folder overlays a plain one in the staged copy.

    The copy keeps the tracked skill's links, and writing through one would change its target, so
    a linked folder that receives private files is replaced by a copy of what it links to.
    """
    for folder, names, files in os.walk(private):
        for name in [*names, *files]:
            source = Path(folder) / name
            relative = source.relative_to(private)
            target = built / relative
            if is_stray(source):
                continue
            if is_link(source) or not source.is_dir():
                discard(target)
            elif is_link(target) or target.is_file():
                target.unlink()
                if (tracked / relative).is_dir():
                    shutil.copytree(os.path.realpath(tracked / relative), target, symlinks=True,
                                    ignore=stray_names)


def stray_names(folder: str, names: list[str]) -> list[str]:
    """Return the names shutil.copytree leaves out: stray files are never copied from a skill."""
    return [name for name in names if is_stray(Path(folder) / name)]


def report_omitted(source: Path) -> None:
    """Name the stray files a skill ships, which are not copied, so that a missing file is no surprise."""
    omitted = sorted(path.as_posix() for path in contents(source)[0])
    if omitted:
        print(f"  note: not copied from {source}: {', '.join(omitted)}", file=sys.stderr)


def contents(folder: Path) -> tuple[list[Path], bool]:
    """Return the stray files below folder, relative to it, and whether it holds any other file or link."""
    def stop(error: OSError) -> None:
        raise error

    strays, other = [], False
    for parent, folders, files in os.walk(folder, onerror=stop):
        for path in (Path(parent) / name for name in [*folders, *files]):
            if is_stray(path):
                strays.append(path.relative_to(folder))
            elif is_link(path) or not path.is_dir():
                other = True
    return strays, other


def is_leftover(path: Path) -> bool:
    """Return whether path is a folder with nothing but stray files, as a removed copy leaves it."""
    if is_link(path) or not path.is_dir():
        return False
    try:
        strays, other = contents(path)
    except OSError:
        return False
    return bool(strays) and not other


def keep_folder(repo: Path, name: str) -> Path:
    """Return a new folder for stray files of skill name that have to leave their place, and say where it is."""
    (repo / KEPT_DIR).mkdir(parents=True, exist_ok=True)
    kept = Path(tempfile.mkdtemp(prefix=f"{name}.", dir=repo / KEPT_DIR))
    print(f"  note: files of {name} that have no place in its new version are kept in {kept}", file=sys.stderr)
    return kept


def carry_over(repo: Path, old: Path, new: Path) -> None:
    """Copy the stray files of old into new at the same place, or into a kept folder when that is taken."""
    kept = None
    for relative in contents(old)[0]:
        target = new / relative
        parents = [new / parent for parent in relative.parents if parent.name]
        if os.path.lexists(target) or any(is_link(path) or path.is_file() for path in parents):
            kept = kept or keep_folder(repo, old.name)
            target = kept / relative
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(old / relative, target)


def make_writable(folder: Path) -> None:
    """Let the owner change every folder of a copy; a source's read-only folders are copied as such."""
    folder.chmod(folder.stat().st_mode | 0o700)
    for parent, folders, _ in os.walk(folder):
        for path in (Path(parent) / name for name in folders):
            if not is_link(path):
                path.chmod(path.stat().st_mode | 0o700)


def replace_copy(repo: Path, destination: Path, staging: Path) -> None:
    """Put staging/new in the place of a copy, or only remove the copy when there is no staging/new.

    The copy's stray files stay: they are in the replacement before the copy moves aside. The copy is
    deleted last, and put back when the replacement cannot take its place.
    """
    new, aside = staging / "new", staging.with_name(f"{staging.name}.old")
    if destination.is_dir() and not is_link(destination) and contents(destination)[0]:
        new.mkdir(exist_ok=True)
        carry_over(repo, destination, new)
    replacing = new.is_dir()
    if os.path.lexists(destination):
        destination.rename(aside)
    try:
        if replacing:
            new.rename(destination)
    finally:
        if replacing and os.path.lexists(aside) and not os.path.lexists(destination):
            aside.rename(destination)
    if aside.is_dir() and not is_link(aside):
        with contextlib.suppress(OSError):
            make_writable(aside)
    shutil.rmtree(aside, ignore_errors=True)


def interrupted_copies(repo: Path) -> list[Path]:
    """Return the earlier copies that replace_copy had moved aside when an install was killed."""
    return sorted([*(repo / CACHE_DIR).glob(".*.old"), *(repo / ".cache" / "external-skills").glob("*.old")])


def build_merged(repo: Path, name: str) -> Path:
    """Build .cache/private-skills/<name> from the tracked skill and its addendum, swapping it in once complete."""
    tracked = repo / "skills" / name
    private = repo / PRIVATE_DIR / name
    destination = cache_path(repo, name)
    try:
        reason = check_extendable(tracked)
        if reason or not (private / ADDENDUM_FILE).is_file():
            raise BuildError(reason or f"{private / ADDENDUM_FILE} does not exist")
        destination.parent.mkdir(parents=True, exist_ok=True)
        staging = Path(tempfile.mkdtemp(prefix=f".{name}.", dir=destination.parent))
    except (OSError, UnicodeDecodeError) as error:
        raise BuildError(f"building {destination} failed: {error}") from error
    try:
        built = staging / "new"
        shutil.copytree(tracked, built, symlinks=True, ignore=stray_names)
        clear_the_way(private, tracked, built)
        shutil.copytree(private, built, symlinks=True, dirs_exist_ok=True,
                        ignore=lambda folder, names: [*stray_names(folder, names),
                                                      *([ADDENDUM_FILE] if Path(folder) == private else [])])
        for source in (tracked, private):
            report_omitted(source)
        text = merged_skill_text((tracked / SKILL_FILE).read_text(encoding="utf-8"),
                                 (private / ADDENDUM_FILE).read_text(encoding="utf-8"),
                                 f"{PRIVATE_DIR}/{name}/{ADDENDUM_FILE}")
        for generated in (SKILL_FILE, COPY_MARKER):
            discard(built / generated)
        (built / SKILL_FILE).write_text(text, encoding="utf-8")
        (built / COPY_MARKER).write_text(f"{tracked}\n{private}\n", encoding="utf-8")
        replace_copy(repo, destination, staging)
    except (OSError, UnicodeDecodeError) as error:
        raise BuildError(f"building {destination} failed: {error}") from error
    finally:
        shutil.rmtree(staging, ignore_errors=True)
    return destination


def stale_copies(repo: Path, keep: set[str], warnings: list[str]) -> list[Path]:
    """Return the marked merged copies the plan no longer produces; warn about unmarked folders."""
    cache = repo / CACHE_DIR
    if not cache.is_dir():
        return []
    stale = []
    for entry in list_entries(cache):
        if entry.name in keep or entry.name.startswith((".", "_")) or not entry.is_dir():
            continue
        if (entry / COPY_MARKER).is_file():
            stale.append(entry)
        elif not is_leftover(entry):
            warnings.append(f"{entry} has no {COPY_MARKER} marker; left alone")
    return stale


def remove_copy(repo: Path, name: str) -> None:
    """Delete a marked merged copy without following links inside it; its stray files stay."""
    path = cache_path(repo, name)
    if not (path / COPY_MARKER).is_file():
        raise BuildError(f"{path} is not a generated copy; not removed")
    staging = Path(tempfile.mkdtemp(prefix=f".{name}.", dir=path.parent))
    try:
        replace_copy(repo, path, staging)
    except OSError as error:
        raise BuildError(f"removing {path} failed: {error}") from error
    finally:
        shutil.rmtree(staging, ignore_errors=True)


def xorc_config_dir(environ: dict[str, str]) -> Path | None:
    """Return Xorc's configuration folder by Xorc's own rule, or None when XORC_ROOT is not absolute.

    A nonempty XORC_ROOT has it in config/; else it is xorc/ in an absolute XDG_CONFIG_HOME, or in
    ~/.config. Values are taken literally. Both installers repeat this rule, for an install without Python.
    """
    root = environ.get("XORC_ROOT", "")
    if root:
        return Path(root) / "config" if Path(root).is_absolute() else None
    xdg = Path(environ.get("XDG_CONFIG_HOME", ""))
    if xdg.is_absolute():
        return xdg / "xorc"
    home = environ.get("HOME", "")
    return (Path(home) if home else Path.home()) / ".config" / "xorc"


def is_own_link(entry: Path, repo: Path) -> bool:
    """Return whether entry is a link this installer made: one whose direct target it gives that very name."""
    return is_link(entry) and link_target(entry) in own_targets(repo, entry.name)


def has_library_link(repo: Path) -> bool:
    """Return whether private-skills/_lib is a link to skills/_lib, as the installer makes it."""
    link = repo / PRIVATE_DIR / "_lib"
    return is_link(link) and os.path.realpath(link) == os.path.realpath(repo / "skills" / "_lib")


def library_links(repo: Path, extends: bool) -> list[tuple[Path, Path]]:
    """Return the links to skills/_lib to make beside private skills and merged copies, as (link, target).

    A skill's scripts find the shared library beside the skill's real folder. An entry that is
    already there stays, unless it is a link whose target is gone.
    """
    library = repo / "skills" / "_lib"
    if not library.is_dir():
        return []
    folders = [repo / CACHE_DIR] if extends else []
    if any((repo / PRIVATE_DIR).glob(f"*/{SKILL_FILE}")):
        folders.append(repo / PRIVATE_DIR)
    return [(folder / "_lib", library) for folder in folders if not (folder / "_lib").exists()]


def plan_xorc(skills_root: Path, repo: Path, targets: dict[str, Path], held: set[str],
              warnings: list[str]) -> list[tuple[str, str, str]]:
    """Return the xorc-ok, xorc-remove, and xorc-link actions for Xorc's native skills root."""
    actions: list[tuple[str, str, str]] = []
    own = {entry.name: entry for entry in list_entries(skills_root)
           if is_own_link(entry, repo)} if skills_root.is_dir() else {}
    for name, entry in own.items():
        if name not in targets and name not in held:
            actions.append(("xorc-remove", name, os.path.realpath(entry)))
    for name, target in targets.items():
        entry = skills_root / name
        if name in own:
            if os.path.realpath(entry) == os.path.realpath(target):
                actions.append(("xorc-ok", name, str(target)))
                continue
            actions.append(("xorc-remove", name, os.path.realpath(entry)))
        elif os.path.lexists(entry):
            warnings.append(f"{entry} exists and was not made by the installer; left alone, so Xorc does not"
                            f" honor {PRIVATE_DIR}/{name}")
            continue
        actions.append(("xorc-link", name, str(target)))
    return actions

#!/usr/bin/env python3
"""Plan and install the external skills an untracked configuration file adds.

Both installers run this helper so the rules live in one place; see
docs/draft_specs/external-skills.md. It is standard library only and reads the
configuration with the YAML subset parser in .ci_scripts/agent_front_matter.py.

Commands:

  plan          Print the plan, one tab-separated action per line:
                  warn<TAB>message      something the user should know
                  error<TAB>message     a configuration error; nothing is installed
                  ok<TAB>name<TAB>path  skills/<name> already links path
                  link<TAB>name<TAB>path    link skills/<name> to path
                  copy<TAB>name<TAB>path    copy path to skills/<name>, renamed
                  remove<TAB>name<TAB>kind  remove the installer-made link or copy
                A copy line also refreshes an existing copy, so no remove line
                precedes it. Exit status 2 means configuration errors, and the
                plan holds only warn and error lines.
  copy NAME SOURCE
                Copy SOURCE to skills/NAME, set its SKILL.md name to NAME, and
                mark the copy as installer-made. The copy is built beside
                skills/NAME and swapped in only once complete, so a failure
                leaves any earlier copy in place. Exit status 1 on failure.
  remove NAME   Delete the installer-made copy skills/NAME without following
                links inside it. Exit status 1 when it is not such a copy.
  write-block NAME...
                Rewrite the managed block of .git/info/exclude to list these
                skills/ entries, and only them.
"""

from __future__ import annotations

import argparse
import importlib
import os
import shutil
import subprocess
import sys
import tempfile
from dataclasses import dataclass
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
CONFIG_NAME = "external-skills.yaml"
SCHEMA = 1
TOP_KEYS = ("schema", "sources")
SOURCE_KEYS = ("name", "path", "url", "ref", "subdir", "prefix", "exclude")
URL_ONLY_KEYS = ("ref", "subdir")
BLOCK_START = "# >>> dotagents external skills (managed by the installer; do not edit)"
BLOCK_END = "# <<< dotagents external skills"
# A copy holds this file, naming its source, so a later install knows it made the copy.
COPY_MARKER = ".dotagents-external-copy"


def load_ci_module(name: str):
    """Import a module from .ci_scripts/, which is not a package."""
    if str(REPO_ROOT / ".ci_scripts") not in sys.path:
        sys.path.insert(0, str(REPO_ROOT / ".ci_scripts"))
    return importlib.import_module(name)


front_matter = load_ci_module("agent_front_matter")
tracked_skills = load_ci_module("tracked_skills")


class ConfigError(Exception):
    """Problems in the configuration file; each line of the message is one problem."""


class CopyError(Exception):
    """A skill that cannot be installed as a renamed copy."""


@dataclass(frozen=True)
class Source:
    """One validated `path:` source from the configuration."""

    name: str
    path: Path
    prefix: str
    exclude: frozenset[str]


def config_candidates(repo: Path) -> list[Path]:
    """Return the configuration paths in precedence order."""
    xdg = os.environ.get("XDG_CONFIG_HOME", "").strip()
    base = Path(xdg) if xdg else Path.home() / ".config"
    return [base / "dotagents" / CONFIG_NAME, repo / CONFIG_NAME]


def find_config(repo: Path, warnings: list[str]) -> Path | None:
    """Return the configuration file in use, warning when a second one is ignored."""
    existing = [path for path in config_candidates(repo) if path.is_file()]
    if len(existing) > 1:
        warnings.append(f"{existing[1]} is ignored because {existing[0]} exists")
    return existing[0] if existing else None


def expand_path(raw: str, config_path: Path) -> Path:
    """Expand ~ and environment variables; resolve a relative path against the config's folder."""
    path = Path(os.path.expanduser(os.path.expandvars(raw)))
    return path if path.is_absolute() else config_path.parent / path


def is_string_list(value: object) -> bool:
    return isinstance(value, list) and all(isinstance(item, str) and item for item in value)


def source_errors(entry: dict, where: str) -> list[str]:
    """Return every problem with one source mapping."""
    errors = [f"{where}: unknown key '{key}'" for key in entry if key not in SOURCE_KEYS]
    name = entry.get("name")
    if not isinstance(name, str) or not name:
        errors.append(f"{where}: 'name' is required and must be a string")
    has_path, has_url = "path" in entry, "url" in entry
    if has_path == has_url:
        errors.append(f"{where}: give exactly one of 'path' or 'url'")
    elif has_url:
        errors.append(f"{where}: 'url' sources are not supported yet; this version installs 'path' sources only")
    elif not isinstance(entry["path"], str) or not entry["path"]:
        errors.append(f"{where}: 'path' must be a string")
    else:
        errors.extend(f"{where}: '{key}' applies to 'url' sources only" for key in URL_ONLY_KEYS if key in entry)
    if "prefix" in entry and (not isinstance(entry["prefix"], str) or not entry["prefix"]):
        errors.append(f"{where}: 'prefix' must be a string")
    if "exclude" in entry and not is_string_list(entry["exclude"]):
        errors.append(f"{where}: 'exclude' must be a list of skill names")
    return errors


def parse_sources(data: dict, config_path: Path) -> list[Source]:
    """Validate the parsed configuration and return its sources, or raise ConfigError."""
    where = str(config_path)
    errors = [f"{where}: unknown key '{key}'" for key in data if key not in TOP_KEYS]
    if data.get("schema") != SCHEMA:
        errors.append(f"{where}: 'schema' must be {SCHEMA}")
    entries = data.get("sources")
    if not isinstance(entries, list):
        raise ConfigError("\n".join([*errors, f"{where}: 'sources' must be a list"]))

    sources: list[Source] = []
    seen: set[str] = set()
    for index, entry in enumerate(entries, start=1):
        label = f"{where}: source {index}"
        if not isinstance(entry, dict):
            errors.append(f"{label}: must be a mapping with 'name' and 'path'")
            continue
        problems = source_errors(entry, label)
        name = entry.get("name")
        if isinstance(name, str) and name in seen:
            problems.append(f"{label}: duplicate name '{name}'")
        seen.add(name if isinstance(name, str) else "")
        errors.extend(problems)
        if not problems:
            sources.append(Source(name, expand_path(entry["path"], config_path),
                                  entry.get("prefix", ""), frozenset(entry.get("exclude", []))))
    if errors:
        raise ConfigError("\n".join(errors))
    return sources


def load_sources(config_path: Path) -> list[Source]:
    """Read, parse, and validate the configuration file."""
    try:
        text = config_path.read_text(encoding="utf-8")
        data = front_matter.parse_yaml_document(text, str(config_path))
    except (OSError, UnicodeDecodeError, front_matter.SourceError) as error:
        raise ConfigError(str(error)) from error
    return parse_sources(data, config_path)


def git_output(repo: Path, *args: str) -> str | None:
    """Run git in the repository and return its output, or None when git is unavailable or fails."""
    try:
        result = subprocess.run(["git", *args], cwd=repo, check=True, capture_output=True, text=True)
    except (OSError, subprocess.CalledProcessError):
        return None
    return result.stdout


def exclude_file(repo: Path) -> Path | None:
    """Return the repository's .git/info/exclude, also for a worktree, or None outside a clone."""
    output = git_output(repo, "rev-parse", "--git-path", "info/exclude")
    if output and output.strip():
        return repo / output.strip()
    if (repo / ".git").is_dir():
        return repo / ".git" / "info" / "exclude"
    return None


def block_bounds(lines: list[str], warnings: list[str]) -> tuple[int, int] | None:
    """Return the slice of lines the managed block spans, markers included, or None without one.

    Without an end marker, the block is the start marker and the /skills/ lines right after it,
    so the user's own patterns below it are never read or rewritten.
    """
    if BLOCK_START not in lines:
        return None
    start = lines.index(BLOCK_START)
    if BLOCK_END in lines[start + 1:]:
        return start, lines.index(BLOCK_END, start + 1) + 1
    stop = start + 1
    while stop < len(lines) and lines[stop].startswith("/skills/"):
        stop += 1
    warnings.append("the managed block in .git/info/exclude has no end marker; only the /skills/ lines"
                    " right after its start marker are treated as the block")
    return start, stop


def read_block(exclude_path: Path | None, warnings: list[str]) -> list[str]:
    """Return the skills/ entry names listed in the managed block."""
    if exclude_path is None or not exclude_path.is_file():
        return []
    lines = exclude_path.read_text(encoding="utf-8").splitlines()
    bounds = block_bounds(lines, warnings)
    if bounds is None:
        return []
    names = [line[len("/skills/"):].strip("/") for line in lines[bounds[0]:bounds[1]] if line.startswith("/skills/")]
    return [name for name in names if name]


def render_block(text: str, names: list[str], warnings: list[str]) -> str:
    """Return the exclude file text with the managed block listing exactly these names."""
    block = [BLOCK_START, *(f"/skills/{name}" for name in sorted(set(names))), BLOCK_END]
    lines = text.splitlines()
    bounds = block_bounds(lines, warnings)
    if bounds is None:
        return text if not names else "\n".join([*lines, *block]) + "\n"
    return "\n".join([*lines[:bounds[0]], *block, *lines[bounds[1]:]]) + "\n"


def is_link(path: Path) -> bool:
    """Return whether a path is a symbolic link or, on Windows, a directory junction."""
    is_junction = getattr(os.path, "isjunction", lambda _path: False)
    return path.is_symlink() or is_junction(path)


def entry_kind(path: Path) -> str:
    """Classify a skills/ entry as missing, link, copy, or other."""
    if is_link(path):
        return "link"
    if not os.path.lexists(path):
        return "missing"
    if (path / COPY_MARKER).is_file():
        return "copy"
    return "other"


@dataclass
class Planner:
    """Resolve names and decide each action, starting from the current skills/ contents."""

    skills_dir: Path
    warnings: list[str]
    taken: dict[str, Path]
    desired: dict[str, tuple[str, Path]]

    def claim(self, source: Source, skill: Path) -> None:
        """Give the skill its own name, its prefixed name when that is taken, or warn and skip it."""
        name = skill.name
        if name not in self.taken:
            self.taken[name] = skill
            self.desired[name] = ("link", skill)
            return
        owner = self.taken[name]
        if not source.prefix:
            self.warnings.append(f"source {source.name}: skipped {skill}; the name {name} is taken by {owner}")
            return
        renamed = source.prefix + name
        if renamed in self.taken:
            self.warnings.append(f"source {source.name}: skipped {skill}; the name {name} is taken by {owner}"
                                 f" and {renamed} by {self.taken[renamed]}")
            return
        self.taken[renamed] = skill
        self.desired[renamed] = ("copy", skill)

    def add_source(self, source: Source) -> None:
        if not source.path.is_dir():
            self.warnings.append(f"source {source.name}: {source.path} is not a folder; skipped")
            return
        for skill in sorted(source.path.iterdir()):
            if (skill / "SKILL.md").is_file() and skill.name not in source.exclude:
                self.claim(source, skill)


def plan_actions(skills_dir: Path, sources: list[Source], managed: list[str], tracked: set[str],
                 warnings: list[str]) -> list[tuple[str, str, str]]:
    """Return the remove, ok, link, and copy actions that bring skills/ in line with the sources."""
    taken = {name: skills_dir / name for name in sorted(tracked)}
    if skills_dir.is_dir():
        for entry in sorted(skills_dir.iterdir()):
            if entry.name not in managed:
                taken.setdefault(entry.name, entry)
    installed: dict[str, str] = {}
    for name in managed:
        path = skills_dir / name
        kind = entry_kind(path)
        if name in tracked:
            warnings.append(f"{path} is tracked by git; left in place and dropped from the managed block")
        elif kind == "other":
            warnings.append(f"{path} is no longer an installer-made link or copy; left in place and dropped"
                            " from the managed block")
            taken.setdefault(name, path)
        elif kind != "missing":
            installed[name] = kind

    planner = Planner(skills_dir, warnings, taken, {})
    for source in sources:
        planner.add_source(source)

    actions = [("remove", name, kind) for name, kind in installed.items() if name not in planner.desired]
    for name, (kind, skill) in planner.desired.items():
        current = installed.get(name)
        if kind == "link" and current == "link" and os.path.realpath(skills_dir / name) == os.path.realpath(skill):
            actions.append(("ok", name, str(skill)))
            continue
        if current and not (kind == "copy" and current == "copy"):
            actions.append(("remove", name, current))
        actions.append((kind, name, str(skill)))
    return actions


def build_plan(repo: Path) -> tuple[list[str], int]:
    """Return the plan's output lines and the exit status for the plan command."""
    warnings: list[str] = []
    config_path = find_config(repo, warnings)
    exclude_path = exclude_file(repo)
    sources: list[Source] = []
    if config_path is not None:
        try:
            sources = load_sources(config_path)
        except ConfigError as error:
            errors = [f"error\t{line}" for line in str(error).splitlines()]
            return [f"warn\t{line}" for line in warnings] + errors, 2
    managed = read_block(exclude_path, warnings)
    tracked = tracked_skills.tracked_names(repo / "skills")
    if tracked is None or exclude_path is None:
        if config_path is None and not managed:
            return [f"warn\t{line}" for line in warnings], 0
        return [f"error\t{repo} is not a git clone git can read, so external skills cannot be kept out of git"], 2
    actions = plan_actions(repo / "skills", sources, managed, tracked, warnings)
    return [f"warn\t{line}" for line in warnings] + ["\t".join(action) for action in actions], 0


def rename_skill(skill_file: Path, name: str) -> None:
    """Set the front matter `name:` of a SKILL.md to the given name; raise CopyError without front matter."""
    lines = skill_file.read_text(encoding="utf-8").split("\n")
    if lines[0].strip() != "---":
        raise CopyError(f"{skill_file} has no front matter, so it cannot be renamed")
    end = next((index for index, line in enumerate(lines[1:], start=1) if line.strip() == "---"), len(lines))
    names = [index for index in range(1, end) if lines[index].startswith("name:")]
    if names:
        lines[names[0]] = f"name: {name}"
    else:
        lines.insert(1, f"name: {name}")
    skill_file.write_text("\n".join(lines), encoding="utf-8")


def install_copy(skills_dir: Path, name: str, source: Path) -> None:
    """Copy a source skill to skills/<name>, renamed and marked, replacing an earlier copy only once complete."""
    destination = skills_dir / name
    if entry_kind(destination) not in ("missing", "copy"):
        raise CopyError(f"{destination} exists and is not an installer-made copy")
    staging = Path(tempfile.mkdtemp(prefix=f".{name}.", dir=skills_dir))
    try:
        built = staging / "new"
        shutil.copytree(source, built, symlinks=True)
        rename_skill(built / "SKILL.md", name)
        (built / COPY_MARKER).write_text(f"{source}\n", encoding="utf-8")
        if os.path.lexists(destination):
            destination.rename(staging / "old")
        built.rename(destination)
    except (OSError, UnicodeDecodeError) as error:
        raise CopyError(f"copying {source} to {destination} failed: {error}") from error
    finally:
        shutil.rmtree(staging, ignore_errors=True)


def remove_copy(skills_dir: Path, name: str) -> None:
    """Delete an installer-made copy; shutil.rmtree removes links inside it without following them."""
    path = skills_dir / name
    if entry_kind(path) != "copy":
        raise CopyError(f"{path} is not an installer-made copy; not removed")
    try:
        shutil.rmtree(path)
    except OSError as error:
        raise CopyError(f"removing {path} failed: {error}") from error


def write_block(repo: Path, names: list[str]) -> int:
    """Rewrite the managed block of .git/info/exclude; return the exit status."""
    exclude_path = exclude_file(repo)
    if exclude_path is None:
        if names:
            print(f"error: {repo} is not a git clone; cannot record external skills", file=sys.stderr)
            return 1
        return 0
    text = exclude_path.read_text(encoding="utf-8") if exclude_path.is_file() else ""
    warnings: list[str] = []
    updated = render_block(text, names, warnings)
    for warning in warnings:
        print(f"warning: {warning}", file=sys.stderr)
    if updated != text:
        exclude_path.parent.mkdir(parents=True, exist_ok=True)
        exclude_path.write_text(updated, encoding="utf-8")
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--repo", type=Path, default=REPO_ROOT, help="repository root (default: this clone)")
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("plan", help="print the plan")
    copy = commands.add_parser("copy", help="install a renamed copy")
    copy.add_argument("name")
    copy.add_argument("source", type=Path)
    remove = commands.add_parser("remove", help="delete an installer-made copy")
    remove.add_argument("name")
    block = commands.add_parser("write-block", help="rewrite the managed block")
    block.add_argument("names", nargs="*")
    args = parser.parse_args(argv)

    repo = args.repo.resolve()
    if args.command == "plan":
        lines, status = build_plan(repo)
        for line in lines:
            print(line)
        return status
    try:
        if args.command == "copy":
            install_copy(repo / "skills", args.name, args.source)
            return 0
        if args.command == "remove":
            remove_copy(repo / "skills", args.name)
            return 0
    except CopyError as error:
        print(f"error: {error}", file=sys.stderr)
        return 1
    return write_block(repo, args.names)


if __name__ == "__main__":
    sys.exit(main())

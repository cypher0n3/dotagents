"""Path templates of the fleet layout: validation, case-insensitive resolution, inference, and discovery.

docs/specs/fleet-config.md defines the placeholders, the validation errors, Resolving Paths, Inferring the Agent
From the Working Directory, and Agent Discovery.
"""

from __future__ import annotations

import posixpath
import re
from pathlib import Path, PurePosixPath

TOKEN = re.compile(r"\{[^{}]*\}")
NAME_TOKENS = ("{Name}", "{name}")


class FleetConfigError(ValueError):
    """The fleet configuration is missing, invalid, or names folders that differ only in case."""


def check_template(key: str, template: str, agents_file: bool) -> None:
    """Raise FleetConfigError on an unknown placeholder, or an agents file without one whole name component."""
    for token in TOKEN.findall(template):
        if token not in (*NAME_TOKENS, "{root}"):
            raise FleetConfigError(f"{key}: template {template!r} holds unknown placeholder {token}")
    count = sum(template.count(token) for token in NAME_TOKENS)
    if agents_file and (count != 1 or not set(NAME_TOKENS) & set(posixpath.dirname(template).split("/"))):
        raise FleetConfigError(f"{key}: template {template!r} must hold exactly one {{Name}} or {{name}} "
                               "placeholder filling a whole directory component")


def check_inside(key: str, relative: str) -> None:
    """Raise FleetConfigError when relative is absolute or a `..` component escapes the work root."""
    if PurePosixPath(relative).is_absolute() or Path(relative).is_absolute():
        raise FleetConfigError(f"{key}: {relative!r} must be relative to the work root")
    depth = 0
    for part in relative.replace("\\", "/").split("/"):
        if part == "..":
            depth -= 1
        elif part not in ("", "."):
            depth += 1
        if depth < 0:
            raise FleetConfigError(f"{key}: {relative!r} escapes the work root")


def expand(template: str, root: str, name: str | None = None) -> str:
    """Return template with {root} substituted first, then {Name} and {name} when a name is given."""
    if name is not None and (name in ("", ".", "..") or "/" in name or "\\" in name):
        raise FleetConfigError(f"invalid agent name {name!r}")
    text = template.replace("{root}", root)
    return text if name is None else text.replace("{Name}", name).replace("{name}", name.lower())


def _entries(directory: Path, part: str | None = None) -> list[Path]:
    """Return the subdirectories not starting with `_`, or with part the entries named part in any case.

    Two results that differ only in case are the hard error of Resolving Paths.
    """
    def wanted(entry: Path) -> bool:
        if part is None:
            return entry.is_dir() and not entry.name.startswith("_")
        return entry.name.casefold() == part.casefold()

    try:
        found = sorted(entry for entry in directory.iterdir() if wanted(entry))
    except OSError:
        return []
    seen: dict[str, Path] = {}
    for entry in found:
        other = seen.setdefault(entry.name.casefold(), entry)
        if other is not entry:
            raise FleetConfigError(f"folders differ only in case: {other} and {entry}")
    return found


def resolve(work_root: Path, relative: str) -> Path:
    """Join relative to work_root, matching each existing component case-insensitively (Resolving Paths)."""
    parts = [part for part in posixpath.normpath(relative.replace("\\", "/")).split("/") if part not in ("", ".")]
    current = work_root
    for index, part in enumerate(parts):
        found = _entries(current, part)
        if not found:
            return current.joinpath(*parts[index:])
        current = found[0]
    return current


def _directory_parts(agents_file: str, root: str) -> list[str]:
    """Return the components of the directory part of the agents file template, with {root} expanded."""
    directory = posixpath.normpath(posixpath.dirname(expand(agents_file, root)))
    return [part for part in directory.split("/") if part not in ("", ".")]


def infer_name(work_root: Path, cwd: Path, agents_file: str, root: str) -> str | None:
    """Return the agent whose home holds cwd, or None (Inferring the Agent From the Working Directory).

    The match is anchored at the work root, so only the ancestor as deep as the template can match.
    """
    template = _directory_parts(agents_file, root)
    try:
        candidate = cwd.resolve().relative_to(work_root.resolve()).parts[:len(template)]
    except ValueError:
        return None
    if len(candidate) != len(template) or not all(part in NAME_TOKENS or part.casefold() == actual.casefold()
                                                  for part, actual in zip(template, candidate)):
        return None
    name = next(actual for part, actual in zip(template, candidate) if part in NAME_TOKENS)
    return None if name.startswith("_") else name


def discover(work_root: Path, agents_file: str, root: str) -> list[tuple[str, Path]]:
    """Return (name, home) for each agent the agents file template finds under work_root (Agent Discovery)."""
    candidates: list[tuple[Path, str]] = [(work_root, "")]
    for part in _directory_parts(agents_file, root):
        if part in NAME_TOKENS:
            candidates = [(entry, entry.name) for directory, _ in candidates for entry in _entries(directory)]
        else:
            candidates = [(found[0], name) for directory, name in candidates
                          if (found := _entries(directory, part)) and found[0].is_dir()]
    return sorted((name, home) for home, name in candidates)

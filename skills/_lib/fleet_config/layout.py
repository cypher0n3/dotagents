"""Path templates of the fleet layout: validation, case-insensitive resolution, inference, and discovery.

docs/specs/fleet-config.md defines the placeholders, the validation errors, Resolving Paths, Inferring the Agent
From the Working Directory, and Agent Discovery.
"""

from __future__ import annotations

import posixpath
import re
from pathlib import Path, PurePosixPath

from cli_tolerance import ToolError

TOKEN = re.compile(r"\{[^{}]*\}")
NAME_TOKENS = ("{Name}", "{name}")


class FleetConfigError(ToolError, ValueError):
    """The fleet configuration is missing, invalid, or names folders that differ only in case.

    A ToolError, so a tool that reports its own errors as one line reports this one too.
    """


class FleetSelectionError(FleetConfigError):
    """The selected configuration cannot identify one fleet mapping."""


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
    full = cwd.resolve().relative_to(work_root.resolve()).parts
    name_at = next(index for index, part in enumerate(template) if part in NAME_TOKENS)
    if len(full) > name_at and full[name_at].startswith("+"):
        full = (*full[:name_at], *full[name_at + 1:])
        candidate = full[:len(template)]
    if len(candidate) != len(template) or not all(part in NAME_TOKENS or part.casefold() == actual.casefold()
                                                  for part, actual in zip(template, candidate)):
        return None
    name = next(actual for part, actual in zip(template, candidate) if part in NAME_TOKENS)
    return None if name.startswith(("_", "+", "-")) else name


def discover(work_root: Path, agents_file: str, root: str) -> list[tuple[str, Path, Path | None]]:
    """Return (name, home, lane folder), carrying the lane at the template name component."""
    candidates: list[tuple[Path, str, Path | None]] = [(work_root, "", None)]
    for part in _directory_parts(agents_file, root):
        if part in NAME_TOKENS:
            candidates = [(entry, entry.name, entry.parent if entry.parent != directory else None)
                          for directory, _, _ in candidates for entry in _agent_entries(directory)]
        else:
            candidates = [(found[0], name, lane) for directory, name, lane in candidates
                          if (found := _entries(directory, part)) and found[0].is_dir()]
    return sorted((name, home, lane) for home, name, lane in candidates)


def _agent_entries(directory: Path) -> list[Path]:
    """Walk direct agent folders and one level under each lane folder."""
    found = []
    for entry in _entries(directory):
        if entry.name.startswith("+"):
            found.extend(peer for peer in _entries(entry) if not peer.name.startswith(("+", "-")))
        elif not entry.name.startswith("-"):
            found.append(entry)
    folded = {}
    for entry in found:
        previous = folded.setdefault(entry.name.casefold(), entry)
        if previous != entry:
            raise FleetConfigError(f"duplicate agent folders: {previous} and {entry}")
    return found


def homes_named(work_root: Path, agents_file: str, root: str, name: str) -> list[tuple[Path, Path | None]]:
    """Return (home, lane folder) for every existing home of the agent name, agents file or not.

    A home sits at the template name component, directly or in one `+lane` folder under the same parent, followed
    by the rest of the template's directory part. Unlike discover, only the name folder must exist. A result with
    several homes is for the caller to refuse.
    """
    parts = _directory_parts(agents_file, root)
    at = next(index for index, part in enumerate(parts) if part in NAME_TOKENS)
    bases = [work_root]
    for part in parts[:at]:
        bases = [found[0] for base in bases if (found := _entries(base, part)) and found[0].is_dir()]
    folders: list[tuple[Path, Path | None]] = []
    for base in bases:
        for entry in _entries(base):
            if entry.name.startswith("+"):
                folders.extend((peer, entry) for peer in _entries(entry)
                               if not peer.name.startswith(("+", "-")) and peer.name.casefold() == name.casefold())
            elif not entry.name.startswith("-") and entry.name.casefold() == name.casefold():
                folders.append((entry, None))
    rest = "/".join(parts[at + 1:])
    return [(resolve(folder, rest) if rest else folder, lane) for folder, lane in folders]

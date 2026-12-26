"""The trust records this tool reads and writes (spec: docs/specs/fleet-config.md, The Trust Switch).

One class per record format. The reading rules for the format are the ones trust.py already uses. A record
that cannot be parsed proves nothing, and a write to it refuses.
"""

from __future__ import annotations

import copy
import json
import re
import tomllib
from pathlib import Path

from . import trust, trust_file
from .agent_target import Target
from .errors import FleetError


def for_target(io, target: Target):
    """Return the record of the target's kind, or None when the kind has no record this tool knows."""
    spec = target.spec.get("trust") or {}
    path = trust.record_file(io, target)
    if ".workspace-trusted" in str(spec.get("record") or ""):
        return CursorMark(io.home)
    if path is None:
        return None
    if spec.get("step") == "trusted_workspaces":
        return Workspaces(path)
    known = {".claude.json": ClaudeJson, "trusted_folders.toml": GrokToml, "config.toml": CodexToml}
    return known[path.name](path) if path.name in known else None


class Record:
    """What every record answers. A record with no writer says why in `unwritable`."""

    unwritable = ""
    path: Path | None = None

    def proves(self, main: Path) -> bool:
        """Return whether the record itself trusts the main checkout; an unreadable record proves nothing."""
        raise NotImplementedError

    def blocked(self, home: Path) -> bool:
        """Return whether the record holds an explicit refusal for exactly this home."""
        del home
        return False

    def add(self, home: Path) -> None:
        """Write the trust entry for exactly this home."""
        raise FleetError(self.unwritable)

    def shown(self) -> str:
        """Return the record's file, for messages and the event log."""
        return str(self.path)


def same(text: object, folder: Path) -> bool:
    """Return whether text names the same folder as folder."""
    try:
        return isinstance(text, str) and Path(text).resolve() == folder
    except OSError:
        return False


def _no_repeat(pairs: list[tuple[str, object]]) -> dict:
    keys = [key for key, _ in pairs]
    if len(set(keys)) != len(keys):
        raise ValueError("a key is repeated")
    return dict(pairs)


def _refuse_constant(name: str) -> None:
    raise ValueError(name)


def load_json(raw: bytes, where: Path) -> dict:
    """Parse a JSON object strictly, or refuse."""
    try:
        data = json.loads(raw.decode("utf-8"), object_pairs_hook=_no_repeat, parse_constant=_refuse_constant)
    except ValueError as error:
        raise FleetError(f"{where} cannot be parsed ({error}); nothing was written") from error
    if not isinstance(data, dict):
        raise FleetError(f"{where} is not a JSON object; nothing was written")
    return data


def dump_json(data: dict, raw: bytes) -> bytes:
    """Return data as JSON with the indent and the final newline raw had."""
    text = raw.decode("utf-8")
    found = re.search(r"\n([ \t]+)\S", text)
    indent = found.group(1) if found else None
    end = "\n" if text.endswith("\n") else ""
    try:
        return (json.dumps(data, ensure_ascii=False, indent=indent) + end).encode("utf-8")
    except UnicodeEncodeError:  # A lone surrogate escape has no UTF-8 form, so it stays an escape.
        return (json.dumps(data, indent=indent) + end).encode("utf-8")


def _load_toml(path: Path) -> dict | None:
    try:
        data = tomllib.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    return data


def toml_key(text: str) -> str:
    """Return text as a quoted TOML key."""
    escaped = "".join(f"\\u{ord(char):04x}" if ord(char) < 0x20 or ord(char) == 0x7F else
                      "\\" + char if char in '"\\' else char for char in text)
    return f'"{escaped}"'


class ClaudeJson(Record):
    """~/.claude.json, projects."<path>".hasTrustDialogAccepted."""

    def __init__(self, path: Path) -> None:
        self.path = path

    def proves(self, main: Path) -> bool:
        try:
            projects = load_json(self.path.read_bytes(), self.path).get("projects")
        except (OSError, FleetError):
            return False
        return isinstance(projects, dict) and any(
            same(key, main) and isinstance(value, dict) and value.get("hasTrustDialogAccepted") is True
            for key, value in projects.items())

    def add(self, home: Path) -> None:
        def change(raw: bytes) -> bytes | None:
            data = load_json(raw, self.path)
            projects = data.get("projects")
            if not isinstance(projects, dict):
                raise FleetError(f"{self.path} has no projects object; nothing was written")
            key = next((name for name in projects if same(name, home)), str(home))
            entry = projects.setdefault(key, {})
            if not isinstance(entry, dict):
                raise FleetError(f"{self.path} holds a project entry for {home} that is not an object; "
                                 "nothing was written")
            entry["hasTrustDialogAccepted"] = True
            return dump_json(data, raw)

        trust_file.edit(self.path, change)


class CodexToml(Record):
    """~/.codex/config.toml, [projects."<path>"] trust_level."""

    def __init__(self, path: Path) -> None:
        self.path = path

    def proves(self, main: Path) -> bool:
        projects = (_load_toml(self.path) or {}).get("projects")
        return isinstance(projects, dict) and any(
            same(key, main) and isinstance(value, dict) and value.get("trust_level") == "trusted"
            for key, value in projects.items())

    def blocked(self, home: Path) -> bool:
        projects = (_load_toml(self.path) or {}).get("projects")
        return isinstance(projects, dict) and any(
            same(key, home) and not (isinstance(value, dict) and value.get("trust_level") == "trusted")
            for key, value in projects.items())

    def add(self, home: Path) -> None:
        def change(raw: bytes) -> bytes | None:
            try:
                text = raw.decode("utf-8")
                data = tomllib.loads(text)
            except ValueError as error:
                raise FleetError(f"{self.path} cannot be parsed ({error}); nothing was written") from error
            projects = data.get("projects", {})
            if not isinstance(projects, dict):
                raise FleetError(f"{self.path} has a projects value that is not a table; nothing was written")
            if any(same(key, home) for key in projects):
                raise FleetError(f"{self.path} already has an entry for {home}, which this tool does not edit; "
                                 "nothing was written")
            gap = "" if not text or text.endswith("\n") else "\n"
            added = f"{text}{gap}\n[projects.{toml_key(str(home))}]\ntrust_level = \"trusted\"\n"
            expected = copy.deepcopy(data)
            expected.setdefault("projects", {})[str(home)] = {"trust_level": "trusted"}
            try:
                if tomllib.loads(added) != expected:
                    raise FleetError(f"{self.path} would change more than one entry; nothing was written")
            except ValueError as error:
                raise FleetError(f"{self.path} cannot take a new table here ({error}); "
                                 "nothing was written") from error
            return added.encode("utf-8")

        trust_file.edit(self.path, change)


class GrokToml(Record):
    """~/.grok/trusted_folders.toml, [folders."<path>"] trusted = true. grok writes it itself under --trust."""

    unwritable = "grok writes its own trust record"

    def __init__(self, path: Path) -> None:
        self.path = path

    def proves(self, main: Path) -> bool:
        folders = (_load_toml(self.path) or {}).get("folders")
        return isinstance(folders, dict) and any(
            same(key, main) and isinstance(value, dict) and value.get("trusted") is True
            for key, value in folders.items())


class CursorMark(Record):
    """~/.cursor/projects/<slug>/.workspace-trusted. Only its existence is known, so it is never written."""

    unwritable = ("Cursor's .workspace-trusted file has no verified content, so the tool writes none; "
                  "start Cursor in the home once and accept its dialog")

    def __init__(self, user_home: Path) -> None:
        self.user_home = Path(user_home)
        self.path = None

    def mark(self, folder: Path) -> Path:
        """Return the marker file for folder."""
        return self.user_home / ".cursor" / "projects" / trust.cursor_slug(folder) / ".workspace-trusted"

    def proves(self, main: Path) -> bool:
        return self.mark(main).is_file()

    def shown(self) -> str:
        return str(self.user_home / ".cursor" / "projects")


class Workspaces(Record):
    """A JSON settings file whose trustedWorkspaces list holds trusted folders."""

    def __init__(self, path: Path) -> None:
        self.path = path

    def _listed(self) -> list | None:
        try:
            rows = load_json(self.path.read_bytes(), self.path).get("trustedWorkspaces")
        except (OSError, FleetError):
            return None
        return rows if isinstance(rows, list) else None

    def proves(self, main: Path) -> bool:
        return any(same(item, main) for item in self._listed() or [])

    def add(self, home: Path) -> None:
        def change(raw: bytes) -> bytes | None:
            data = load_json(raw, self.path)
            rows = data.get("trustedWorkspaces")
            if not isinstance(rows, list):
                raise FleetError(f"{self.path} has no trustedWorkspaces list; nothing was written")
            if any(same(item, home) for item in rows):
                return None
            rows.append(str(home))
            return dump_json(data, raw)

        trust_file.edit(self.path, change)

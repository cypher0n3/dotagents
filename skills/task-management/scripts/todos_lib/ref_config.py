"""Ref settings: the board's config section, the user's todos-config.yaml, and the built-ins, and the config command
(spec: task-management.md, Settings and Config Command)."""

from __future__ import annotations

import argparse
import os
import re
import sys
from collections.abc import Mapping
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, TextIO

from . import cli_tolerance, config_paths, locked_file, schema_lite, yaml_lite
from .io_ops import SCHEMA, TOOL

# The form of a kind or tracker name.
NAME = re.compile(r"^[a-z][a-z0-9_-]{0,31}$")

BUILT_IN_KINDS = (
    "initiative", "epic", "feature", "story", "task", "subtask", "bug", "spike", "issue", "pr", "milestone",
    "release", "sprint", "requirement", "spec",
    "project", "component", "module", "area", "system", "document", "section",
    "book", "part", "chapter", "scene", "character", "plot-thread", "location",
    "level", "quest", "mechanic", "asset", "encounter", "build",
    "other",
)
TRACKER_TYPES = ("github", "gitlab", "jira", "other")
BUILT_IN_TRACKERS = {
    "github": {"type": "github", "url": "https://github.com/{repo}/issues/{number}"},
    "gitlab": {"type": "gitlab", "url": "https://gitlab.com/{repo}/-/issues/{number}"},
    "jira": {"type": "jira"},
}
USER_FILE = Path("dotagents") / "todos-config.yaml"


@dataclass
class Settings:
    """The effective settings: each kind and tracker with the layer it comes from, board, user, or built-in."""
    user_file: Path
    kinds: dict[str, str] = field(default_factory=dict)
    trackers: dict[str, tuple[dict[str, Any], str]] = field(default_factory=dict)
    layers: dict[str, dict[str, Any]] = field(default_factory=dict)


def user_path(env: Mapping[str, str]) -> Path:
    """Return ${XDG_CONFIG_HOME:-~/.config}/dotagents/todos-config.yaml."""
    return config_paths.config_home(env) / USER_FILE


def config_schema() -> dict[str, Any]:
    """Return the schema of a config section, resolved from the todos schema."""
    return {**SCHEMA["$defs"]["config"], "$defs": SCHEMA["$defs"]}


def read_user(path: Path) -> dict[str, Any]:
    """Return the user's settings, {} for a missing file; raise ValueError for one that is unreadable or invalid."""
    if not path.exists():
        return {}
    try:
        value = yaml_lite.loads(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, yaml_lite.YamlLiteError) as error:
        raise ValueError(f"cannot read {path}: {error}") from error
    value = {} if value is None else value
    try:
        schema_lite.validate(value, config_schema())
    except schema_lite.SchemaValidationError as error:
        raise ValueError(f"{path} does not match the settings form: {error}") from error
    return value


def load(data: dict[str, Any], env: Mapping[str, str] | None = None, err: TextIO | None = None) -> Settings:
    """Return the effective settings of a board, its user file, and the built-ins; a bad user file is noted."""
    env = os.environ if env is None else env
    err = sys.stderr if err is None else err
    settings = Settings(user_path(env))
    try:
        user = read_user(settings.user_file)
    except ValueError as error:
        cli_tolerance.note_fix(err, f"ignored {settings.user_file}: {error}")
        user = {}
    settings.layers = {"board": data.get("config") or {}, "user": user,
                       "built-in": {"ref_kinds": list(BUILT_IN_KINDS), "trackers": BUILT_IN_TRACKERS}}
    for layer in ("built-in", "user", "board"):
        for kind in settings.layers[layer].get("ref_kinds") or []:
            settings.kinds.setdefault(kind, layer)
        for name, definition in (settings.layers[layer].get("trackers") or {}).items():
            settings.trackers[name] = (definition, layer)
    return settings


def describe(settings: Settings, board: Path) -> dict[str, Any]:
    """Return the effective settings as the config command prints them."""
    return {
        "board": str(board),
        "user_file": str(settings.user_file),
        "ref_kinds": {"board": list(settings.layers["board"].get("ref_kinds") or []),
                      "user": list(settings.layers["user"].get("ref_kinds") or []),
                      "built_in": list(BUILT_IN_KINDS)},
        "trackers": {name: {**definition, "from": layer} for name, (definition, layer) in settings.trackers.items()},
    }


def check_flags(parser: argparse.ArgumentParser, args: argparse.Namespace) -> None:
    """Report --type or --url without --tracker, and --tracker without --type, as usage errors with exit code 1."""
    if (args.type or args.url) and not args.tracker:
        parser.error("--type and --url need --tracker NAME", 1)
    if args.tracker and not args.type:
        parser.error("--tracker needs --type TYPE", 1)


def apply_changes(section: dict[str, Any], args: argparse.Namespace, target: str) -> list[str]:
    """Apply the config change flags to section in place; return a description of each change."""
    changes: list[str] = []
    kinds = list(section.get("ref_kinds") or [])
    for name in map(_name, args.remove_ref_kind or []):
        if name not in kinds:
            built_in = "; built-in kinds cannot be removed" if name in BUILT_IN_KINDS else ""
            raise ValueError(f"Ref kind '{name}' is not in {target}{built_in}")
        kinds.remove(name)
        changes.append(f"ref kind {name} removed")
    for name in map(_name, args.ref_kind or []):
        if name not in kinds:
            kinds.append(name)
            changes.append(f"ref kind {name} added")
    trackers = dict(section.get("trackers") or {})
    for name in map(_name, args.remove_tracker or []):
        if name not in trackers:
            raise ValueError(f"Tracker '{name}' is not in {target}")
        del trackers[name]
        changes.append(f"tracker {name} removed")
    if args.tracker:
        definition = {"type": args.type, **({"url": args.url} if args.url else {})}
        name = _name(args.tracker)
        if trackers.get(name) != definition:
            trackers[name] = definition
            changes.append(f"tracker {name} set")
    _set_or_drop(section, "ref_kinds", kinds)
    _set_or_drop(section, "trackers", trackers)
    return changes


def _name(text: str) -> str:
    """Return text folded to lower case; raise ValueError unless it fits the name form."""
    name = text.strip().casefold()
    if not NAME.match(name):
        raise ValueError(f"Invalid name '{text}': use a lower-case letter, then up to 31 letters, digits, - or _")
    return name


def _set_or_drop(section: dict[str, Any], key: str, value: Any) -> None:
    """Set key to a non-empty value, or delete it."""
    if value:
        section[key] = value
    else:
        section.pop(key, None)


def write_user(path: Path, args: argparse.Namespace) -> list[str]:
    """Apply the change flags to the user's file under its lock and write it; return the changes."""
    path.parent.mkdir(parents=True, exist_ok=True)
    with locked_file.locked(path):
        section = read_user(path)
        changes = apply_changes(section, args, f"user config ({path})")
        if changes:
            schema_lite.validate(section, config_schema())
            yaml_lite.dump_checked(section, path, TOOL)
    return changes

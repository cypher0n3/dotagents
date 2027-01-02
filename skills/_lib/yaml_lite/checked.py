"""The checked YAML writer for the fleet board and the daemon state (spec: agent-fleet.md, Board and State Writes)."""

from __future__ import annotations

import hashlib
import importlib
import os
from pathlib import Path

from .header import Tool, emit_stamped
from .nodes import YamlLiteError
from .parser import Parser

# locked_file is a sibling top-level package in skills/_lib, which every caller puts on sys.path.
locked_file = importlib.import_module("locked_file")
config_paths = importlib.import_module("config_paths")
GOOD_DIR = "agent-tool-good"
# Older tools kept the good copy beside the file as <name>.good; it is still read until the next good write.
LEGACY_GOOD_SUFFIX = ".good"


def loads(text: str) -> object:
    """Parse YAML text the way the package-level loads does, CRLF included."""
    return Parser(text.removeprefix("\ufeff").replace("\r\n", "\n")).parse()


def good_path(path: Path | str) -> Path:
    """Return the last good copy of path: $XDG_STATE_HOME/agent-tool-good/<path hash>-<name>, never beside it.

    <path hash> is the first 12 hex digits of the SHA-256 of the resolved path, so every writer and reader finds
    the same copy from the path alone (spec: agent-fleet.md, Board and State Writes).
    """
    real = Path(path).resolve()
    digest = hashlib.sha256(str(real).encode()).hexdigest()[:12]
    return config_paths.xdg_home(os.environ, "STATE") / GOOD_DIR / f"{digest}-{real.name}"


def legacy_good_path(path: Path | str) -> Path:
    """Return where older tools kept the last good copy: <name>.good beside path."""
    target = Path(path)
    return target.with_name(target.name + LEGACY_GOOD_SUFFIX)


def readable_good_path(path: Path | str) -> Path:
    """Return the good copy to read: good_path when it exists, else a legacy <name>.good beside path when that does."""
    good = good_path(path)
    legacy = legacy_good_path(path)
    return legacy if not good.exists() and legacy.exists() else good


def dump_checked(data: object, path: Path | str, tool: Tool) -> None:
    """Write data to path through a temporary file that must parse back equal to data before it is renamed.

    Once the temporary file parses back, the same text is written to the last good copy of good_path, the newest
    copy known to parse, and only then is the temporary file renamed over path; a crash at any step leaves path or
    the good copy parsable. A legacy <name>.good beside path is deleted once the new copy is written.
    The text starts with tool's do-not-edit comment, added when the file lacks it.
    The caller holds locked_file.locked(path) for concurrent writers.
    """
    target = Path(path)
    text = emit_stamped(data, tool)

    def check(tmp: Path) -> None:
        if loads(tmp.read_text(encoding="utf-8")) != data:
            raise YamlLiteError(f"{path}: the written YAML does not parse back to the data dumped")
        good = good_path(target)
        good.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
        locked_file.write_text_atomic(good, text)
        legacy_good_path(target).unlink(missing_ok=True)

    locked_file.write_text_atomic(target, text, check)

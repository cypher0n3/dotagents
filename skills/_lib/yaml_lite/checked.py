"""The checked YAML writer for the fleet board and the daemon state (spec: agent-fleet.md, Board and State Writes)."""

from __future__ import annotations

import importlib
from pathlib import Path

from .emitter import emit_document
from .nodes import YamlLiteError
from .parser import Parser

# locked_file is a sibling top-level package in skills/_lib, which every caller puts on sys.path.
locked_file = importlib.import_module("locked_file")
GOOD_SUFFIX = ".good"


def loads(text: str) -> object:
    """Parse YAML text the way the package-level loads does, CRLF included."""
    return Parser(text.removeprefix("﻿").replace("\r\n", "\n")).parse()


def good_path(path: Path | str) -> Path:
    """Return the last good copy of path: <name>.good beside it."""
    real = Path(path)
    return real.with_name(real.name + GOOD_SUFFIX)


def dump_checked(data: object, path: Path | str) -> None:
    """Write data to path through a temporary file that must parse back equal to data before it is renamed.

    Once the temporary file parses back, the same text is written to <name>.good, the newest copy known to parse,
    and only then is the temporary file renamed over path; a crash at any step leaves path or <name>.good
    parsable. The caller holds locked_file.locked(path) for concurrent writers.
    """
    target = Path(path)
    text = emit_document(data)

    def check(tmp: Path) -> None:
        if loads(tmp.read_text(encoding="utf-8")) != data:
            raise YamlLiteError(f"{path}: the written YAML does not parse back to the data dumped")
        locked_file.write_text_atomic(good_path(target), text)

    locked_file.write_text_atomic(target, text, check)

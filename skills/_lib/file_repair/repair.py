"""load_repaired: read, normalise, validate, copy, and rewrite one tool-maintained file (spec: file-repair.md)."""

from __future__ import annotations

import contextlib
import importlib
import os
import re
import tempfile
from collections.abc import Callable, Iterator
from dataclasses import dataclass, replace
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, ContextManager, TextIO

# Sibling top-level packages in skills/_lib, which every caller puts on sys.path.
yaml_lite = importlib.import_module("yaml_lite")
schema_lite = importlib.import_module("schema_lite")
cli_tolerance = importlib.import_module("cli_tolerance")

_BOM = "\ufeff"
_DUPLICATE = re.compile(r"duplicate key '(?P<key>[^']*)'")
# The last property name of a schema_lite error path, such as status in $.cards[2].status.
_SCHEMA_PATH = re.compile(r"(\w+)(?:\[\d+\])*\W*$")


class RepairError(cli_tolerance.ToolError):
    """Content with more than one plausible meaning; the message is `<file>:<line>: <what>; <remedy>`."""


class _Ambiguous(Exception):
    """An ambiguity found inside the data; the key names its line."""

    def __init__(self, key: str, message: str) -> None:
        super().__init__(message)
        self.key = key


def _no_extra(_data: Any, _text: str) -> list[str]:
    """The default Kind.normalise: a kind with no repairs of its own."""
    return []


@dataclass(frozen=True)
class Kind:
    """What one file in scope is: its schema, the tool's own check, its lock and writer, and its drift rules.

    check returns an error message or None, and locate returns the line its message points at, or None.
    normalise repairs what only this kind has, such as a derivable field,
    and returns a description of each repair it made; it also sees the file's text.
    """

    lock: Callable[[Path], ContextManager[Any]]
    write: Callable[[Any, Path], None]
    schema: dict | None = None
    check: Callable[[Any], str | None] = lambda _data: None
    locate: Callable[[str, str], int | None] = lambda _text, _message: None
    timestamp_keys: frozenset[str] = frozenset()
    timestamp_written: Callable[[str], bool] = lambda _value: True
    timestamp_form: str = "%Y-%m-%dT%H:%M:%SZ"
    normalise: Callable[[Any, str], list[str]] = _no_extra


def load_repaired(path: Path, kind: Kind, tool: str, stream: TextIO, dry_run: bool = False) -> Any:
    """Return the file's data with unambiguous drift repaired, rewriting the file only when something changed."""
    data, repairs, original = _normalised(path, kind)
    if not repairs:
        return data
    if dry_run:
        _validate(path, kind, data, original.decode("utf-8-sig", errors="replace"))
        for repair in repairs:
            cli_tolerance.note_fix(stream, f"would repair {path}: {repair}")
        return data
    with kind.lock(path):
        data, repairs, original = _normalised(path, kind)
        if not repairs:
            return data
        _validate(path, kind, data, original.decode("utf-8-sig", errors="replace"))
        copy = save_copy(path, tool, original)
        kind.write(data, path)
    for repair in repairs:
        cli_tolerance.note_fix(stream, f"repaired {path}: {repair}")
    cli_tolerance.note_fix(stream, f"saved the original as {copy}; the temporary directory may be cleared, so move "
                                   "the copy to a permanent location if you want to keep it")
    return data


def load_held(path: Path, kind: Kind, tool: str, stream: TextIO, dry_run: bool = False) -> Any:
    """Run load_repaired for a caller that already holds kind.lock(path), so the lock is not taken twice."""
    return load_repaired(path, replace(kind, lock=contextlib.nullcontext), tool, stream, dry_run)


@contextlib.contextmanager
def editing(path: Path, kind: Kind, tool: str, stream: TextIO, dry_run: bool = False) -> Iterator[Any]:
    """Hold kind.lock(path) while the block edits the file; yield its data with drift repaired, the repairs already
    written unless dry_run, so the caller neither locks nor reads the file again."""
    with kind.lock(path):
        yield load_held(path, kind, tool, stream, dry_run)


def _normalised(path: Path, kind: Kind) -> tuple[Any, list[str], bytes]:
    """Read, parse, and normalise the file in memory; return the data, the repairs made, and the original bytes."""
    original = path.read_bytes()
    try:
        text = original.decode("utf-8")
    except UnicodeDecodeError as error:
        line = original[:error.start].count(b"\n") + 1
        raise RepairError(f"{path}:{line}: the file is not UTF-8 text; rewrite that line in UTF-8") from error
    repairs: list[str] = []
    if text.startswith(_BOM):
        repairs.append("dropped the byte order mark")
    if "\r\n" in text:
        repairs.append("read CRLF line ends as LF")
    text = text.removeprefix(_BOM).replace("\r\n", "\n")
    data, text = _parse(path, text, repairs)
    if data is None:
        return data, repairs, original
    if hasattr(data, "yaml_newline"):
        data.yaml_newline = "\n"
    repairs.extend(f"rewrote the inline collection at line {line} in block style"
                   for line in getattr(data, "yaml_repairs", []))
    if kind.schema is not None:
        try:
            _walk(data, kind.schema, kind.schema, "", kind=kind, repairs=repairs)
        except _Ambiguous as error:
            raise RepairError(f"{path}:{_line_of(text, error.key)}: {error}") from error
    repairs.extend(kind.normalise(data, text))
    return data, repairs, original


def _parse(path: Path, text: str, repairs: list[str]) -> tuple[Any, str]:
    """Parse text, dropping a repeated key whose value equals the earlier value of that key in the same mapping."""
    while True:
        try:
            return yaml_lite.loads(text), text
        except yaml_lite.YamlLiteError as error:
            lines = text.split("\n")
            match = _DUPLICATE.search(str(error))
            if not (match and error.line):
                raise RepairError(f"{path}:{error.line or 1}: {_bare(error)}; {_remedy(None)}") from error
            key, later = match["key"], error.line - 1
            earlier = _earlier_key(lines, later)
            if earlier is None or _key_value(lines, earlier) != _key_value(lines, later):
                where = "" if earlier is None else f" at lines {earlier + 1} and {later + 1} differ"
                raise RepairError(f"{path}:{error.line}: {_bare(error)}{where}; {_remedy(key)}") from error
            repairs.append(f"dropped the repeated key {key} at line {error.line}")
            text = "\n".join(lines[:later] + lines[later + len(_key_block(lines, later)):])


def _key_column(line: str) -> int:
    """Return the column where a mapping key starts, past indentation and any list dashes."""
    column = len(line) - len(line.lstrip(" "))
    while line.startswith("- ", column) or line[column:] == "-":
        column += 2
        column += len(line[column:]) - len(line[column:].lstrip(" "))
    return column


def _significant(line: str) -> bool:
    """Return whether line holds content, not only whitespace or a comment."""
    return bool(line.strip()) and not line.lstrip().startswith("#")


def _earlier_key(lines: list[str], later: int) -> int | None:
    """Return the index of the earlier line holding key in the same mapping as the line at later, if any."""
    column = _key_column(lines[later])
    head = lines[later][column:]
    for index in range(later - 1, -1, -1):
        line = lines[index]
        if not _significant(line):
            continue
        indent = len(line) - len(line.lstrip(" "))
        if indent > column:
            continue
        if _key_column(line) == column and line[column:].partition(":")[0] == head.partition(":")[0]:
            return index
        if indent < column or line.lstrip().startswith("- "):
            return None
    return None


def _key_block(lines: list[str], start: int) -> list[str]:
    """Return the key's line and the lines indented under it."""
    column = _key_column(lines[start])
    end = start + 1
    while end < len(lines) and (not lines[end].strip() or len(lines[end]) - len(lines[end].lstrip(" ")) > column):
        end += 1
    while end > start + 1 and not lines[end - 1].strip():
        end -= 1
    return lines[start:end]


def _key_value(lines: list[str], start: int) -> Any:
    """Return the parsed value of the key at start, alone, so two occurrences compare by value."""
    block = _key_block(lines, start)
    column = _key_column(block[0])
    snippet = "\n".join([block[0][column:]] + [line[column:] for line in block[1:]])
    try:
        return ("value", yaml_lite.loads(snippet))
    except yaml_lite.YamlLiteError:
        return ("text", start)


def _bare(error: Exception) -> str:
    """Return the error message without yaml_lite's `line N: ` prefix, which the caller states itself."""
    return re.sub(r"^line \d+: ", "", str(error))


def _remedy(key: str | None) -> str:
    """Return the one edit that resolves a parse failure, or a duplicate of key when key is given."""
    if key is not None:
        return f"keep one of the two values of {key} and delete the other"
    return "fix that line so the file is valid YAML"


def _walk(value: Any, schema: dict, root: dict, where: str, *, kind: Kind, repairs: list[str]) -> Any:
    """Repair key order, enum case, and timestamp form below value in place; return the repaired value."""
    schema = schema_lite.resolve(schema, root)
    if isinstance(value, dict):
        _schema_order(value, schema, where, repairs)
        for key, item in list(value.items()):
            child = (schema.get("properties") or {}).get(key)
            spot = f"{where}.{key}" if where else str(key)
            if isinstance(item, str) and key in kind.timestamp_keys:
                value[key] = _timestamp(item, spot, kind, repairs)
            elif child is not None:
                value[key] = _walk(item, child, root, spot, kind=kind, repairs=repairs)
    elif isinstance(value, list) and isinstance(schema.get("items"), dict):
        for index, item in enumerate(value):
            value[index] = _walk(item, schema["items"], root, f"{where}[{index}]", kind=kind, repairs=repairs)
    elif isinstance(value, str):
        return _enum(value, schema, where, repairs)
    return value


def schema_order(value: Any, schema: dict, root: dict | None = None) -> Any:
    """Put every mapping in value in its schema's properties order, in place, so a tool writes no drift."""
    root = schema if root is None else root
    schema = schema_lite.resolve(schema, root)
    if isinstance(value, dict):
        _schema_order(value, schema, "", [])
        for key, item in value.items():
            child = (schema.get("properties") or {}).get(key)
            if child is not None:
                schema_order(item, child, root)
    elif isinstance(value, list) and isinstance(schema.get("items"), dict):
        for item in value:
            schema_order(item, schema["items"], root)
    return value


def _schema_order(value: dict, schema: dict, where: str, repairs: list[str]) -> None:
    """Put a mapping's keys in the schema's properties order, in place, unlisted keys after in their own order.

    Each key is moved to the end with the plain dict operations, which leave the yaml_lite comment records alone.
    """
    listed = list(schema.get("properties") or {})
    wanted = [key for key in listed if key in value] + [key for key in value if key not in listed]
    if list(value) == wanted:
        return
    for key in wanted:
        dict.__setitem__(value, key, dict.pop(value, key))
    repairs.append(f"put the keys of {where or 'the top level'} in the schema order")


def _enum(value: str, schema: dict, where: str, repairs: list[str]) -> str:
    """Return the one enum or const value equal to value ignoring case, else value; two such values are ambiguous."""
    choices = [*(schema.get("enum") or []), *([schema["const"]] if "const" in schema else [])]
    if value in choices:
        return value
    matches = [choice for choice in choices if isinstance(choice, str) and choice.casefold() == value.casefold()]
    if len(matches) > 1:
        raise _Ambiguous(re.findall(r"[A-Za-z_]\w*", where)[-1],
                         f"{where}: {value!r} equals {', '.join(matches)} once case is ignored; "
                         "write one of them exactly")
    if matches:
        repairs.append(f"read {where} {value} as {matches[0]}")
        return str(matches[0])
    return value


def _timestamp(value: str, where: str, kind: Kind, repairs: list[str]) -> str:
    """Return value in the kind's timestamp form when it is an accepted timestamp the tool does not write."""
    if kind.timestamp_written(value):
        return value
    moment = cli_tolerance.parse_timestamp(value)
    if moment is None:
        return value
    written = moment.astimezone(timezone.utc).strftime(kind.timestamp_form)
    repairs.append(f"read {where} {value} as {written}")
    return written


def _validate(path: Path, kind: Kind, data: Any, text: str) -> None:
    """Raise RepairError at the offending key's line when the schema or the tool's own check rejects data."""
    errors = [str(error) for error in schema_lite.iter_errors(_plain(data), kind.schema)] if kind.schema else []
    message = errors[0] if errors else kind.check(data)
    if message is None:
        return
    quoted = re.search(r"property '([^']+)'", message)
    found = _SCHEMA_PATH.search(message.split(":", 1)[0]) if errors else None
    key = None
    if quoted:
        key = quoted.group(1)
    elif found:
        key = found.group(1)
    line = None if key else kind.locate(text, message)
    raise RepairError(f"{path}:{line or _line_of(text, key)}: {message}; "
                      "edit that line so the file is valid, or restore it from the tool's last write")


def _line_of(text: str, key: str | None) -> int:
    """Return the first line number holding `key:`, or 1 when key is None or not found."""
    if key:
        for number, line in enumerate(text.split("\n"), start=1):
            if line.strip().lstrip("- ").startswith(f"{key}:"):
                return number
    return 1


def _plain(data: Any) -> Any:
    """Return data as plain dicts and lists with string keys, the form schema_lite validates."""
    if isinstance(data, dict):
        return {str(key): _plain(value) for key, value in data.items()}
    if isinstance(data, list):
        return [_plain(item) for item in data]
    return data


def save_copy(path: Path, tool: str, original: bytes) -> Path:
    """Copy the original bytes to ${TMPDIR:-/tmp}/agent-tool-repair/<tool>/<UTC stamp>-<name>, user-only."""
    base = Path(os.environ.get("TMPDIR") or tempfile.gettempdir()) / "agent-tool-repair" / tool
    try:
        base.mkdir(parents=True, exist_ok=True, mode=0o700)
        os.chmod(base.parent, 0o700)
        os.chmod(base, 0o700)
        stem = f"{datetime.now(timezone.utc):%Y%m%dT%H%M%SZ}-{path.name}"
        target, descriptor = _exclusive(base, stem)
        with os.fdopen(descriptor, "wb") as handle:
            handle.write(original)
    except OSError as error:
        raise RepairError(f"{path}:1: cannot save a copy before repairing it ({error}); "
                          "make the temporary directory writable") from error
    return target


def _exclusive(base: Path, stem: str) -> tuple[Path, int]:
    """Create base/stem, or base/stem-1, -2, and so on when it exists; return the path and its descriptor."""
    suffix = 0
    while True:
        target = base / (f"{stem}-{suffix}" if suffix else stem)
        try:
            return target, os.open(target, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        except FileExistsError:
            suffix += 1

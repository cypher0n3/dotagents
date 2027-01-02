"""Round-trip reading and writing of the YAML subset in docs/specs/yaml-lite.md, standard library only."""

from __future__ import annotations

from pathlib import Path

from . import checked
from .checked import dump_checked
from .emitter import emit_document
from .header import Tool, emit_stamped, stamp
from .nodes import CommentedMap, CommentedSeq, YamlLiteError
from .parser import Parser

__all__ = [
    "CommentedMap", "CommentedSeq", "Tool", "YamlLiteError", "checked", "dump", "dump_checked", "dumps",
    "dumps_stamped", "load", "loads", "stamp",
]


def loads(text: str) -> object:
    """Parse YAML text; return a CommentedMap or CommentedSeq, or None for an empty document.

    A leading byte order mark is dropped, and CRLF line ends are read as LF and remembered
    on the root, so dumps writes them back.
    """
    text = text.removeprefix("\ufeff")
    newline = "\r\n" if "\r\n" in text else "\n"
    root = Parser(text.replace("\r\n", "\n")).parse()
    if root is not None:
        root.yaml_newline = newline  # type: ignore[union-attr]
    return root


def dumps(data: object) -> str:
    """Return data as YAML text, keeping any comments, style, and line ends it was loaded with."""
    return emit_document(data)


def dumps_stamped(data: object, tool: Tool) -> str:
    """Return data as YAML for a file a tool writes: dumps with the tool's do-not-edit comment as the first line."""
    return emit_stamped(data, tool)


def load(path: Path | str) -> object:
    """Parse the YAML file at path; a file that is not UTF-8 raises YamlLiteError, like any other unreadable YAML."""
    try:
        text = Path(path).read_text(encoding="utf-8-sig", newline="")
    except UnicodeDecodeError as error:
        raise YamlLiteError(f"not UTF-8 text (byte {error.start})") from error
    return loads(text)


def dump(data: object, path: Path | str, tool: Tool) -> None:
    """Write data to path as dumps_stamped returns it, without a byte order mark."""
    Path(path).write_text(dumps_stamped(data, tool), encoding="utf-8", newline="")

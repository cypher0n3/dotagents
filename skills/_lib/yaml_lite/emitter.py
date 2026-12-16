"""Write dicts, lists, and scalars as the supported YAML subset, keeping loaded comments and style."""

from __future__ import annotations

from .nodes import Comment, CommentedSeq, Entry, YamlLiteError, same_value
from .scalars import format_scalar, format_string

DEFAULT_INDENT = 2


def emit_document(data: object) -> str:
    """Return the YAML text for a root mapping or sequence."""
    if not isinstance(data, (dict, list)):
        raise YamlLiteError("the document root must be a mapping or a sequence")
    emitter = _Emitter()
    emitter.out.extend(getattr(data, "yaml_header", []))
    if not data:
        emitter.out.append("{}" if isinstance(data, dict) else "[]")
    elif isinstance(data, dict):
        emitter.mapping(data, 0, None)
    else:
        emitter.sequence(data, 0)
    emitter.out.extend(getattr(data, "yaml_footer", []))
    newline = getattr(data, "yaml_newline", "\n")
    return newline.join(emitter.out) + newline


def _indent_of(container: object) -> int:
    """Return the loaded indentation of container, or the default for a plain or new one."""
    indent = getattr(container, "yaml_indent", None)
    return DEFAULT_INDENT if indent is None else indent


class _Emitter:
    """Collect the output lines of one document."""

    def __init__(self) -> None:
        self.out: list[str] = []
        # A sequence written without layout metadata copies the indentation of the
        # nearest enclosing loaded sequence, so new entries match the file's style.
        self.sequence_indent = DEFAULT_INDENT

    def comments(self, before: list[Comment], column: int) -> None:
        """Write the comments and blank lines kept before an entry at column."""
        for offset, text in before:
            self.out.append(" " * max(0, column + offset) + text if text else "")

    def mapping(self, mapping: dict, column: int, first_prefix: str | None) -> None:
        """Write a non-empty mapping with keys at column; the first key may follow a `- ` prefix."""
        entries: dict[str, Entry] = getattr(mapping, "yaml_entries", {})
        for index, (key, value) in enumerate(mapping.items()):
            if not isinstance(key, str):
                raise YamlLiteError(f"mapping keys must be strings, got {key!r}")
            entry = entries.get(key)
            prefix = first_prefix if not index and first_prefix is not None else " " * column
            key_text = entry.key_text if entry and entry.key_text else format_string(key)
            if entry:
                self.comments(entry.before, column)
            self.value(f"{prefix}{key_text}:", value, column, entry)

    def sequence(self, sequence: list, column: int) -> None:
        """Write a non-empty sequence with its dashes at column."""
        saved = self.sequence_indent
        own = getattr(sequence, "yaml_indent", None)
        self.sequence_indent = saved if own is None else own
        dash = " " * column + "-"
        for index, item in enumerate(sequence):
            if isinstance(item, dict) and item:
                gap = max(DEFAULT_INDENT, _indent_of(item))
                self.comments(getattr(item, "yaml_item_before", []), column)
                self.mapping(item, column + gap, dash + " " * (gap - 1))
                continue
            entry = sequence.entry_for(index, item) if isinstance(sequence, CommentedSeq) else None
            if entry:
                self.comments(entry.before, column)
            self.value(dash, item, column, entry, in_sequence=True)
        self.sequence_indent = saved

    def value(self, head: str, value: object, column: int, entry: Entry | None, in_sequence: bool = False) -> None:
        """Write the line that ends in head, followed by value inline or as a nested block."""
        trailing = entry.trailing if entry else ""
        if isinstance(value, list) and value and in_sequence:
            raise YamlLiteError("nested sequences are not supported")
        if isinstance(value, dict) and value:
            self.out.append(head + trailing)
            self.mapping(value, column + _indent_of(value), None)
            return
        if isinstance(value, list) and value:
            self.out.append(head + trailing)
            indent = getattr(value, "yaml_indent", None)
            self.sequence(value, column + (self.sequence_indent if indent is None else indent))
            return
        text, body = scalar_text(value, column, entry)
        self.out.append(f"{head} {text}{trailing}" if text else head + trailing)
        self.out.extend(body)


def scalar_text(value: object, column: int, entry: Entry | None) -> tuple[str, list[str]]:
    """Return the inline text for a scalar or empty collection, and a block scalar's body lines."""
    if isinstance(value, dict):
        return "{}", []
    if isinstance(value, list):
        return "[]", []
    raw = entry.raw if entry else None
    if raw is not None and same_value(raw.value, value) and (raw.body is None or raw.column == column):
        return raw.text, list(raw.body or [])
    if isinstance(value, str) and "\n" in value:
        block = literal_block(value, column)
        if block is not None:
            return block
    return format_scalar(value), []


def literal_block(value: str, column: int) -> tuple[str, list[str]] | None:
    """Return a `|` block scalar for value, or None when a block cannot hold it exactly."""
    content = value.rstrip("\n")
    newlines = len(value) - len(content)
    if newlines > 1:
        return None  # a |+ block would merge with the blank lines that follow it
    header = "|" if newlines else "|-"
    lines = content.split("\n")
    printable = all(char == "\t" or char.isprintable() for char in content.replace("\n", ""))
    first = next((line for line in lines if line), "")
    if not content.strip() or first[:1] in (" ", "\t") or not printable:
        return None
    if any(line and not line.strip() for line in lines):
        return None
    pad = " " * (column + DEFAULT_INDENT)
    body = [pad + line if line else "" for line in lines]
    return header, body

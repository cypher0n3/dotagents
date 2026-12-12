"""Containers that remember the comments and layout of the YAML they were read from."""

from __future__ import annotations

from dataclasses import dataclass, field


class YamlLiteError(ValueError):
    """YAML outside the supported subset, or a value that cannot be written; names the line when known."""

    def __init__(self, message: str, line: int | None = None) -> None:
        self.line = line
        super().__init__(f"line {line}: {message}" if line is not None else message)


# A full-line comment or blank line: its column offset from the entry it precedes,
# and its text without indentation ("" for a blank line).
Comment = tuple[int, str]


@dataclass
class RawScalar:
    """A scalar as written: its value, the column it hung from, and its source text.

    `text` is the inline text after `key: ` or `- `, or for a block scalar its
    header; `body` holds a block scalar's lines exactly as read.
    """

    value: object
    column: int
    text: str
    body: list[str] | None = None


@dataclass
class Entry:
    """What surrounds one mapping key or sequence item in the source."""

    before: list[Comment] = field(default_factory=list)
    trailing: str = ""  # the trailing comment with the spaces before it, e.g. "  # note"
    raw: RawScalar | None = None
    key_text: str | None = None  # a mapping key's source spelling


class CommentedMap(dict):
    """A dict that remembers per-key comments, key spelling, and scalar style."""

    def __init__(self, *args: object, **kwargs: object) -> None:
        super().__init__(*args, **kwargs)
        self.yaml_entries: dict[str, Entry] = {}
        self.yaml_indent: int | None = None  # column offset from the parent key or dash
        self.yaml_item_before: list[Comment] = []  # comments before the "- " line of a sequence item
        self.yaml_header: list[str] = []
        self.yaml_footer: list[str] = []
        self.yaml_repairs: list[int] = []  # on a root: lines whose flow collections were read
        self.yaml_newline = "\n"  # on a root: the line end the file was read with

    def __delitem__(self, key: object) -> None:
        super().__delitem__(key)
        self.yaml_entries.pop(key, None)  # type: ignore[call-overload]

    def pop(self, key: object, *default: object) -> object:
        """Remove key and its comments; return its value, or default when it is absent."""
        self.yaml_entries.pop(key, None)  # type: ignore[call-overload]
        return super().pop(key, *default)

    def popitem(self) -> tuple[object, object]:
        """Remove the last key and its comments; return the pair."""
        key, value = super().popitem()
        self.yaml_entries.pop(key, None)  # type: ignore[call-overload]
        return key, value

    def clear(self) -> None:
        """Remove every key and its comments."""
        super().clear()
        self.yaml_entries.clear()


class CommentedSeq(list):
    """A list that remembers per-item comments and scalar style."""

    def __init__(self, *args: object) -> None:
        super().__init__(*args)
        # Every item's entry by position, kept with the value it described, so a
        # scalar's entry is only reused while that position still holds that value.
        # Mapping items hold an empty placeholder, which keeps the positions aligned.
        self.yaml_entries: list[tuple[object, Entry]] = []
        self.yaml_indent: int | None = None
        self.yaml_header: list[str] = []
        self.yaml_footer: list[str] = []
        self.yaml_repairs: list[int] = []
        self.yaml_newline = "\n"

    def entry_for(self, index: int, value: object) -> Entry | None:
        """Return the source entry for the scalar at index, if it still holds the same value."""
        if index >= len(self.yaml_entries):
            return None
        original, entry = self.yaml_entries[index]
        return entry if same_value(original, value) else None


def same_value(left: object, right: object) -> bool:
    """Return whether two scalars are equal and of the same type, so True never matches 1."""
    return type(left) is type(right) and left == right

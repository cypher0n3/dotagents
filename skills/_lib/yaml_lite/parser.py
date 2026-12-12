"""Parse the supported YAML subset into CommentedMap and CommentedSeq trees."""

from __future__ import annotations

from dataclasses import dataclass, field

from .flow import parse_flow
from .nodes import Comment, CommentedMap, CommentedSeq, Entry, RawScalar, YamlLiteError
from .scalars import parse_inline, parse_key

_BLOCK_HEADERS = ("|", "|-", "|+", ">", ">-", ">+")


@dataclass
class Line:
    """One content line: its number, indentation, text without the comment, and what came before it."""

    number: int
    indent: int
    text: str
    trailing: str = ""
    before: list[Comment] = field(default_factory=list)

    @property
    def is_item(self) -> bool:
        return self.text == "-" or self.text.startswith("- ")


def split_comment(text: str) -> tuple[str, str]:
    """Split unindented line text into its content and its trailing comment with the spaces before it."""
    text = text.rstrip()
    index = 0
    while text.startswith("- ", index):
        index += 2
    at_token_start = True
    flow_depth = 0  # inside [ ] or { }, a quote may also open after '[', '{', or ','
    while index < len(text):
        char = text[index]
        if char == "#" and (not index or text[index - 1] in " \t"):
            content = text[:index].rstrip()
            return content, text[len(content):]
        if at_token_start and char in "'\"":
            close = _quote_end(text, index)
            if close < 0:
                return text, ""  # the scalar parser reports the unclosed quote
            index, at_token_start = close + 1, False
            continue
        if char == ":" and text[index + 1:index + 2] in (" ", ""):
            index += 1
            while text.startswith(" ", index):
                index += 1
            at_token_start = True
            continue
        if at_token_start and char in "[{":
            flow_depth += 1
        elif flow_depth and char in "]}":
            flow_depth -= 1
        at_token_start = (flow_depth > 0 and char in "[{,") or (at_token_start and char == " ")
        index += 1
    return text, ""


def _quote_end(text: str, start: int) -> int:
    """Return the index of the quote closing the quoted scalar opened at start, or -1."""
    quote = text[start]
    index = start + 1
    while index < len(text):
        if quote == '"' and text[index] == "\\":
            index += 2
        elif text[index] == quote and quote == "'" and text.startswith("'", index + 1):
            index += 2
        elif text[index] == quote:
            return index
        else:
            index += 1
    return -1


class Parser:
    """A single-pass parser over the lines of one document."""

    def __init__(self, text: str) -> None:
        self.lines = text.split("\n")
        if self.lines and not self.lines[-1]:
            self.lines.pop()
        self.position = 0
        self.peeked: Line | None = None
        self.repairs: list[int] = []  # lines whose flow collections load as block style

    def parse(self) -> object:
        """Parse the document and return its root mapping or sequence, or None when it is empty."""
        header = self._header()
        first = self.peek()
        if first is None:
            return None
        if first.indent:
            raise YamlLiteError("the document must start at column 0", first.number)
        # The header was taken separately, so the first entry has nothing before it.
        root = self._empty_root() if first.text in ("{}", "[]") else self.block(0)
        leftover = self.peek()
        if leftover is not None:
            raise YamlLiteError("unexpected indentation", leftover.number)
        root.yaml_header = header  # type: ignore[union-attr]
        root.yaml_repairs = self.repairs  # type: ignore[union-attr]
        root.yaml_footer = [raw.rstrip() if raw.strip() else "" for raw in self.lines[self.position:]]
        return root

    def _empty_root(self) -> CommentedMap | CommentedSeq:
        """Take a root written as a flow `{}` or `[]`, the form dumps gives an empty root."""
        return CommentedMap() if self.take().text == "{}" else CommentedSeq()

    def _header(self) -> list[str]:
        """Take the comments, blank lines, and optional `---` before the first content line."""
        header = []
        while self.position < len(self.lines):
            raw = self.lines[self.position]
            stripped = raw.strip()
            if stripped == "---" and "---" not in header:
                header.append("---")
            elif stripped and not stripped.startswith("#"):
                break
            else:
                header.append(raw.rstrip() if stripped else "")
            self.position += 1
        return header

    def peek(self) -> Line | None:
        """Return the next content line without consuming it, gathering the comments before it."""
        if self.peeked is not None:
            return self.peeked
        before: list[Comment] = []
        start = self.position
        while self.position < len(self.lines):
            raw = self.lines[self.position]
            number = self.position + 1
            self.position += 1
            stripped = raw.lstrip(" ")
            if stripped.startswith("\t") or (not stripped.strip() and "\t" in raw):
                raise YamlLiteError("indent with spaces, not tabs", number)
            indent = len(raw) - len(stripped)
            if not stripped.strip():
                before.append((0, ""))
                continue
            if stripped.startswith("#"):
                before.append((indent, stripped.rstrip()))
                continue
            self._reject_document_markers(stripped, number)
            text, trailing = split_comment(stripped)
            self.peeked = Line(number, indent, text, trailing, [(col - indent if txt else 0, txt)
                                                                for col, txt in before])
            return self.peeked
        self.position = start
        return None

    @staticmethod
    def _reject_document_markers(stripped: str, number: int) -> None:
        if stripped.rstrip() in ("---", "...") or stripped.startswith(("--- ", "... ")):
            raise YamlLiteError("multiple documents and document markers are not supported", number)

    def take(self) -> Line:
        """Consume and return the peeked line."""
        line = self.peek()
        if line is None:
            raise YamlLiteError("unexpected end of document")
        self.peeked = None
        return line

    def push_back(self, line: Line) -> None:
        """Make line the next one peek returns."""
        self.peeked = line

    def block(self, indent: int) -> CommentedMap | CommentedSeq:
        """Parse the mapping or sequence whose entries sit at indent."""
        first = self.peek()
        return self.sequence(indent) if first is not None and first.is_item else self.mapping(indent)

    def mapping(self, indent: int) -> CommentedMap:
        """Parse a block mapping whose keys sit at indent."""
        result = CommentedMap()
        while (line := self.peek()) is not None and line.indent == indent and not line.is_item:
            self.take()
            parsed = parse_key(line.text, line.number)
            if parsed is None:
                parse_inline(line.text, line.number)
                raise YamlLiteError("expected 'key: value'", line.number)
            key, key_text, rest = parsed
            if key in result:
                raise YamlLiteError(f"duplicate key {key!r}", line.number)
            entry = Entry(before=line.before, trailing=line.trailing, key_text=key_text)
            result[key] = self._value(rest, indent, line, entry, allow_same_indent_seq=True)
            result.yaml_entries[key] = entry
        self._check_end(indent, "expected 'key: value'")
        return result

    def sequence(self, indent: int) -> CommentedSeq:
        """Parse a block sequence whose dashes sit at indent."""
        result = CommentedSeq()
        while (line := self.peek()) is not None and line.indent == indent and line.is_item:
            self.take()
            content = line.text[1:].lstrip(" ")
            if content == "-" or content.startswith("- "):
                raise YamlLiteError("nested sequences are not supported", line.number)
            gap = len(line.text) - len(content)
            if content[:1] not in ("", "|", ">", "[", "{") and parse_key(content, line.number) is not None:
                item = self._item_mapping(line, indent, gap, content)
                result.append(item)
                result.yaml_entries.append((item, Entry()))
                continue
            entry = Entry(before=line.before, trailing=line.trailing)
            value = self._value(content, indent, line, entry, allow_same_indent_seq=False)
            if isinstance(value, list) and value:
                raise YamlLiteError("nested sequences are not supported", line.number)
            if isinstance(value, CommentedMap) and value:
                # A repaired `- {k: v}` item: the dash line becomes its first key's line.
                value.yaml_item_before = line.before
                value.yaml_entries[next(iter(value))] = Entry(trailing=line.trailing)
                result.append(value)
                result.yaml_entries.append((value, Entry()))
                continue
            result.append(value)
            result.yaml_entries.append((value, entry))
        # A key line at this indent ends a sequence that sits at its parent key's column.
        self._check_end(indent, None)
        return result

    def _item_mapping(self, line: Line, indent: int, gap: int, content: str) -> CommentedMap:
        """Parse a mapping that starts on a `- key: value` line."""
        self.push_back(Line(line.number, indent + gap, content, line.trailing))
        item = self.mapping(indent + gap)
        item.yaml_indent = gap
        item.yaml_item_before = line.before
        return item

    def _check_end(self, indent: int, message: str | None) -> None:
        line = self.peek()
        if line is not None and line.indent > indent:
            raise YamlLiteError("unexpected indentation", line.number)
        if line is not None and line.indent == indent and message:
            raise YamlLiteError(message, line.number)

    def _value(self, rest: str, indent: int, line: Line, entry: Entry, allow_same_indent_seq: bool) -> object:
        """Parse what follows `key:` or `-`: an inline scalar, a block scalar, or a nested block."""
        if rest[:1] in ("|", ">"):
            value, body = self._block_scalar(rest, indent, line.number)
            entry.raw = RawScalar(value, indent, rest, body)
            return value
        if rest[:1] in ("[", "{") and rest not in ("[]", "{}"):
            self.repairs.append(line.number)
            return parse_flow(rest, line.number)
        if rest:
            value = parse_inline(rest, line.number)
            if isinstance(value, dict):
                value = CommentedMap()
            elif isinstance(value, list):
                value = CommentedSeq()
            else:
                entry.raw = RawScalar(value, indent, rest)
            return value
        following = self.peek()
        if following is not None and following.indent > indent:
            if not allow_same_indent_seq:
                raise YamlLiteError("a nested block after a bare '-' is not supported", following.number)
            child = self.block(following.indent)
            child.yaml_indent = following.indent - indent
            return child
        if allow_same_indent_seq and following is not None and following.indent == indent and following.is_item:
            child = self.sequence(indent)
            child.yaml_indent = 0
            return child
        entry.raw = RawScalar(None, indent, "")
        return None

    def _block_scalar(self, header: str, indent: int, number: int) -> tuple[str, list[str]]:
        """Read a `|` or `>` block scalar's body; return its value and its raw lines."""
        if header not in _BLOCK_HEADERS:
            raise YamlLiteError(f"unsupported block scalar header {header!r}", number)
        body: list[str] = []
        content_indent = None
        while self.position < len(self.lines):
            raw = self.lines[self.position]
            if raw.strip():
                current = len(raw) - len(raw.lstrip(" "))
                if current <= indent:
                    break
                content_indent = content_indent if content_indent is not None else current
                if current < content_indent:
                    raise YamlLiteError("block scalar line is indented less than its first line",
                                        self.position + 1)
            body.append(raw)
            self.position += 1
        keep = header.endswith("+")
        while body and not body[-1].strip() and not keep:
            body.pop()
            self.position -= 1
        self._check_blank_lines(body, content_indent, number)
        lines = [raw[content_indent:] if raw.strip() else "" for raw in body] if content_indent else []
        return fold_block(lines, header), body

    @staticmethod
    def _check_blank_lines(body: list[str], content_indent: int | None, number: int) -> None:
        """Reject whitespace-only block lines that a full YAML reader would read as content or an error."""
        for offset, raw in enumerate(body, start=1):
            if raw.strip() or not raw:
                continue
            if "\t" in raw or content_indent is None or len(raw) > content_indent:
                raise YamlLiteError("a whitespace-only line in a block scalar is not supported; leave it empty",
                                    number + offset)


def fold_block(lines: list[str], header: str) -> str:
    """Return a block scalar's value from its unindented lines, applying folding and chomping."""
    trailing = 0
    while lines and not lines[-1]:
        lines = lines[:-1]
        trailing += 1
    if not lines:
        return "\n" * trailing if header.endswith("+") else ""
    if header.startswith(">"):
        text = _fold(lines)
    else:
        text = "\n".join(lines)
    if header.endswith("-"):
        return text
    if header.endswith("+"):
        return text + "\n" * (trailing + 1)
    return text + "\n"


def _fold(lines: list[str]) -> str:
    """Join folded lines: a single break between normal lines becomes a space."""
    out = [lines[0]]
    empty_run = 0
    previous = lines[0]
    for line in lines[1:]:
        if not line:
            empty_run += 1
            continue
        more_indented = previous.startswith((" ", "\t")) or line.startswith((" ", "\t"))
        if more_indented:
            out.append("\n" + "\n" * empty_run)
        else:
            out.append("\n" * empty_run if empty_run else " ")
        out.append(line)
        previous, empty_run = line, 0
    return "".join(out)

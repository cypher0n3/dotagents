"""Read a single-line flow collection, such as [a, 'b, c'] or {k: v}, for repair into block style."""

from __future__ import annotations

from .nodes import CommentedMap, CommentedSeq, YamlLiteError
from .scalars import check_plain, parse_double_quoted, parse_single_quoted, resolve_plain

# Characters that end a plain scalar inside a flow collection.
_PLAIN_ENDS = ",[]{}"


def parse_flow(text: str, line: int) -> CommentedMap | CommentedSeq:
    """Parse text, a whole flow collection on one line; raise YamlLiteError for anything ambiguous."""
    parser = _FlowParser(text, line)
    value = parser.collection()
    parser.skip_spaces()
    if parser.index != len(text):
        raise YamlLiteError("unexpected text after a flow collection", line)
    return value


class _FlowParser:
    def __init__(self, text: str, line: int) -> None:
        self.text = text
        self.line = line
        self.index = 0

    def error(self, message: str) -> YamlLiteError:
        return YamlLiteError(message, self.line)

    def peek(self) -> str:
        if self.index >= len(self.text):
            raise self.error("multi-line flow collections are not supported; close it on the same line")
        return self.text[self.index]

    def skip_spaces(self) -> None:
        while self.text.startswith(" ", self.index):
            self.index += 1

    def collection(self) -> CommentedMap | CommentedSeq:
        opener = self.peek()
        self.index += 1
        return self.sequence() if opener == "[" else self.mapping()

    def node(self) -> object:
        self.skip_spaces()
        return self.collection() if self.peek() in "[{" else self.scalar()

    def sequence(self) -> CommentedSeq:
        result = CommentedSeq()
        while not self._closes("]"):
            item = self.node()
            if isinstance(item, list):
                raise self.error("nested sequences are not supported")
            self.skip_spaces()
            if self.peek() == ":":
                raise self.error("a 'key: value' pair inside a flow sequence is not supported")
            result.append(item)
            self._separator("]")
        return result

    def mapping(self) -> CommentedMap:
        result = CommentedMap()
        while not self._closes("}"):
            self.skip_spaces()
            key = self.scalar()
            if not isinstance(key, str):
                raise self.error(f"flow mapping key {key!r} is not a string; quote it")
            if key in result:
                raise self.error(f"duplicate key {key!r}")
            self.skip_spaces()
            if self.peek() != ":":
                raise self.error("expected ':' after a flow mapping key")
            self.index += 1
            if self.peek() not in " ,}":
                raise self.error("expected a space after ':' in a flow mapping")
            self.skip_spaces()
            result[key] = None if self.peek() in ",}" else self.node()
            self._separator("}")
        return result

    def _closes(self, closer: str) -> bool:
        """Consume closer if it comes next, ending the collection."""
        self.skip_spaces()
        if self.peek() == closer:
            self.index += 1
            return True
        return False

    def _separator(self, closer: str) -> None:
        """Consume the comma between entries, or check the collection closes next."""
        self.skip_spaces()
        if self.peek() == ",":
            self.index += 1
        elif self.peek() != closer:
            raise self.error(f"expected ',' or '{closer}' in a flow collection")

    def scalar(self) -> object:
        start = self.index
        if self.peek() in "'\"":
            return self._quoted(start)
        while self.index < len(self.text) and self.text[self.index] not in _PLAIN_ENDS:
            if self.text[self.index] == ":" and self.text[self.index + 1:self.index + 2] in ("", " ", ",", "}", "]"):
                break
            self.index += 1
        plain = self.text[start:self.index].strip()
        if not plain:
            raise self.error("empty entry in a flow collection")
        if ":" in plain:
            raise self.error(f"plain value {plain!r} in a flow collection may not contain ':'; quote it")
        check_plain(plain, self.line)
        return resolve_plain(plain)

    def _quoted(self, start: int) -> str:
        quote = self.text[start]
        index = start + 1
        while index < len(self.text):
            char = self.text[index]
            if quote == '"' and char == "\\":
                index += 2
                continue
            if char == quote and quote == "'" and self.text.startswith("'", index + 1):
                index += 2
                continue
            if char == quote:
                self.index = index + 1
                raw = self.text[start:index + 1]
                return parse_double_quoted(raw, self.line) if quote == '"' else parse_single_quoted(raw, self.line)
            index += 1
        raise self.error("multi-line flow collections are not supported; close it on the same line")

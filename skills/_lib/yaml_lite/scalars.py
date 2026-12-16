"""Reading and writing single scalars under the YAML 1.2 core schema."""

from __future__ import annotations

import math
import re

from .nodes import YamlLiteError

_NULLS = ("null", "Null", "NULL", "~", "")
_TRUE = ("true", "True", "TRUE")
_FALSE = ("false", "False", "FALSE")
_INT = re.compile(r"[-+]?[0-9]+")
_OCT = re.compile(r"0o[0-7]+")
_HEX = re.compile(r"0x[0-9a-fA-F]+")
_FLOAT = re.compile(r"[-+]?(\.[0-9]+|[0-9]+(\.[0-9]*)?)([eE][-+]?[0-9]+)?")
_INF = re.compile(r"[-+]?\.(inf|Inf|INF)")
_NAN = re.compile(r"\.(nan|NaN|NAN)")

# Plain words that a YAML 1.1 reader takes as booleans, and dates and timestamps
# it takes as times; written quoted so every reader sees a string.
_YAML11_WORDS = ("y", "yes", "n", "no", "on", "off")
_DATE_LIKE = re.compile(r"[0-9]{4}-[0-9]{1,2}-[0-9]{1,2}([Tt ].*)?")
# Numbers only a YAML 1.1 reader sees: underscores, binary, and base-60 such as 1:30.
_YAML11_NUMBER = re.compile(
    r"[-+]?(0b[01_]+|0x[0-9a-fA-F_]+|[0-9][0-9_]*(:[0-5]?[0-9])+(\.[0-9_]*)?"
    r"|[0-9_]*_[0-9_]*(\.[0-9_]*)?([eE][-+]?[0-9]+)?|\.[0-9_]*_[0-9_]*([eE][-+]?[0-9]+)?)")

# Characters that may not start a plain scalar, and the rejected ones among them.
_INDICATORS = "-?:,[]{}#&*!|>'\"%@`"
_UNSUPPORTED_STARTS = {"&": "anchors", "*": "aliases", "!": "tags", "%": "directives",
                       "@": "reserved indicator '@'", "`": "reserved indicator '`'"}

_ESCAPES = {
    "0": "\x00", "a": "\x07", "b": "\x08", "t": "\t", "\t": "\t", "n": "\n", "v": "\v", "f": "\f",
    "r": "\r", "e": "\x1b", " ": " ", '"': '"', "/": "/", "\\": "\\",
    "N": "\x85", "_": "\xa0", "L": "\u2028", "P": "\u2029",
}
_HEX_ESCAPES = {"x": 2, "u": 4, "U": 8}


def resolve_plain(text: str) -> object:
    """Return the value of a plain scalar under the core schema."""
    if text in _NULLS:
        return None
    if text in _TRUE:
        return True
    if text in _FALSE:
        return False
    if _INT.fullmatch(text):
        return int(text)
    if _OCT.fullmatch(text):
        return int(text[2:], 8)
    if _HEX.fullmatch(text):
        return int(text[2:], 16)
    if _FLOAT.fullmatch(text):
        return float(text)
    if _INF.fullmatch(text):
        return -math.inf if text.startswith("-") else math.inf
    if _NAN.fullmatch(text):
        return math.nan
    return text


def parse_inline(text: str, line: int) -> object:
    """Parse the scalar text after `key: ` or `- ` (comment already removed)."""
    if text.startswith('"'):
        return parse_double_quoted(text, line)
    if text.startswith("'"):
        return parse_single_quoted(text, line)
    if text == "{}":
        return {}
    if text == "[]":
        return []
    check_plain(text, line)
    return resolve_plain(text)


def check_plain(text: str, line: int) -> None:
    """Raise YamlLiteError for plain text that is outside the subset."""
    first = text[:1]
    if first in _UNSUPPORTED_STARTS:
        raise YamlLiteError(f"{_UNSUPPORTED_STARTS[first]} are not supported", line)
    if first in "{[":
        raise YamlLiteError("a flow collection may only be a value after 'key: ' or '- '", line)
    if first in ",]}" or text.startswith(("? ", "- ")) or text in ("?", "-"):
        raise YamlLiteError(f"unsupported syntax {text[:12]!r}", line)
    if ": " in text or text.endswith(":"):
        raise YamlLiteError("a plain value may not contain ': '; quote it", line)


BLOCK_SCALAR_HINT = "for multi-line text use a block scalar (`key: |` or `key: >-`)"


def parse_single_quoted(text: str, line: int) -> str:
    """Parse a whole single-quoted scalar, where '' stands for one quote."""
    body = text[1:].replace("''", "")
    if "'" not in body:
        raise YamlLiteError(f"single-quoted string must close at the end of its line; {BLOCK_SCALAR_HINT}", line)
    inner = text[1:-1]
    if not text.endswith("'") or "'" in inner.replace("''", ""):
        raise YamlLiteError(
            "stray quote in a single-quoted string; write '' for a quote or drop text after the closing quote", line)
    return inner.replace("''", "'")


def parse_double_quoted(text: str, line: int) -> str:
    """Parse a whole double-quoted scalar with YAML escapes."""
    out = []
    index = 1
    while index < len(text):
        char = text[index]
        if char == '"':
            if index != len(text) - 1:
                raise YamlLiteError("unexpected text after closing quote", line)
            return "".join(out)
        if char == "\\":
            decoded, index = _escape(text, index + 1, line)
            out.append(decoded)
            continue
        out.append(char)
        index += 1
    raise YamlLiteError(f"double-quoted string must close at the end of its line; {BLOCK_SCALAR_HINT}", line)


def _escape(text: str, index: int, line: int) -> tuple[str, int]:
    """Decode the escape whose code starts at index; return it and the index after it."""
    code = text[index:index + 1]
    if code in _ESCAPES:
        return _ESCAPES[code], index + 1
    width = _HEX_ESCAPES.get(code)
    digits = text[index + 1:index + 1 + width] if width else ""
    if width and len(digits) == width and all(c in "0123456789abcdefABCDEF" for c in digits):
        return chr(int(digits, 16)), index + 1 + width
    raise YamlLiteError(f"invalid escape '\\{code}' in double-quoted string", line)


def parse_key(text: str, line: int) -> tuple[str, str, str] | None:
    """Split `key: rest` into (key, key source text, rest), or return None if text is not a key line."""
    if text.startswith(("'", '"')):
        close = closing_quote(text)
        if close < 0 or not text[close + 1:].startswith(":"):
            return None
        key_text, after = text[:close + 1], text[close + 2:]
        key = parse_inline(key_text, line)
    else:
        position = text.find(": ")
        if position < 0 and not text.endswith(":"):
            return None
        position = position if position >= 0 else len(text) - 1
        key_text, after = text[:position], text[position + 1:]
        # `key : value` spaces the colon off; the key is the text before the spaces.
        check_plain(key_text.rstrip(), line)
        key = resolve_plain(key_text.rstrip())
        if not isinstance(key, str) or not key_text.strip():
            raise YamlLiteError(f"key {key_text!r} is not a string; quote it", line)
    if after and not after.startswith(" "):
        return None
    return key, key_text, after.strip()  # type: ignore[return-value]


def closing_quote(text: str, start: int = 0) -> int:
    """Return the index of the quote that closes the quoted scalar opened at start, or -1 when it does not close.

    A backslash escapes the next character inside double quotes, and '' is one quote inside single quotes.
    """
    quote = text[start]
    index = start + 1
    while index < len(text):
        char = text[index]
        if quote == '"' and char == "\\":
            index += 2
            continue
        if char == quote:
            if quote == "'" and text[index + 1:index + 2] == "'":
                index += 2
                continue
            return index
        index += 1
    return -1


def format_scalar(value: object) -> str:
    """Return single-line text for a non-string scalar, or for a string that fits on one line."""
    if value is None:
        return "null"
    if value is True:
        return "true"
    if value is False:
        return "false"
    if isinstance(value, int):
        return str(value)
    if isinstance(value, float):
        return _format_float(value)
    if isinstance(value, str):
        return format_string(value)
    raise YamlLiteError(f"cannot write a value of type {type(value).__name__}")


def _format_float(value: float) -> str:
    if math.isnan(value):
        return ".nan"
    if math.isinf(value):
        return ".inf" if value > 0 else "-.inf"
    text = repr(value)
    return text if _FLOAT.fullmatch(text) else f"{value:.1f}"


def format_string(value: str) -> str:
    """Return a one-line plain, single-quoted, or double-quoted form of value."""
    if is_plain_safe(value):
        return value
    if all(char.isprintable() for char in value):
        return "'" + value.replace("'", "''") + "'"
    return format_double_quoted(value)


def format_double_quoted(value: str) -> str:
    """Return value as a double-quoted scalar, escaping what is not printable."""
    reverse = {"\\": "\\\\", '"': '\\"', "\n": "\\n", "\t": "\\t", "\r": "\\r", "\0": "\\0"}
    out = []
    for char in value:
        if char in reverse:
            out.append(reverse[char])
        elif char.isprintable():
            out.append(char)
        elif ord(char) <= 0xFF:
            out.append(f"\\x{ord(char):02x}")
        elif ord(char) <= 0xFFFF:
            out.append(f"\\u{ord(char):04x}")
        else:
            out.append(f"\\U{ord(char):08x}")
    return '"' + "".join(out) + '"'


def is_plain_safe(value: str) -> bool:
    """Return whether value can be written plain and read back as the same string by any YAML reader."""
    if not value or value != value.strip() or not value.isprintable():
        return False
    if value[0] in _INDICATORS or ": " in value or " #" in value or value.endswith(":"):
        return False
    if resolve_plain(value) != value or value.lower() in _YAML11_WORDS:
        return False
    return not _DATE_LIKE.fullmatch(value) and not _YAML11_NUMBER.fullmatch(value)

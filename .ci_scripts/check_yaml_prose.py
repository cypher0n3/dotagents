#!/usr/bin/env python3
"""Check YAML prose layout: one sentence per line, no long or multiline quoted strings.

Long prose goes in a folded block scalar (>-) with one sentence per line,
so a reader never scrolls sideways and a diff shows the sentence that changed.
"""
import re
import subprocess
import sys

MAX_QUOTED = 120
SENTENCE_BREAK = re.compile(r"[a-z0-9)\]'\"`][.?!]['\")]?\s+[A-Z(]")
# A line's sequence dashes, then an optional plain key (a colon inside it is allowed when no space follows), then
# the value. Quotes inside flow collections ([...] or {...}) are not checked.
LINE = re.compile(r"""^(\s*(?:-\s+)*)((?:[^\s"'#:]|:(?!\s))(?:[^:#]|:(?!\s))*:(?:\s+|$))?(.*)$""")
BLOCK_HEADER = re.compile(r"^[|>][-+0-9]*\s*(?:#.*)?$")
MULTILINE_QUOTED = "quoted string runs onto the next line; use a >- block, one sentence per line"
QUOTED = re.compile(r"""(?:^|:\s|-\s)("(?:[^"\\]|\\.)*"|'(?:[^']|'')*')\s*$""")


def tracked_yaml(paths):
    if paths:
        return paths
    out = subprocess.run(
        ["git", "ls-files", "*.yml", "*.yaml"],
        check=True, capture_output=True, text=True,
    ).stdout
    return out.split()


def check_line(line):
    problems = []
    text = line.strip()
    if SENTENCE_BREAK.search(text):
        problems.append("more than one sentence on a line; put each on its own line")
    match = QUOTED.search(text)
    # A string with escapes is captured data, such as a tool's output, not prose.
    if match and len(match.group(1)) > MAX_QUOTED and "\\" not in match.group(1):
        problems.append(
            f"quoted string over {MAX_QUOTED} characters; use a >- block, one sentence per line"
        )
    return problems


def _closes(quote, rest):
    """Return the text after the closing quote in rest, or None when the quote stays open."""
    i = 0
    while i < len(rest):
        char = rest[i]
        if quote == '"' and char == "\\":
            i += 2
            continue
        if char == quote:
            if quote == "'" and rest[i + 1:i + 2] == "'":
                i += 2
                continue
            return rest[i + 1:]
        i += 1
    return None


def open_quote(value):
    """Return the quote left open at the end of value, which starts at a key's or item's value, or None."""
    while value[:1] in ("'", '"'):
        after = _closes(value[0], value[1:])
        if after is None:
            return value[0]
        # A quoted key may be followed by its own quoted value.
        match = re.match(r"\s*:\s+(?:-\s+)*(.*)$", after)
        if not match:
            return None
        value = match.group(1)
    return None


def check_file(lines):
    """Yield (line number, problem) for every problem in a file's lines.

    Lines deeper than the content column of a block scalar header or a plain value are that value's body or
    continuation, where a quote is ordinary text.
    """
    body_column = None
    quote = None
    for number, raw in enumerate(lines, 1):
        line = raw.rstrip("\n")
        for problem in check_line(line):
            yield number, problem
        if quote:
            # The open quoted string was already reported on the line that opened it.
            if _closes(quote, line.lstrip()) is not None:
                quote = None
            continue
        indent = len(line) - len(line.lstrip(" "))
        if body_column is not None and (not line.strip() or indent > body_column):
            continue
        body_column = None
        if not line.strip() or line.lstrip().startswith("#"):
            continue
        dashes, key, value = LINE.match(line).groups()
        column = len(dashes) if key or not dashes else dashes.rindex("-")
        value = re.sub(r"^(?:[&!]\S*\s+)+", "", value)
        quote = open_quote(value)
        if quote:
            yield number, MULTILINE_QUOTED
        elif BLOCK_HEADER.match(value) or (value and value[0] not in "'\"[{#&*!"):
            body_column = column


def main(argv):
    failures = 0
    for path in tracked_yaml(argv[1:]):
        with open(path, encoding="utf-8") as handle:
            for number, problem in check_file(handle):
                print(f"{path}:{number}: {problem}")
                failures += 1
    if failures:
        print(f"Error: {failures} YAML prose problem(s).", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))

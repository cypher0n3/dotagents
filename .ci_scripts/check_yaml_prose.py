#!/usr/bin/env python3
"""Check YAML prose layout: one sentence per line, no long quoted strings.

Long prose goes in a folded block scalar (>-) with one sentence per line,
so a reader never scrolls sideways and a diff shows the sentence that changed.
"""
import re
import subprocess
import sys

MAX_QUOTED = 120
SENTENCE_BREAK = re.compile(r"[a-z0-9)\]'\"`][.?!]['\")]?\s+[A-Z(]")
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


def main(argv):
    failures = 0
    for path in tracked_yaml(argv[1:]):
        with open(path, encoding="utf-8") as handle:
            for number, line in enumerate(handle, 1):
                for problem in check_line(line):
                    print(f"{path}:{number}: {problem}")
                    failures += 1
    if failures:
        print(f"Error: {failures} YAML prose problem(s).", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))

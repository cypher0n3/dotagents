"""Agent-friendly output: short lists, problems first, a summary line last (spec: Agent-Friendly Output)."""

from __future__ import annotations

import argparse
import importlib
import tempfile
from collections.abc import Callable, Mapping
from pathlib import Path
from typing import Any, TextIO

from .values import note_fix

# A sibling top-level package in skills/_lib, which every caller puts on sys.path.
config_paths = importlib.import_module("config_paths")

MAX_ITEMS = 20
MAX_LINES = 200
OUTPUT_DIR = "agent-tool-output"
RERUN = "rerun with --all"


def add_output_switches(parser: argparse.ArgumentParser) -> None:
    """Add --all, with --full as an alias, stored as `all`."""
    parser.add_argument("--all", "--full", dest="all", action="store_true",
                        help="Show every item instead of a short list")


def cap(items: list, show_all: bool, pointer: str = "") -> list:
    """Return at most MAX_ITEMS items and one line counting the rest, unless show_all is set."""
    if show_all or len(items) <= MAX_ITEMS:
        return items
    more = f"... {len(items) - MAX_ITEMS} more; {RERUN}"
    return [*items[:MAX_ITEMS], f"{more} or read {pointer}" if pointer else more]


def triage(items: list, is_problem: Callable[[Any], bool], status: Callable[[Any], str],
           show_all: bool) -> tuple[list, dict[str, int]]:
    """Return the problems, then the fine items only when show_all is set, and a count per status of the fine items."""
    problems = [item for item in items if is_problem(item)]
    fine = [item for item in items if not is_problem(item)]
    counts: dict[str, int] = {}
    for item in fine:
        counts[status(item)] = counts.get(status(item), 0) + 1
    return (problems + fine if show_all else problems), counts


def summary(text: str, hidden: int = 0) -> str:
    """Return the summary line, saying how many fine items were not listed."""
    line = f"Summary: {text}"
    return f"{line}; {hidden} fine items not listed; {RERUN}" if hidden > 0 else line


def emit(text: str, out: TextIO, err: TextIO, tool: str, env: Mapping[str, str]) -> None:
    """Write text, whose last line is the summary; past MAX_LINES lines, save it to a file and print the path."""
    lines = text.splitlines()
    if len(lines) <= MAX_LINES:
        out.write(text)
        return
    try:
        path = _save(text, tool, env)
    except OSError as error:
        note_fix(err, f"cannot save the {len(lines)}-line output to a file ({error}); printing it all")
        out.write(text)
        return
    out.write(f"Output: {len(lines)} lines saved to {path}\n{lines[-1]}\n")


def _save(text: str, tool: str, env: Mapping[str, str]) -> Path:
    """Save text to a new file under $XDG_STATE_HOME/agent-tool-output/ and return its path."""
    folder = config_paths.xdg_home(env, "STATE") / OUTPUT_DIR
    folder.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile("w", encoding="utf-8", dir=folder, prefix=f"{tool}-", suffix=".txt",
                                     delete=False) as handle:
        handle.write(text)
    return Path(handle.name)


def on_terminal(stream: TextIO) -> bool:
    """Return whether stream is a terminal, the only place a banner, colour, or progress output may go."""
    isatty = getattr(stream, "isatty", None)
    return bool(isatty and isatty())

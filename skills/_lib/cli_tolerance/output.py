"""Agent-friendly output: short lists, problems first, a summary line last (spec: Agent-Friendly Output)."""

from __future__ import annotations

import argparse
import os
import re
import stat
import tempfile
import time
from collections.abc import Callable, Mapping
from pathlib import Path
from typing import Any, TextIO

from .values import note_fix

MAX_ITEMS = 20
MAX_LINES = 200
OUTPUT_DIR = "agent-tool-output"
KEEP_DAYS = 30
KEEP_DAYS_VARIABLE = "AGENT_TOOL_OUTPUT_DAYS"
_SAVED_NAME = re.compile(r".+-[a-z0-9_]{8}\.txt")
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
    _prune(path.parent, env, err)


def _user() -> int | str:
    """Return the id that names the current user's folder."""
    return os.getuid() if hasattr(os, "getuid") else os.environ.get("USERNAME", "user")


def _folder(env: Mapping[str, str]) -> Path:
    """Return the current user's private folder under the system temp dir, creating it with mode 0700.

    Raise OSError when the path is a symlink or not a folder, or another user owns it, and never follow it.
    """
    user = _user()
    folder = Path(env.get("TMPDIR") or tempfile.gettempdir()) / f"{OUTPUT_DIR}-{user}"
    try:
        folder.mkdir(mode=0o700)
    except FileExistsError:
        pass
    info = folder.lstat()
    if not stat.S_ISDIR(info.st_mode):
        raise OSError(f"{folder} is a symlink or not a folder, so it is not used")
    if isinstance(user, int) and info.st_uid != user:
        raise OSError(f"{folder} is owned by another user, so it is not used")
    if stat.S_IMODE(info.st_mode) & 0o077:
        folder.chmod(0o700)
    return folder


def _save(text: str, tool: str, env: Mapping[str, str]) -> Path:
    """Save text to a new file in the current user's private folder under the system temp dir; return its path."""
    folder = _folder(env)
    with tempfile.NamedTemporaryFile("w", encoding="utf-8", dir=folder, prefix=f"{tool}-", suffix=".txt",
                                     delete=False) as handle:
        handle.write(text)
    return Path(handle.name)


def _keep_days(env: Mapping[str, str], err: TextIO) -> int:
    """Return the days to keep saved files, from AGENT_TOOL_OUTPUT_DAYS; an invalid value warns and gives KEEP_DAYS."""
    value = env.get(KEEP_DAYS_VARIABLE)
    if value is None:
        return KEEP_DAYS
    try:
        days = int(value)
    except ValueError:
        days = 0
    if days < 1:
        note_fix(err, f"{KEEP_DAYS_VARIABLE}={value!r} is not a whole number of days of at least 1; using {KEEP_DAYS}")
        return KEEP_DAYS
    return days


def _prune(folder: Path, env: Mapping[str, str], err: TextIO) -> None:
    """Delete the regular files this helper named in folder that are older than the keep time, by mtime.

    A failure is a warning on err; it never fails the command.
    """
    oldest = time.time() - _keep_days(env, err) * 86400
    try:
        names = [entry for entry in folder.iterdir() if _SAVED_NAME.fullmatch(entry.name)]
    except OSError as error:
        note_fix(err, f"cannot prune old saved output in {folder} ({error})")
        return
    for entry in names:
        try:
            info = entry.lstat()
            if stat.S_ISREG(info.st_mode) and info.st_mtime < oldest:
                entry.unlink()
        except OSError as error:
            note_fix(err, f"cannot prune {entry} ({error})")


def on_terminal(stream: TextIO) -> bool:
    """Return whether stream is a terminal, the only place a banner, colour, or progress output may go."""
    isatty = getattr(stream, "isatty", None)
    return bool(isatty and isatty())

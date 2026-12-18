"""XDG base folders, fleet configuration paths, and the move from a live legacy fleet folder, standard library only.

docs/specs/config-paths.md is the contract.
"""

from __future__ import annotations

import errno
import importlib
import os
from collections.abc import Callable, Mapping
from pathlib import Path

# A sibling top-level package in skills/_lib, which every caller puts on sys.path.
locked_file = importlib.import_module("locked_file")

FOLDER = "agent-fleet"
# The suffix of the lock one move holds, beside the path it moves to, under the agent-fleet folder.
MOVE_LOCK = ".move"
Mover = Callable[[Path, Path], None]
# Writes one Note: line and returns False when it wrote nothing; callers pass cli_tolerance.note_fix bound to their
# error stream, which writes nothing in a batch's check pass.
Note = Callable[[str], "bool | None"]
# The (old, new) pairs whose "no longer read" note this process has written, so it is written once per process.
_REPORTED: set[tuple[Path, Path]] = set()


# Each XDG base directory kind and its default under the home directory.
_XDG_DEFAULTS = {"CONFIG": ".config", "STATE": ".local/state", "DATA": ".local/share"}


def xdg_home(env: Mapping[str, str], kind: str, home: Path | None = None) -> Path:
    """Return $XDG_<kind>_HOME, else its default under home, $HOME, or the user's home directory.

    kind is CONFIG, STATE, or DATA; a variable counts only when it is set and not blank.
    """
    base = env.get(f"XDG_{kind}_HOME", "").strip()
    if base:
        return Path(base)
    if home is None:
        given = env.get("HOME", "").strip()
        home = Path(given) if given else Path.home()
    return home / _XDG_DEFAULTS[kind]


def config_home(env: Mapping[str, str], home: Path | None = None) -> Path:
    """Return ${XDG_CONFIG_HOME:-~/.config}."""
    return xdg_home(env, "CONFIG", home)


def folder(env: Mapping[str, str], home: Path | None = None) -> Path:
    """Return the fleet configuration folder, ${XDG_CONFIG_HOME:-~/.config}/agent-fleet."""
    return config_home(env, home) / FOLDER


def adopt(old: Path, new: Path, note: Note, move: Mover | None = None) -> Path:
    """Return the path to read, moving old to new when only old exists.

    Both present: new is read and old is left. A failed move leaves old in place and old is read. Each case that
    finds old writes a note; a second run finds new and writes nothing. One process moves at a time: a process that
    finds the move lock held moves nothing and reads old until the move is done (docs/specs/config-paths.md).
    """
    if new.exists():
        if old.exists() and (old, new) not in _REPORTED:
            if note(f"{old} is no longer read; {new} is used") is not False:
                _REPORTED.add((old, new))
        return new
    if not old.exists():
        return new
    try:
        new.parent.mkdir(parents=True, exist_ok=True)
        with locked_file.locked(move_lock(new), timeout=0):
            if new.exists() or not old.exists():
                return new if new.exists() else old
            (move or relocate)(old, new)
    except locked_file.LockTimeout:
        return old
    except OSError as error:
        if new.exists() and _lost_race(error):
            return new
        path = new if new.exists() and not old.exists() else old
        note(f"could not move {old} to {new}: {error}; reading {path}")
        return path
    note(f"moved {old} to {new}")
    return new


def _lost_race(error: OSError) -> bool:
    """Return whether a move failed only because another process put the new path in place first."""
    return isinstance(error, FileExistsError) or error.errno in (errno.EEXIST, errno.ENOTEMPTY)


def move_lock(new: Path) -> Path:
    """Return the lock a move to new holds, one per moved path, so moving one fleet never waits for another."""
    return new.parent / f".{new.name}{MOVE_LOCK}"


def relocate(old: Path, new: Path) -> None:
    """Move old to new in one step; a symlink is made again at new, pointing at its absolute target, and old removed,
    since a relative link would point elsewhere from its new place."""
    if old.is_symlink():
        target = old.resolve()
        new.symlink_to(target, target_is_directory=target.is_dir())
        old.unlink()
        return
    os.rename(old, new)


def locate(old: Path, new: Path) -> Path:
    """Return the path to read without moving anything: new, unless only old exists."""
    return old if old.exists() and not new.exists() else new

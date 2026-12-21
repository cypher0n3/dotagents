"""Move a session filed by start folder to the agent's home (spec: docs/specs/fleet-config.md,
Relaunch Into the Configured Home)."""

from __future__ import annotations

import json
import os
import re
from dataclasses import dataclass
from pathlib import Path

from .errors import FleetError

START_FOLDER = "start_folder"
_UUID = re.compile(r"[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}")
_NOT_ALNUM = re.compile(r"[^A-Za-z0-9]")
# A running folder holds one small record per process; more than this is not a folder the kind wrote.
_MAX_RECORDS = 1000


@dataclass(frozen=True)
class Move:
    """A planned move of one agent's session from the folder it runs in to its home."""

    old: Path
    new: Path
    files: dict


def folder_slug(folder: Path) -> str:
    """Return the resolved folder with each character other than an ASCII letter or digit replaced by -."""
    return _NOT_ALNUM.sub("-", str(Path(folder).resolve()))


def planned(spec: dict, cwd: str, home: Path, *, name: str) -> Move | None:
    """Return the move a resume relaunch needs, or None. A kind the tool cannot move refuses before the exit."""
    if spec.get("session_scope") != START_FOLDER or not cwd:
        return None
    old, new = Path(cwd).resolve(), Path(home).resolve()
    if old == new:
        return None
    files = spec.get("session_files")
    if not files:
        raise FleetError(f"{name} runs in {old}, not its home {new}, and its kind files sessions by start folder "
                         f"in a place this tool cannot move; nothing was closed. "
                         f"Use agent relaunch {name} --fresh with a restart handoff")
    return Move(old, new, dict(files))


def transcripts_folder(files: dict, user_home: Path, folder: Path) -> Path:
    """Return where a kind with these session_files keeps the sessions it started in folder."""
    return _expand(files["transcripts"], user_home, folder)


def move(plan: Move, user_home: Path, session: str, *, name: str) -> tuple[Path, Path]:
    """Move <id>.jsonl and any <id>/ folder to the home's folder and return both folders. Never overwrite."""
    if not _UUID.fullmatch(session or ""):
        raise FleetError(f"session {session!r} is not a UUID; nothing was moved. "
                         f"Run agent relaunch {name} --session ID with the id of the session to resume")
    source = _expand(plan.files["transcripts"], user_home, plan.old)
    target = _expand(plan.files["transcripts"], user_home, plan.new)
    transcript, folder = source / f"{session}.jsonl", source / session
    if not transcript.is_file():
        raise FleetError(f"{transcript} does not exist; nothing was moved. "
                         f"Find {session}.jsonl, then run agent relaunch {name}")
    for path in (target / transcript.name, target / session):
        if path.exists() or path.is_symlink():
            raise FleetError(f"{path} already exists; nothing was moved or overwritten. "
                             f"Move it aside, then run agent relaunch {name}")
    _rename_both(transcript, folder, target)
    return source, target


def running_here(files: dict, user_home: Path, home: Path, session: str) -> bool:
    """Return whether a running-process record shows this session running from the home."""
    folder = _expand(files["running"], user_home, home)
    if not folder.is_dir():
        return False
    wanted = Path(home).resolve()
    records = sorted(folder.glob("*.json"))[:_MAX_RECORDS]
    return any(_runs(path, session, wanted) for path in records)


def _runs(path: Path, session: str, home: Path) -> bool:
    try:
        record = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, json.JSONDecodeError):
        return False
    if not isinstance(record, dict) or record.get("sessionId") != session or not record.get("cwd"):
        return False
    return Path(str(record["cwd"])).resolve() == home


def _rename_both(transcript: Path, folder: Path, target: Path) -> None:
    """Rename the file, then the folder; put the file back when the folder cannot follow."""
    try:
        target.mkdir(parents=True, exist_ok=True)
        os.rename(transcript, target / transcript.name)
    except OSError as error:
        raise FleetError(f"cannot move {transcript} to {target}: {error}; nothing was moved") from error
    if not folder.is_dir():
        return
    try:
        os.rename(folder, target / folder.name)
    except OSError as error:
        os.rename(target / transcript.name, transcript)
        raise FleetError(f"cannot move {folder} to {target}: {error}; nothing was moved") from error


def _expand(template: str, user_home: Path, folder: Path) -> Path:
    """Return the template with a leading ~ as the user's home and {folder} as the folder's slug."""
    text = template.replace("{folder}", folder_slug(folder))
    if text == "~" or text.startswith("~/"):
        return Path(user_home) / text[2:]
    return Path(text)

"""Kind trust records and quit-line sessions. Only trust_grant.py writes a trust record, and only under --trust.

Spec: docs/specs/fleet-config.md, Agent Tool.
"""

from __future__ import annotations

import difflib
import json
import re
import shlex
import tomllib
from collections.abc import Mapping
from pathlib import Path

from . import command_gen
from .agent_target import Target
from .errors import FleetError
from .herdr import Seat

_TILDE = re.compile(r"~/(\.[\w./-]+)")
_UUID = "([0-9a-fA-F-]{8,})"
_CAPTURE = r"(\S+)"
# Text before a command that is not a shell prompt: only words and sentence marks, or a command after a `$` prompt.
_WORDS = re.compile(r"[A-Za-z0-9_\s,.:;!?'•*-]*")
_OTHER_COMMAND = re.compile(r"\$\s+\S")


def refuse_unlisted(io, target: Target) -> None:
    """Refuse a trusted_workspaces start when the home is not already listed."""
    trust = _trust(target)
    if trust.get("step") != "trusted_workspaces":
        return
    record = _tilde(io, str(trust.get("record") or ""))
    if record is not None and _workspace_listed(record, Path(target.home)):
        return
    where = record if record is not None else str(trust.get("record") or "the kind record")
    step = trust.get("step")
    detail = trust.get("detail") or ""
    raise FleetError(f"agent home {target.home} is not listed in {where} (trust step {step}): {detail}")


def record_file(io, target: Target) -> Path | None:
    """Return the kind's trust record file when its record text names one under the user's home."""
    return _tilde(io, str(_trust(target).get("record") or ""))


def home_trusted(io, target: Target) -> bool:
    """Return whether the kind's record already trusts the home, by the rules a start uses."""
    trust = _trust(target)
    if trust.get("step") == "trusted_workspaces":
        record = _tilde(io, str(trust.get("record") or ""))
        return record is not None and _workspace_listed(record, Path(target.home))
    return not awaits_dialog(io, target)


def awaits_dialog(io, target: Target) -> bool:
    """Return whether this start must stop at the trust dialog instead of waiting it out."""
    trust = _trust(target)
    if trust.get("step") != "prompt_per_folder":
        return False
    return not _folder_trusted(io, target, str(trust.get("record") or ""))


def before_exit(io, target: Target, live: Seat) -> str | None:
    """Return the trust result for the home, or refuse while the running agent can still be left up.

    None means the kind shows no dialog per folder. An agent of the same kind already running in the home has
    passed the dialog, whatever the record says.
    """
    trust = _trust(target)
    if trust.get("step") != "prompt_per_folder":
        return None
    if not awaits_dialog(io, target):
        return "trusted"
    kind, home = str(target.entry.get("kind") or ""), Path(target.home).resolve()
    if live.kind.casefold() == kind.casefold() and live.cwd and Path(live.cwd).resolve() == home:
        return "running in the home"
    record = str(trust.get("record") or "")
    if not _readable(io, record):
        return "not checked"
    folder = shlex.quote(str(home))
    raise FleetError(
        f"{target.name}'s home {home} is not trusted by {kind}, and nothing was closed (trust record: {record}). "
        f"The operator must accept its trust dialog first: in another pane run "
        f"mkdir -p {folder} && cd {folder} && {command_gen.executable(kind)}, accept the dialog, exit it, "
        f"then run agent relaunch {target.name} again. If it shows no dialog, run agent stop {target.name}, "
        f"then agent relaunch {target.name}")


def step_text(target: Target) -> str:
    """Return the kind's trust step text."""
    return str(_trust(target).get("detail") or "")


def names_quit_line(spec: dict) -> bool:
    """Return whether this kind's session is read from its quit_line pattern."""
    return bool(_quit_sample(spec))


def trusts_herdr_session(spec: dict) -> bool:
    """Return whether herdr's agent_session may be resumed. A quit line can refuse it."""
    raw = spec.get("quit_line")
    return not (isinstance(raw, dict) and raw.get("herdr") is False)


def lines_after(before: list[str], after: list[str]) -> list[str]:
    """Return lines printed in after that were not already on the pane."""
    matcher = difflib.SequenceMatcher(a=before, b=after, autojunk=False)
    added: list[str] = []
    for tag, _start, _end, new_start, new_end in matcher.get_opcodes():
        if tag in {"insert", "replace"}:
            added.extend(after[new_start:new_end])
    return added


def session_after_exit(spec: dict, entry: Mapping, lines: list[str], before: list[str] | None, *,
                       started: str | None) -> str:
    """Return the session this exit left.

    A missing start uses the text-only anchor. A fresh start needs a quit line after the fresh
    echo. A resume of an id keeps that id unless a quit line after its echo names another.
    """
    if started is None:
        return resume_after_start(spec, entry, lines, before)
    if not started:
        return _fresh_quit(spec, entry, lines, before)
    return _kept_resume(spec, entry, lines, before, started)


def resume_after_start(spec: dict, entry: Mapping, lines: list[str], before: list[str] | None = None) -> str:
    """Return the resume id printed after the last echo of this tool's start command.

    The last line that is the fresh or resume echo is the anchor, even when that text is also
    a quit line. A quit id is a later line. An echo already on the pane stays the anchor when
    the exit adds another copy of it. No echo means this exit printed no resume line.
    """
    kind = str(entry.get("kind") or "")
    fresh, resume = command_gen.start_echoes(kind, spec, entry)
    echoes = [index for index, line in enumerate(lines) if _echo_line(line, fresh, resume)]
    if not echoes:
        return ""
    added = None if before is None else _added_indexes(before, lines)
    last = echoes[-1] if added is None else _anchor(echoes, added)
    return _quit_after(spec, lines, last, added)


def _fresh_quit(spec: dict, entry: Mapping, lines: list[str], before: list[str] | None) -> str:
    """Return the quit id after the last fresh echo, or empty when that line was not printed."""
    fresh, _resume = command_gen.start_echoes(str(entry.get("kind") or ""), spec, entry)
    echoes = [index for index, line in enumerate(lines) if _echo_line(line, fresh, None)]
    if not echoes:
        return ""
    added = None if before is None else _added_indexes(before, lines)
    return _quit_after(spec, lines, echoes[-1], added)


def _kept_resume(spec: dict, entry: Mapping, lines: list[str], before: list[str] | None, session: str) -> str:
    """Keep the resumed id unless a quit line after that echo names a different one."""
    _fresh, resume = command_gen.start_echoes(str(entry.get("kind") or ""), spec, entry)
    echoes = [index for index, line in enumerate(lines) if _names_resume(line, resume, session)]
    if not echoes:
        return session
    added = None if before is None else _added_indexes(before, lines)
    found = _quit_after(spec, lines, echoes[-1], added)
    if found and found != session:
        return found
    return session


def _names_resume(line: str, resume: re.Pattern[str] | None, session: str) -> bool:
    """Return whether this line is the resume echo of session."""
    if resume is None:
        return False
    command = _command_after_prompt(line, resume.pattern)
    return session in command.split()


def _echo_line(line: str, fresh: str, resume: re.Pattern[str] | None) -> bool:
    """Return whether this line is the start command, alone or after a shell prompt."""
    patterns = [re.escape(fresh)] + ([] if resume is None else [resume.pattern])
    return any(_command_after_prompt(line, pattern) for pattern in patterns)


def _command_after_prompt(line: str, pattern: str) -> str:
    """Return the command that ends this line, or empty when it is absent or the text before it is no prompt."""
    match = re.fullmatch(rf"(|.*\s)({pattern})", line.strip())
    if match is None:
        return ""
    prompt = match.group(1).strip()
    if prompt and (_WORDS.fullmatch(prompt) or _OTHER_COMMAND.search(prompt)):
        return ""
    return match.group(2)


def _anchor(echoes: list[int], added: set[int]) -> int:
    """Return the last echo that was already on the pane, or the last revealed echo."""
    prior = [index for index in echoes if index not in added]
    return prior[-1] if prior else echoes[-1]


def _added_indexes(before: list[str], after: list[str]) -> set[int]:
    """Return indexes in after that were not already on the pane."""
    matcher = difflib.SequenceMatcher(a=before, b=after, autojunk=False)
    indexes: set[int] = set()
    for tag, _start, _end, new_start, new_end in matcher.get_opcodes():
        if tag in {"insert", "replace"}:
            indexes.update(range(new_start, new_end))
    return indexes


def _quit_after(spec: dict, lines: list[str], last: int, added: set[int] | None) -> str:
    pattern = _quit_pattern(spec)
    if pattern is None:
        return ""
    found = ""
    for index, line in enumerate(lines):
        if index <= last or (added is not None and index not in added):
            continue
        match = pattern.search(line)
        if match:
            found = match.group(1)
    return found


def _trust(target: Target) -> dict:
    trust = target.spec.get("trust") or {}
    return trust if isinstance(trust, dict) else {}


def _quit_sample(spec: dict) -> str:
    raw = spec.get("quit_line")
    if isinstance(raw, dict):
        return str(raw.get("pattern") or "")
    return str(raw or "")


def _quit_pattern(spec: dict) -> re.Pattern[str] | None:
    sample = _quit_sample(spec)
    if not sample:
        return None
    body = re.escape(sample).replace(re.escape("..."), ".*?")
    body = body.replace("<uuid>", _UUID).replace("<id>", _CAPTURE)
    return re.compile(body)


def _tilde(io, record: str) -> Path | None:
    match = _TILDE.search(record)
    if not match:
        return None
    return Path(io.home) / match.group(1)


def _workspace_listed(path: Path, home: Path) -> bool:
    if not path.is_file():
        return False
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return False
    rows = data.get("trustedWorkspaces") if isinstance(data, dict) else None
    if not isinstance(rows, list):
        return False
    wanted = home.resolve()
    return any(isinstance(item, str) and _same(item, wanted) for item in rows)


def _readable(io, record: str) -> bool:
    """Return whether _folder_trusted knows how to read this kind's record."""
    path = _tilde(io, record)
    known = path is not None and (path.suffix == ".toml" or path.name == ".claude.json")
    return known or ".workspace-trusted" in record


def _folder_trusted(io, target: Target, record: str) -> bool:
    if ".workspace-trusted" in record:
        return _cursor_mark(io, Path(target.home)).is_file()
    path = _tilde(io, record)
    if path is None or not path.is_file():
        return False
    if path.suffix == ".toml":
        return _toml_trusted(path, Path(target.home))
    if path.name == ".claude.json":
        return _json_trusted(path, Path(target.home))
    return False


def cursor_slug(home: Path) -> str:
    """Return the Cursor project slug: non-letters become one hyphen, and end hyphens drop."""
    return re.sub(r"[^A-Za-z0-9]+", "-", home.resolve().as_posix()).strip("-")


def _cursor_mark(io, home: Path) -> Path:
    return Path(io.home) / ".cursor" / "projects" / cursor_slug(home) / ".workspace-trusted"


def _record_paths(home: Path) -> list[Path]:
    """The home through the ancestor that holds .git, or only the home when there is none."""
    current = home.resolve()
    chain = [current]
    while not (current / ".git").exists():
        parent = current.parent
        if parent == current:
            return [home.resolve()]
        current = parent
        chain.append(current)
    return chain


def _json_trusted(path: Path, home: Path) -> bool:
    """True when a projects key on the home or its git-root walk has accepted the trust dialog."""
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return False
    projects = data.get("projects") if isinstance(data, dict) else None
    if not isinstance(projects, dict):
        return False
    wanted = _record_paths(home)
    for key, value in projects.items():
        accepted = isinstance(value, dict) and value.get("hasTrustDialogAccepted") is True
        if isinstance(key, str) and accepted and any(_same(key, folder) for folder in wanted):
            return True
    return False


def _toml_trusted(path: Path, home: Path) -> bool:
    try:
        data = tomllib.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return False
    projects = data.get("projects") if isinstance(data, dict) else None
    if not isinstance(projects, dict):
        return False
    wanted = _record_paths(home)
    for key, value in projects.items():
        trusted = isinstance(value, dict) and value.get("trust_level") == "trusted"
        if isinstance(key, str) and trusted and any(_same(key, folder) for folder in wanted):
            return True
    return False


def _same(text: str, home: Path) -> bool:
    try:
        return Path(text).resolve() == home
    except OSError:
        return False

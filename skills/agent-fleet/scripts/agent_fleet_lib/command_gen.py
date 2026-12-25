"""Generated launch and relaunch lines (spec: docs/specs/fleet-config.md, Generated Commands).

The lines are shell commands. Nothing here runs them.
"""

from __future__ import annotations

import os
import re
import shlex
from collections.abc import Mapping
from dataclasses import dataclass

from . import herdr, sender
from .errors import FleetError

# The daemon's pending sweep drops messages saved as fleet-monitor. This tool uses its own role outside a pane.
_OUTSIDE_ROLE = "fleet-agents"

PLACEHOLDERS = frozenset({"session_uuid", "model", "effort", "backend", "seat_dir", "home"})
NAMING_TOKENS = PLACEHOLDERS | {"name"}
SETTINGS = ("model", "effort", "backend")
_TOKEN = re.compile(r"\{([^{}]+)\}")


@dataclass(frozen=True)
class Gen:
    """What one start command is filled from."""

    name: str
    herdr_name: str
    kind: str
    pane: str
    home: str
    entry: Mapping
    spec: Mapping
    session: str
    fresh: bool
    backend_is_local: bool = True


def line(argv: list[str]) -> str:
    """Return argv as one shell command, each argument quoted."""
    return " ".join(shlex.quote(part) for part in argv)


def fill(template: str, text: str, values: Mapping[str, str], *, allowed: frozenset[str] = PLACEHOLDERS) -> str:
    """Substitute placeholders. An unknown token, or a missing seat_dir, is a configuration error."""

    def replace(match: re.Match[str]) -> str:
        token = match.group(1)
        if token not in allowed:
            raise FleetError(f"template {template} has unknown placeholder {{{token}}}")
        if not values.get(token):
            raise FleetError(f"template {template} uses {{{token}}} and the entry has no {token}")
        return values[token]

    return _TOKEN.sub(replace, text)


def start_lines(gen: Gen) -> tuple[str, ...]:
    """Return the herdr start lines for gen, session arguments omitted when fresh."""
    values = _values(gen)
    tail = [*_start(gen.spec, values), *_session(gen, values), *_settings(gen, values), *_extra(gen.entry)]
    launch = gen.spec.get("launch")
    if launch:
        return _launch_lines(gen, values, tail, launch)
    argv = ["herdr", "agent", "start", gen.herdr_name, "--pane", gen.pane, "--kind", gen.kind]
    if tail:
        argv.extend(["--", *tail])
    return (line(argv),)


def naming_line(python: str, send: str, gen: Gen) -> str:
    """Return the session-naming send, or empty when the kind defines none."""
    command = gen.spec.get("session_naming")
    if not command:
        return ""
    text = fill("session_naming", str(command), {**_values(gen), "name": gen.name}, allowed=NAMING_TOKENS)
    return _send(python, send, gen.herdr_name, text, gen.spec, closing=False, again=True)


def exit_line(python: str, send: str, gen: Gen) -> str:
    """Return the exit send. A kind with no exit command cannot be closed by this tool."""
    command = gen.spec.get("exit_command")
    if not command:
        raise FleetError(f"kind {gen.kind} has no exit_command")
    text = fill("exit_command", str(command), {**_values(gen), "name": gen.name}, allowed=NAMING_TOKENS)
    return _send(python, send, gen.herdr_name, text, gen.spec, closing=True)


def cd_line(pane: str, home: str) -> str:
    """Return the shell command that puts an existing pane in the agent's home."""
    return line(["herdr", "pane", "run", pane, f"cd {shlex.quote(home)}"])


def tab_line(workspace: str, home: str, label: str) -> str:
    """Return the command that opens a tab named after the agent, in its home."""
    return line(["herdr", "tab", "create", "--workspace", workspace, "--cwd", home, "--label", label, "--no-focus"])


def _send(python: str, send: str, herdr_name: str, text: str, spec: Mapping, *, closing: bool,
          again: bool = False) -> str:
    """Return one herdr_send prompt. Every send passes --no-handoff; only the exit passes --disable-working."""
    argv = [python, send, "prompt", herdr_name, "--no-header", "--no-handoff"]
    if not herdr.inside(os.environ):
        argv.extend(["--external-caller", "--from", _OUTSIDE_ROLE])
    if again:
        argv.append("--again")
    if closing:
        argv.extend(["--wait", "0", "--disable-working"])
    argv.extend(["--text", text, *sender.delivery_flags(dict(spec))])
    return line(argv)


# A session id that cannot appear in a real argument. The resume echo is joined with this
# stand-in, then the stand-in becomes the uuid pattern, so the quoting matches shlex.join.
_ECHO_UUID = "00000000-0000-4000-8000-000000000000"


def executable(kind: str) -> str:
    """Return the program a kind runs as."""
    return "agent" if kind.casefold() == "cursor" else kind


def start_echoes(kind: str, spec: Mapping, entry: Mapping) -> tuple[str, re.Pattern[str] | None]:
    """Return the fresh shell echo, and a pattern for a resume echo with the same quoting.

    Both are `shlex.join` of the executable and the arguments this tool passes after `--`.
    Cursor's process is `agent`. A line that only begins with the command does not match.
    """
    values = {key: str(entry[key]) for key in SETTINGS if entry.get(key)}
    # A local backend with no template never starts, so skipping it here cannot match a wrong echo.
    tail = [*_setting_parts(kind, spec, values, backend_is_local=False), *_extra(entry)]
    start = _start(spec, values)
    fresh = shlex.join([executable(kind), *start, *tail])
    session = spec.get("session_args") or []
    if not session:
        return fresh, None
    filled = [_ECHO_UUID if str(item) == "{session_uuid}" else str(item) for item in session]
    joined = shlex.join([executable(kind), *start, *filled, *tail])
    body = re.escape(joined).replace(re.escape(_ECHO_UUID), r"[0-9a-fA-F-]{8,}")
    return fresh, re.compile(body)


def send_text(command: str) -> str:
    """Return the `--text` value of a herdr_send command."""
    argv = shlex.split(command)
    return argv[argv.index("--text") + 1]


def with_again(command: str) -> str:
    """Return the same send with `--again`, so a resend is not collapsed."""
    argv = shlex.split(command)
    if "--again" not in argv:
        pivot = argv.index("--wait") if "--wait" in argv else argv.index("--text")
        argv.insert(pivot, "--again")
    return shlex.join(argv)


def _values(gen: Gen) -> dict[str, str]:
    values = {"home": gen.home}
    if gen.session and not gen.fresh:
        values["session_uuid"] = gen.session
    for key in (*SETTINGS, "seat_dir"):
        if gen.entry.get(key):
            values[key] = str(gen.entry[key])
    return values


def _start(spec: Mapping, values: Mapping[str, str]) -> list[str]:
    """Return the kind's fixed arguments, passed first on every start."""
    return [fill("start_args", str(item), values) for item in spec.get("start_args") or []]


def _session(gen: Gen, values: Mapping[str, str]) -> list[str]:
    """Return the resume arguments. A resume the kind cannot express fails before anything is sent."""
    if gen.fresh or not gen.session:
        return []
    template = gen.spec.get("session_args") or []
    if not template:
        raise FleetError(f"kind {gen.kind} has no session_args; use --fresh or add session_args")
    return [fill("session_args", item, values) for item in template]


def _settings(gen: Gen, values: Mapping[str, str]) -> list[str]:
    return _setting_parts(gen.kind, gen.spec, values, backend_is_local=gen.backend_is_local)


def _setting_parts(kind: str, spec: Mapping, values: Mapping[str, str], *, backend_is_local: bool = True) -> list[str]:
    """Return the setting arguments. A cloud backend the kind has no template for is not passed."""
    templates = spec.get("setting_args") or {}
    parts: list[str] = []
    for setting in SETTINGS:
        if not values.get(setting):
            continue
        template = templates.get(setting)
        if not template:
            if setting == "backend" and not backend_is_local:
                continue
            raise FleetError(f"kind {kind} has no template for {setting}")
        parts.extend(fill(f"setting_args.{setting}", item, values) for item in template)
    return parts


def _extra(entry: Mapping) -> list[str]:
    args = entry.get("args") or []
    if not isinstance(args, list) or not all(isinstance(item, str) for item in args):
        raise FleetError("args must be a list of strings")
    return list(args)


def _launch_lines(gen: Gen, values: Mapping[str, str], tail: list[str], launch: Mapping) -> tuple[str, ...]:
    bits = [f"{key}={shlex.quote(fill(f'launch.env.{key}', str(raw), values))}"
            for key, raw in (launch.get("env") or {}).items()]
    bits.extend(shlex.quote(fill("launch.command", item, values)) for item in launch.get("command") or [])
    bits.extend(shlex.quote(part) for part in tail)
    bits.extend(shlex.quote(fill("launch.final_args", item, values)) for item in launch.get("final_args") or [])
    inner = " ".join(bits)
    return (line(["herdr", "pane", "run", gen.pane, inner]),
            line(["herdr", "agent", "rename", gen.pane, gen.herdr_name]))

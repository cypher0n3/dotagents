"""Herdr reads and sends for the agent tool (spec: docs/specs/fleet-config.md, Agent Tool)."""

from __future__ import annotations

import fnmatch
import json
import re
import shlex
import subprocess
import sys
import time
from collections.abc import Callable
from pathlib import Path

from fleet_config import unique_named

from . import agent_start, command_gen, herdr, sender, trust
from .agent_target import Target
from .bounded import run_bounded
from .daemon import load_profiles
from .errors import FleetError
from .herdr import Herdr, Seat, unique_named_seat
from .paths import HERDR_SEND, agents_root, resolve_tool
from .reasons import READY, WORKING
from .screen import read_input_box


class SendTimeout(FleetError):
    """herdr_send.py was killed because it ran past the send bound."""


# The spec requires a bounded wait and does not name the number. This is the herdr CLI's own timeout.
BOUND_SECONDS = herdr.HERDR_TIMEOUT_SECONDS
POLL_SECONDS = 0.2
NEW_PANE = "<new-pane>"
NO_SESSION = ("no session to resume; --fresh needs direction to start without context. "
              "Ask the operator.")


def seats(io, kinds_map: dict, *, name: str | None = None, reported: list[dict] | None = None) -> list[Seat]:
    """Return live seats, verifying only the named rows when a name is supplied."""
    client = _client(io)
    reported = client.agents() if reported is None else reported
    if name is not None:
        reported = [row for row in reported if str(row.get("name") or "").casefold() == name.casefold()]
    if not reported:
        return []
    panes = client.pane_rows()
    active = []
    for row in reported:
        pane = str(row["pane_id"])
        if not _at_shell(pane, panes, _process(io, pane)):
            active.append(row)
    return herdr.seats(active, kinds_map)


def pane_for_launch(io, target: Target, requested: str | None) -> tuple[str, tuple[str, ...]]:
    """Return the pane to start in, and the commands that put it in the seat directory."""
    rows = _client(io).pane_rows()
    if requested:
        if not _at_shell(requested, rows, _process(io, requested)):
            raise FleetError(f"pane {requested} is not at a shell prompt")
        return requested, (command_gen.cd_line(requested, str(target.home)),)
    existing = _tab_pane(io, target.name, rows, _client(io).tab_labels())
    if existing:
        return existing, (command_gen.cd_line(existing, str(target.home)),)
    return NEW_PANE, (command_gen.tab_line(_workspace(io), str(target.home), target.name),)


def prepare_home(target: Target) -> None:
    """Refuse an agent home outside the agent root or not on disk; a launch never creates one."""
    home = Path(target.home)
    root = target.config.root_dir()
    resolved, base = home.resolve(), Path(root).resolve()
    if resolved == base or not resolved.is_relative_to(base):
        raise FleetError(f"agent home {home} is not inside {root}")
    if not home.is_dir():
        raise FleetError(f"agent home {home} does not exist; create the agent with `fleet_agents.py add`, "
                         "or fix the folder")


def down_pane(io, target: Target, recorded: tuple[str, str] | None) -> str:
    """Return the shell pane a relaunch of an exited agent should reuse."""
    rows = _client(io).pane_rows()
    if recorded and _at_shell(recorded[0], rows, _process(io, recorded[0])):
        return recorded[0]
    existing = _tab_pane(io, target.name, rows, _client(io).tab_labels())
    if existing:
        return existing
    if recorded:
        raise FleetError(f"pane {recorded[0]} is not at a shell prompt")
    raise FleetError(f"no pane recorded for {target.name} and it has no tab")


def tools(io) -> tuple[str, str]:
    """Return the Python interpreter and the herdr_send.py path."""
    return sys.executable, str(resolve_tool(agents_root(io.env, io.home), *HERDR_SEND))


def require_rename(io, spec: dict) -> None:
    """Refuse a launch template when this herdr cannot rename the agent afterwards."""
    if spec.get("launch") and not _client(io).rename_available():
        raise FleetError("herdr agent rename is not available")


def until_idle(io, target: Target, wait: float) -> Seat | None:
    """Poll while the seat is working, up to wait seconds. None means it exited during the wait."""
    deadline = _mono(io) + wait
    current = unique_named_seat(seats(io, target.kinds, name=target.name), target.name)
    while current is not None and current.state == WORKING and _mono(io) < deadline:
        _sleep(io, min(POLL_SECONDS, deadline - _mono(io)))
        current = unique_named_seat(seats(io, target.kinds, name=target.name), target.name)
    return current


def turn_problem(io, target: Target, seat: Seat, *, fresh: bool, session: str, need_session: bool,
                 waited: bool) -> str | None:
    """Return why this turn must not be closed, or None when the checks pass."""
    spec = kind_spec(target, seat.kind)
    lines = visible(io, seat.pane)
    if seat.state == "blocked" or _pattern_blocked(spec, seat, lines):
        return f"{target.name} has an open dialog"
    if seat.state not in READY:
        return _not_ready(target.name, seat.state, waited)
    problem = _input_problem(io, target.name, spec, seat)
    if problem:
        return problem
    if need_session and not fresh and not session:
        return f"{target.name}: nothing was closed; pass --session ID or --fresh. {NO_SESSION}"
    return None


def execute(io, command: str) -> None:
    """Run one generated herdr or herdr_send command. Only result sent counts for a send."""
    argv = shlex.split(command)
    if not argv:
        return
    if argv[:3] == ["herdr", "agent", "start"]:
        agent_start.run(io, argv, text=pane_text, invoke=_invoke, at_shell=_at_shell,
                        rows=lambda: _client(io).pane_rows(), process=_process, bound=BOUND_SECONDS)
        return
    if argv[:3] == ["herdr", "agent", "rename"] and len(argv) == 5:
        if not wait_registered(io, argv[3]):
            raise FleetError(f"agent registration timed out in pane {argv[3]}")
    try:
        code, stdout, err = _invoke(io, argv)
    except herdr.HerdrUnavailable as error:
        if agent_start.agent_not_ready(argv, error):
            return
        raise
    if argv[0] == "herdr":
        return
    if code:
        raise FleetError(f"herdr_send.py exited {code}: {err.strip()}")
    _require_sent(io, argv, stdout)


def confirm_named(io, target: Target, *, before: list[str]) -> bool:
    """Return whether the naming send took within the herdr timeout: the title matches the kind's rule, or a line
    added after before names the agent and says it was renamed or its name was set, as pi's "Session name set:"
    does. A kind without session naming has nothing to confirm."""
    if not target.spec.get("session_naming"):
        return True
    deadline = _mono(io) + BOUND_SECONDS
    wanted = target.name.casefold()
    while True:
        seat = unique_named_seat(seats(io, target.kinds, name=target.name), target.name)
        lines = trust.lines_after(before, pane_history(io, seat.pane)) if seat else []
        titled = bool(seat and _title_matches(target.spec, target.name, seat.title))
        if titled or any(_says_named(line.casefold(), wanted) for line in lines):
            return True
        if _mono(io) >= deadline:
            return False
        _sleep(io, min(POLL_SECONDS, max(0.0, deadline - _mono(io))))


def _says_named(line: str, wanted: str) -> bool:
    """Return whether a casefolded pane line reports that the session took the casefolded name wanted."""
    return wanted in line and ("renamed" in line or "name set" in line)


def _title_matches(spec: dict, name: str, title: str) -> bool:
    """Return whether title matches the kind's title rule. `{name} | *` does not match the bare name."""
    rule = str(spec.get("title") or "{name}")
    escaped = name.replace("[", "[[]").replace("*", "[*]").replace("?", "[?]")
    return fnmatch.fnmatchcase(title.casefold(), rule.replace("{name}", escaped).casefold())


def close_send(io, command: str) -> None:
    """Run the exit send. Only a report whose result is sent closes the agent."""
    argv = shlex.split(command)
    if not argv:
        return
    _code, stdout, err = _invoke(io, argv)
    report = _send_report(stdout)
    if report.get("result") == "sent":
        return
    message = report.get("message_id")
    if message and len(argv) >= 2:
        _invoke(io, [argv[0], argv[1], "pending", "drop", str(message)])
    detail = err.strip()
    raise FleetError(f"nothing was closed: {detail}" if detail else "nothing was closed")


def start_kinds(io) -> set[str]:
    """Return the kinds this herdr can start."""
    return _client(io).start_kinds()


def wait_registered(io, pane: str) -> bool:
    """Wait within the startup bound for an actual agent in the pane, before assigning its name."""
    def registered() -> bool:
        try:
            row = _client(io).agent(pane)
        except herdr.HerdrUnavailable as error:
            if "agent_not_found" in str(error):
                return False
            raise
        return str(row.get("pane_id") or "") == pane and bool(row.get("agent"))

    return _until(io, registered)


def wait_box(io, target: Target, pane: str) -> bool:
    """Poll until the visible screen is a verified empty input box, or the herdr timeout elapses."""
    def ready() -> bool:
        seat = unique_named_seat(seats(io, target.kinds, name=target.name), target.name)
        return bool(seat and seat.pane == pane and _empty_box(io, target, seat))

    return _until(io, ready)


def shell_foreground(io, pane: str) -> bool:
    """Return whether the pane's shell is the foreground process."""
    return _at_shell(pane, _client(io).pane_rows(), _process(io, pane))


def poll(io, ready, seconds: float) -> bool:
    """Poll ready until it is true or seconds elapse."""
    deadline = _mono(io) + seconds
    while True:
        if ready():
            return True
        if _mono(io) >= deadline:
            return False
        _sleep(io, min(POLL_SECONDS, max(0.0, deadline - _mono(io))))


def exit_prompt(io, target: Target, live: Seat, seen: list[str]) -> str:
    """Return what shows that the kind answered its exit command with a prompt, or empty when nothing does.

    seen is the visible screen from before the exit, so a line already there, such as a quote, does not count.
    A blocked seat counts too, because the pattern can miss a prompt the kind reworded.
    """
    pattern = kind_spec(target, live.kind).get("exit_prompt")
    if not pattern:
        return ""
    for line in trust.lines_after(seen, visible(io, live.pane)):
        if re.search(pattern, line):
            return line.strip()
    seat = unique_named_seat(seats(io, target.kinds, name=live.name), live.name)
    return "herdr reports the agent blocked" if seat is not None and seat.state == "blocked" else ""


def wait_clear(io, pane: str, name: str, *, while_up: Callable[[], None] | None = None) -> bool:
    """Wait until the pane is a shell and herdr no longer lists name, within one bound.

    while_up runs on each poll that finds the agent still in the pane, and may raise to stop the wait.
    """
    def ready() -> bool:
        shell = _at_shell(pane, _client(io).pane_rows(), _process(io, pane))
        if not shell and while_up is not None:
            while_up()
        return shell and _name_gone(io, name)

    return _until(io, ready)


def _until(io, ready) -> bool:
    """Poll ready until it is true or the herdr timeout elapses."""
    deadline = _mono(io) + BOUND_SECONDS
    while True:
        if ready():
            return True
        if _mono(io) >= deadline:
            return False
        _sleep(io, min(POLL_SECONDS, max(0.0, deadline - _mono(io))))


def _name_gone(io, name: str) -> bool:
    """A name is free only when the actual registration list no longer reserves it."""
    try:
        registered = _client(io).agents()
    except herdr.HerdrUnavailable:
        return False
    return not any(str(row.get("name") or "").casefold() == name.casefold() for row in registered)


def pane_ids(io) -> set[str]:
    """Return the pane ids herdr lists right now."""
    return {str(row["pane_id"]) for row in _client(io).pane_rows()}


def created(io, before: set[str]) -> str:
    """Return the one pane id that appeared after a tab create."""
    fresh = [str(row["pane_id"]) for row in _client(io).pane_rows() if str(row["pane_id"]) not in before]
    if len(fresh) != 1:
        raise FleetError("tab create did not yield one new pane")
    return fresh[0]


def wait_ready(io, target: Target, *, watch_dialog: bool) -> str:
    """Poll until the input box is ready, a trust dialog shows, or the herdr timeout elapses.

    Herdr can report idle before the box accepts text, for every kind. A trusted record does not
    wait on dialog chrome, and it still waits for a verified empty input box. While the record is
    absent, a dialog stops the launch. A kind marked ready unverified fails at once.
    """
    if target.spec.get("ready") == "unverified":
        kind = target.entry.get("kind") or "kind"
        raise FleetError(f"kind {kind} ready wait is unverified")
    deadline = _mono(io) + BOUND_SECONDS
    while True:
        seat = unique_named_seat(seats(io, target.kinds, name=target.name), target.name)
        if seat and watch_dialog and _opens_dialog(io, target, seat):
            return "needs_trust"
        if seat and _launch_ready(io, target, seat):
            return "ready"
        if _mono(io) >= deadline:
            return "timeout"
        _sleep(io, min(POLL_SECONDS, max(0.0, deadline - _mono(io))))


def visible(io, pane: str) -> list[str]:
    """Return the pane's visible screen."""
    return _client(io).visible(pane)


def pane_text(io, pane: str) -> list[str]:
    """Return the pane's recent output and its visible screen."""
    client = _client(io)
    return [*client.tail(pane, 200), *client.visible(pane)]


def pane_history(io, pane: str) -> list[str]:
    """Return unwrapped scrollback. A quit line or a rename ack is only a line added after this tool's send."""
    return _client(io).history(pane, 2000)


def _not_ready(name: str, state: str, waited: bool) -> str:
    if state == WORKING and waited:
        return f"{name} is working; nothing interrupts a turn"
    if state == WORKING:
        return f"{name} is working; pass --wait SECONDS to wait for the turn to end"
    return f"{name} is {state}; refusing to exit it"


def _empty_box(io, target: Target, seat: Seat) -> bool:
    """Return whether the visible screen is a verified empty input box for this seat's kind."""
    spec = kind_spec(target, seat.kind)
    delivery = spec.get("delivery") or {}
    profile = _profiles(io).get(delivery.get("tui") or seat.kind)
    box = read_input_box(_client(io).visible(seat.pane, ansi=True), profile)
    return box.empty and not box.unverified


def _input_problem(io, name: str, spec: dict, seat: Seat) -> str | None:
    delivery = spec.get("delivery") or {}
    profile = _profiles(io).get(delivery.get("tui") or seat.kind)
    box = read_input_box(_client(io).visible(seat.pane, ansi=True), profile)
    if box.unverified:
        return f"{name} input box is unverified ({box.unverified})"
    if not box.empty:
        return f"{name} has unsent input"
    return None


def _launch_ready(io, target: Target, seat: Seat) -> bool:
    """Idle or done is ready only when the visible screen is a verified empty input box."""
    if seat.state not in READY:
        return False
    return _empty_box(io, target, seat)


def _require_sent(io, argv: list[str], stdout: str) -> None:
    """Accept only a herdr_send report of sent. Anything else drops the message and fails."""
    report = _send_report(stdout)
    if report.get("result") == "sent":
        return
    message = report.get("message_id")
    if message and len(argv) >= 2:
        _invoke(io, [argv[0], argv[1], "pending", "drop", str(message)])
    result = report.get("result") or "missing"
    raise FleetError(f"herdr_send.py result {result}")


def _pattern_blocked(spec: dict, seat: Seat, lines: list[str]) -> bool:
    pattern = spec.get("blocked_pattern")
    return bool(pattern) and seat.state in READY and any(re.search(pattern, line) for line in lines)


def _invoke(io, argv: list[str]) -> tuple[int, str, str]:
    """Run one herdr command or one herdr_send argv. herdr_send uses the send timeout."""
    if argv[0] == "herdr":
        return 0, _client(io).command(argv[1:]), ""
    try:
        invoke = io.send_run or (lambda item: run_bounded(item, dict(io.env), sender.PROC_TIMEOUT_SECONDS))
        return invoke(argv)
    except subprocess.TimeoutExpired as error:
        raise SendTimeout(f"herdr_send.py timed out after {sender.PROC_TIMEOUT_SECONDS:g} s") from error


def _send_report(stdout: str) -> dict:
    """Return the last JSON object herdr_send printed, or empty when it printed none."""
    text = stdout.strip().splitlines()
    if not text:
        return {}
    try:
        report = json.loads(text[-1])
    except json.JSONDecodeError:
        return {}
    return report if isinstance(report, dict) else {}


def _process(io, pane: str) -> dict:
    """Return process-info for one pane, or empty when herdr cannot read it."""
    try:
        return _client(io).process_info(pane)
    except herdr.HerdrUnavailable:
        return {}


def _tab_pane(io, name: str, rows: list[dict], labels: dict[str, str]) -> str | None:
    wanted = name.casefold()
    matches = [str(row["pane_id"]) for row in rows
               if labels.get(str(row.get("tab_id") or ""), "").casefold() == wanted
               and _at_shell(str(row["pane_id"]), rows, _process(io, str(row["pane_id"])))]
    if len(matches) > 1:
        raise FleetError(f"{name} has more than one tab at a shell prompt")
    return matches[0] if matches else None


def _at_shell(pane: str, rows: list[dict], process: dict) -> bool:
    """A pane is at a shell prompt when its shell pid is the foreground process group."""
    listed = any(str(row.get("pane_id")) == pane for row in rows)
    shell = process.get("shell_pid")
    group = process.get("foreground_process_group_id")
    return listed and shell is not None and group is not None and shell == group


def _workspace(io) -> str:
    chosen = io.env.get("HERDR_WORKSPACE_ID")
    if chosen:
        return chosen
    found = list(dict.fromkeys(_client(io).workspace_ids().values()))
    if len(found) == 1:
        return found[0]
    raise FleetError("set HERDR_WORKSPACE_ID to the workspace for the new tab")


def _opens_dialog(io, target: Target, seat: Seat) -> bool:
    spec = kind_spec(target, seat.kind)
    if seat.state == "blocked":
        return True
    return _pattern_blocked(spec, seat, visible(io, seat.pane))


def _client(io) -> Herdr:
    return Herdr(io.herdr_run or herdr.subprocess_runner)


def _profiles(io) -> dict:
    return load_profiles(Path(tools(io)[1]))


def kind_spec(target: Target, kind: str) -> dict:
    """Return the live seat's kind spec, or the entry's kind when that live kind is not known."""
    key = unique_named(target.kinds, kind, error=FleetError)
    return target.kinds[key] if key is not None else target.spec


def _mono(io) -> float:
    return io.mono() if io.mono else time.monotonic()


def _sleep(io, seconds: float) -> None:
    (io.sleep or time.sleep)(seconds)

"""Fail a refused agent start from the pane text, and confirm a naming send took."""

from __future__ import annotations

import fnmatch
import json
import shutil
import subprocess

from . import herdr, trust
from .bounded import Rejected, run_polled
from .errors import FleetError


def run(io, argv: list[str], *, text, invoke, at_shell, rows, process, bound: float) -> None:
    """Start the agent. A pane that shows the start was refused fails with that text, not the bound."""
    pane = _option(argv, "--pane")
    before = text(io, pane) if pane else []
    if io.herdr_run is not None:
        _injected(io, argv, pane, before, text=text, invoke=invoke)
        return
    _live(io, argv, pane, before, text=text, at_shell=at_shell, rows=rows, process=process, bound=bound)


def confirm_named(io, target, *, seats, named, text, mono, sleep, bound: float, poll: float,
                  before: list[str] | None = None) -> None:
    """Wait until the title matches the kind's rule, or a line printed after before says it was renamed."""
    if not target.spec.get("session_naming"):
        return
    deadline = mono(io) + bound
    wanted = target.name.casefold()
    while True:
        seat = named(seats(io, target.kinds, name=target.name), target.name)
        lines = text(io, seat.pane) if seat else []
        if before is not None:
            lines = trust.lines_after(before, lines)
        titled = bool(seat and _title_matches(target.spec, target.name, seat.title))
        said = any(wanted in line.casefold() and "renamed" in line.casefold() for line in lines)
        if titled or said:
            return
        if mono(io) >= deadline:
            raise FleetError("naming did not take")
        sleep(io, min(poll, max(0.0, deadline - mono(io))))


def _title_matches(spec: dict, name: str, title: str) -> bool:
    """Return whether title matches the kind's title rule. `{name} | *` does not match the bare name."""
    rule = str(spec.get("title") or "{name}")
    pattern = rule.replace("{name}", _glob_escape(name))
    return fnmatch.fnmatchcase(title.casefold(), pattern.casefold())


def _glob_escape(name: str) -> str:
    return name.replace("[", "[[]").replace("*", "[*]").replace("?", "[?]")


def agent_not_ready(argv: list[str], error: herdr.HerdrUnavailable) -> bool:
    """Return whether a failed herdr agent start is agent_not_ready. The agent is up."""
    if argv[:3] != ["herdr", "agent", "start"]:
        return False
    text = str(error)
    start = text.find("{")
    if start < 0:
        return False
    try:
        data = json.loads(text[start:])
    except json.JSONDecodeError:
        return False
    body = data.get("error") if isinstance(data, dict) else None
    return isinstance(body, dict) and body.get("code") == "agent_not_ready"


def _injected(io, argv: list[str], pane: str, before: list[str], *, text, invoke) -> None:
    try:
        invoke(io, argv)
    except herdr.HerdrUnavailable as error:
        if agent_not_ready(argv, error):
            return
        refused = _rejected_text(io, pane, before, text=text)
        if refused:
            raise FleetError(refused) from error
        raise


def _live(io, argv: list[str], pane: str, before: list[str], *, text, at_shell, rows, process, bound: float) -> None:
    binary = shutil.which("herdr")
    if not binary:
        raise herdr.HerdrUnavailable("herdr not found in PATH")
    seen = {"agent": False}

    def reject() -> str:
        return _reject_now(io, pane, before, seen, text=text, at_shell=at_shell, rows=rows, process=process)

    try:
        code, stdout, stderr = run_polled([binary, *argv[1:]], None, bound, reject)
    except Rejected as error:
        raise FleetError(str(error)) from error
    except subprocess.TimeoutExpired as error:
        raise herdr.HerdrUnavailable(f"herdr agent start timed out after {bound:g} s") from error
    if code:
        message = f"herdr agent start failed: {(stderr or stdout).strip()}"
        error = herdr.HerdrUnavailable(message)
        if agent_not_ready(argv, error):
            return
        refused = _rejected_text(io, pane, before, text=text)
        if refused:
            raise FleetError(refused) from error
        raise error


def _reject_now(io, pane: str, before: list[str], seen: dict, *, text, at_shell, rows, process) -> str:
    """Return the pane text when this start was refused, or empty while it may still be coming up."""
    if not pane:
        return ""
    refused = _rejected_text(io, pane, before, text=text)
    if refused:
        return refused
    if at_shell(pane, rows(), process(io, pane)):
        if seen["agent"]:
            return "\n".join(text(io, pane))
        return ""
    seen["agent"] = True
    return ""


def _rejected_text(io, pane: str, before: list[str], *, text) -> str:
    if not pane:
        return ""
    added = trust.lines_after(before, text(io, pane))
    if any("No conversation found" in line for line in added):
        return "\n".join(added)
    return ""


def _option(argv: list[str], name: str) -> str:
    if name not in argv:
        return ""
    index = argv.index(name)
    return argv[index + 1] if index + 1 < len(argv) else ""

"""Launch, relaunch, stop, and check (spec: docs/specs/fleet-config.md, Agent Tool).

Herdr and herdr_send are injected on Io. A dry run, and a kind with verified false, only print.
The event log is written after the exit checks pass and before anything closes, so a refused turn
leaves the log unchanged and the record still precedes the close.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import replace
from pathlib import Path
from typing import NoReturn

from . import (agent_check, agent_live, agent_permit, agent_temp, backend_start, backends, budget_start,
               cli_tolerance, command_gen, kinds, memory_copy, session_log, session_move, trust, trust_grant)
from .agent_target import Api, Plan, Target
from .errors import FleetError
from .herdr import Seat, unique_named_seat
from .paths import config_dir
from .policy import PolicyStore
from .reasons import WORKING

NEEDS_TRUST = 3
# Long enough to see /quit or /exit land, and short enough that one miss stays inside the herdr bound.
EXIT_SEE_SECONDS = 2.0


class NeedsTrust(cli_tolerance.ToolError):
    """The agent is up and waiting on a trust dialog. This is exit 3, not a failed start."""

    def __init__(self, pane: str, step: str, remaining: list[str]) -> None:
        self.pane = pane
        self.step = step
        self.remaining = remaining


def run(io, args, fleet: str, api: Api) -> int:
    """Run one agent subcommand."""
    if args.agent_command == "temp":
        return agent_temp.run(io, args, fleet, api)
    if args.agent_command in {"launch", "relaunch"}:
        budget_start.check(io, args, fleet, api)
        return backend_start.run(io, args, fleet, api, lambda selected: _with_trust(selected, args, fleet, api))
    return _with_trust(io, args, fleet, api)


def _with_trust(io, args, fleet: str, api: Api) -> int:
    """A trust dialog is a live start, so retain its backend allocation."""
    try:
        return _run(io, args, fleet, api)
    except NeedsTrust as stop:
        fields = trust_grant.stop_fields(io, args, args.agent_command, lambda: _load(io, api, args.name, fleet))
        api.emit(io, {"status": "needs_trust", "pane": stop.pane, "step": stop.step,
                      "remaining": list(stop.remaining), **fields})
        return NEEDS_TRUST


def check_arguments(io, args, usage) -> None:
    """Report the usage errors of an agent subcommand that need no file, before a batch runs any operation."""
    wait = getattr(args, "wait", None)
    if args.agent_command != "check" and wait is not None and wait < 0:
        usage(io, "--wait SECONDS must be zero or greater")


def _run(io, args, fleet: str, api: Api) -> int:
    """Dispatch one agent subcommand. NeedsTrust propagates to run."""
    if args.agent_command == "check":
        return agent_check.run(io, fleet, api, args.all)
    if args.agent_command == "launch":
        return _launch(io, args, fleet, api)
    if args.agent_command == "relaunch":
        return _relaunch(io, args, fleet, api)
    return _stop(io, args, fleet, api)


def _launch(io, args, fleet: str, api: Api) -> int:
    target = _load(io, api, args.name, fleet)
    _require_startable(io, target)
    found = agent_live.seats(io, target.kinds)
    caller = agent_permit.caller(io, target, found, fleet, action="launch")
    running = unique_named_seat(found, target.name)
    if running:
        raise FleetError(f"{target.name} is already running in pane {running.pane}; "
                         f"use agent relaunch {target.name} or agent stop {target.name}")
    grant = trust_grant.plan(io, args, target)
    grant.require_listed(io, target, "launch")
    agent_live.prepare_home(target)
    pane, prelude = agent_live.pane_for_launch(io, target, args.pane)
    plan = _plan(target, pane, "", True, agent_live.tools(io), exit_too=False, prelude=prelude)
    agent_live.require_rename(io, target.spec)
    if _previewing(args, target):
        _show(io, api, {"caller": caller, "running": False, "pane": pane, **grant.checks()}, plan, target.spec)
        return 0
    config_dir(io.env, io.home, fleet, adopt=True)
    grant.apply(io, api, fleet, target)
    _record(io, api, fleet, "launch", target.name, pane=pane, session="unknown")
    final = _run_start(io, api, target, plan, session="", fresh=True, opened="checked")
    _record_ready_session(io, api, fleet, target, final)
    api.emit(io, {"action": "launch", "name": target.name, "pane": final, **grant.checks()})
    return 0


def _relaunch(io, args, fleet: str, api: Api) -> int:
    target = _load(io, api, args.name, fleet)
    _require_startable(io, target)
    found = agent_live.seats(io, target.kinds)
    caller = agent_permit.caller(io, target, found, fleet, action="relaunch")
    live = unique_named_seat(found, target.name)
    if live is None:
        return _relaunch_down(io, args, fleet, api, target, caller=caller, fallback="")
    return _relaunch_up(io, args, fleet, api, target, caller=caller, live=live)


def _relaunch_up(io, args, fleet: str, api: Api, target: Target, *, caller: str, live: Seat) -> int:
    spec = agent_live.kind_spec(target, live.kind)
    session = args.session or (live.session if trust.trusts_herdr_session(spec) else "")
    grant = trust_grant.plan(io, args, target)
    grant.require_listed(io, target, "relaunch")
    trusted = grant.before_exit(io, target, live)
    waited = live.state == WORKING and getattr(args, "wait", None) is not None
    if waited:
        live = agent_live.until_idle(io, target, args.wait)
        if live is None:
            return _relaunch_down(io, args, fleet, api, target, caller=caller, fallback=session)
        spec = agent_live.kind_spec(target, live.kind)
        if not args.session and trust.trusts_herdr_session(spec):
            session = live.session
    pending = not args.fresh and not session and trust.names_quit_line(spec)
    problem = agent_live.turn_problem(io, target, live, fresh=args.fresh, session=session,
                                      need_session=not pending, waited=waited)
    if problem:
        raise FleetError(problem)
    move, shown = _planned_move(io, target, spec, live, session=session, fresh=args.fresh, pending=pending)
    agent_live.prepare_home(target)
    prelude = (command_gen.cd_line(live.pane, str(target.home)),)
    logged = session_log.PENDING if pending else session
    plan = _plan(target, live.pane, "" if pending else session, args.fresh, agent_live.tools(io), exit_too=True,
                 prelude=prelude, exit_spec=spec)
    agent_live.require_rename(io, target.spec)
    checks = {"caller": caller, "running": True, "state": live.state, "pane": live.pane, "session": logged,
              "input": "empty", "dialog": False, **grant.checks(),
              **_present(trust=trusted, session_move=shown,
                         memory_copy=memory_copy.preview(io, target, live, source=(shown or {}).get("source")))}
    if _previewing(args, target):
        _show(io, api, checks, plan, target.spec)
        return 0
    config_dir(io.env, io.home, fleet, adopt=True)
    grant.apply(io, api, fleet, target)
    _record_fresh(io, api, fleet, target.name, live.pane, fresh=args.fresh)
    before = agent_live.pane_history(io, live.pane) if pending else None
    if pending:
        _record(io, api, fleet, "relaunch", target.name, pane=live.pane, session="", pending=True)
    _confirm_exit(io, api, target, live, plan.exiting, session=logged,
                  rest=[*plan.prelude, *plan.start, *plan.naming])
    plan, session = _gap_or_down(io, api, fleet, target, live=live, plan=plan, session=logged, before=before)
    _require_offline(io, api, fleet, target, live=live, session="unknown" if args.fresh else session)
    if move:
        folders = _move_session(io, api, fleet, target, live=live, move=move, session=session)
        carried = memory_copy.carry(io, target, live, source=folders[0])
        return _finish_moved(io, api, fleet, target, plan, session=session, move=move, folders=folders,
                             carried={**carried, **grant.checks()})
    carried = memory_copy.carry(io, target, live, source=None)
    return _finish_relaunch(io, api, fleet, target, plan, session=session, fresh=args.fresh, opened="exit sent",
                            carried={**carried, **grant.checks()})


def _present(**checks: object) -> dict:
    """Return the checks that have a result."""
    return {key: value for key, value in checks.items() if value}


def _planned_move(io, target: Target, spec: dict, live: Seat, *, session: str, fresh: bool,
                  pending: bool) -> tuple[session_move.Move | None, dict | None]:
    """Plan the move and, when the id is known, check the transcript and the move before the exit (R-FLEET-214).

    A kind filed by start folder is checked from the home even when no move is planned; a transcript already in
    the home's folder needs no move.
    """
    if fresh:
        return None, None
    move = session_move.planned(spec, live.cwd, target.home, name=target.name)
    checked = move or (None if pending else session_move.at_home(spec, target.home))
    if checked is None:
        return None, None
    shown = {"from": str(checked.old), "to": str(checked.new)} if move else None
    if pending:
        return move, shown
    source = session_move.source_folder(checked, io.home, session, name=target.name)
    if shown:
        shown["source"] = str(source)
    return (checked if session_move.needs_move(checked, io.home, source) else None), shown


def _relaunch_down(io, args, fleet: str, api: Api, target: Target, *, caller: str, fallback: str) -> int:
    """Relaunch an agent that has already exited. The exit send is skipped."""
    recorded = session_log.last(io, fleet, target.name)
    session = args.session or session_log.stored(fallback) or (recorded[1] if recorded else "")
    if not args.fresh and not session:
        raise FleetError(agent_live.NO_SESSION)
    grant = trust_grant.plan(io, args, target)
    grant.require_listed(io, target, "relaunch")
    agent_live.prepare_home(target)
    pane = agent_live.down_pane(io, target, recorded)
    prelude = (command_gen.cd_line(pane, str(target.home)),)
    plan = _plan(target, pane, session, args.fresh, agent_live.tools(io), exit_too=False, prelude=prelude)
    agent_live.require_rename(io, target.spec)
    checks = {"caller": caller, "running": False, "pane": pane, "session": session, **grant.checks()}
    if _previewing(args, target):
        _show(io, api, checks, plan, target.spec)
        return 0
    config_dir(io.env, io.home, fleet, adopt=True)
    grant.apply(io, api, fleet, target)
    _record_fresh(io, api, fleet, target.name, pane, fresh=args.fresh)
    return _finish_relaunch(io, api, fleet, target, plan, session=session, fresh=args.fresh, opened="checked",
                            carried=grant.checks())


def _stop(io, args, fleet: str, api: Api) -> int:
    target = _load(io, api, args.name, fleet)
    found = agent_live.seats(io, target.kinds)
    caller = agent_permit.caller(io, target, found, fleet, action="stop")
    live = unique_named_seat(found, target.name)
    if live is None:
        return _stopped(io, api, args, target, caller=caller, pane="", session="")
    waited = live.state == WORKING and getattr(args, "wait", None) is not None
    if waited:
        live = agent_live.until_idle(io, target, args.wait)
        if live is None:
            return _stopped(io, api, args, target, caller=caller, pane="", session="")
    problem = agent_live.turn_problem(io, target, live, fresh=True, session=live.session, need_session=False,
                                      waited=waited)
    if problem:
        raise FleetError(problem)
    spec = agent_live.kind_spec(target, live.kind)
    plan = _plan(target, live.pane, live.session, True, agent_live.tools(io), exit_too=True, prelude=(),
                 start_too=False, exit_spec=spec)
    checks = {"caller": caller, "running": True, "state": live.state, "pane": live.pane, "session": live.session,
              "input": "empty", "dialog": False}
    if _previewing(args, target):
        _show(io, api, checks, plan, target.spec)
        return 0
    config_dir(io.env, io.home, fleet, adopt=True)
    _record_stop(io, api, fleet, target, live, plan=plan, spec=spec)
    return _stopped(io, api, args, target, caller=caller, pane=live.pane, session=live.session)


def _stopped(io, api: Api, args, target: Target, *, caller: str, pane: str, session: str) -> int:
    if _previewing(args, target):
        _show(io, api, {"caller": caller, "running": False, "pane": pane, "session": session},
              Plan(pane, "", (), (), ()), target.spec)
        return 0
    api.emit(io, {"action": "stop", "name": target.name, "pane": pane, "running": False})
    return 0


def _load(io, api: Api, name: str, fleet: str) -> Target:
    config, _path, document = api.loaded(io)
    entries = api.entries(document)
    key = api.find(entries, name)
    entry = dict(entries[key])
    if io.backend_choice:
        entry["backend"] = io.backend_choice
    merged = kinds.load_kinds(config.kinds)
    spec = api.kind(merged, str(entry.get("kind", "")))
    if spec is None:
        raise FleetError(f"{key}: kind {entry.get('kind')} does not exist")
    problems = api.problems(config, entries, io, fleet)
    if problems:
        raise FleetError("; ".join(problems))
    registry = _load_registry_optional(io, fleet)
    is_local = backends.local_backend(entry, registry) is not None
    return Target(config, merged, key, entry, spec, config.home(key), backend_is_local=is_local)


def _load_registry_optional(io, fleet: str) -> list[dict] | None:
    directory = config_dir(io.env, io.home, fleet)
    store = PolicyStore(directory)
    try:
        policy = store.load_valid() if store.exists() else {}
        path = backends.registry_path(policy, io.env, io.home)
        return backends.load_registry(path) if path.is_file() else None
    except FleetError:
        return None


def _plan(target: Target, pane: str, session: str, fresh: bool, pair: tuple[str, str], *, exit_too: bool,
          prelude: tuple[str, ...], start_too: bool = True, exit_spec: dict | None = None) -> Plan:
    """Return the commands this action would run. The exit uses the live kind; stop omits the start."""
    gen = _gen(target, pane, session, fresh)
    closing = replace(gen, spec=exit_spec) if exit_spec is not None else gen
    naming = command_gen.naming_line(pair[0], pair[1], gen) if start_too else ""
    exiting = command_gen.exit_line(pair[0], pair[1], closing) if exit_too else ""
    start = command_gen.start_lines(gen) if start_too else ()
    return Plan(pane, exiting, prelude, start, (naming,) if naming else ())


def _reported(io, target: Target, session: str, fresh: bool) -> str | None:
    """Return the session to show. After --fresh that is herdr's new value, or null when it has none."""
    if not fresh:
        return session
    found = unique_named_seat(agent_live.seats(io, target.kinds), target.name)
    return (found.session if found else "") or None


def _gen(target: Target, pane: str, session: str, fresh: bool) -> command_gen.Gen:
    return command_gen.Gen(name=target.name, herdr_name=target.name.casefold(), kind=str(target.entry.get("kind")),
                           pane=pane, home=str(target.home), entry=target.entry, spec=target.spec, session=session,
                           fresh=fresh, backend_is_local=target.backend_is_local)


def _run_start(io, api: Api, target: Target, plan: Plan, *, session: str, fresh: bool, opened: str) -> str:
    pane = plan.pane
    if pane == agent_live.NEW_PANE:
        before = agent_live.pane_ids(io)
        opened = _attempt(io, api, plan.prelude[0], opened=opened, remaining=[plan.prelude[0]], session=session)
        pane = agent_live.created(io, before)
        gen = _gen(target, pane, session, fresh)
        start = command_gen.start_lines(gen)
        text = command_gen.naming_line(*agent_live.tools(io), gen)
        naming = (text,) if text else ()
        prelude: tuple[str, ...] = ()
    else:
        start, naming, prelude = plan.start, plan.naming, plan.prelude
    if not agent_live.wait_clear(io, pane, target.name):
        _timed_out(io, api, opened, [*prelude, *start, *naming], session)
    opened = _run_lines(io, api, [*prelude, *start], opened=opened, session=session, tail=list(naming))
    outcome = agent_live.wait_ready(io, target, watch_dialog=trust.awaits_dialog(io, target))
    if outcome == "needs_trust":
        raise NeedsTrust(pane, trust.step_text(target), list(naming))
    if outcome != "ready":
        _start_timed_out(io, api, pane, list(naming), session)
    _name_seat(io, api, target, naming, opened=opened, session=session)
    return pane


def _gap_or_down(io, api: Api, fleet: str, target: Target, *, live: Seat, plan: Plan, session: str,
                 before: list[str] | None) -> tuple[Plan, str]:
    """Take the quit line. A missing line logs unknown and stops, and never starts."""
    plan, session, missed = _resume_after_exit(
        io, target, live, plan, fleet=fleet, session=session, before=before)
    if missed is None:
        return plan, session
    _record(io, api, fleet, "relaunch", target.name, pane=live.pane, session="unknown")
    _report_down(io, api, target.name, live.pane, missed)


def _finish_relaunch(io, api: Api, fleet: str, target: Target, plan: Plan, *, session: str, fresh: bool,
                     opened: str, carried: dict | None = None) -> int:
    """Start, then record the session. A failed start records the failure and leaves the last good session."""
    final = _start_or_fail(io, api, fleet, target, plan, session=session, fresh=fresh, opened=opened)
    logged = "unknown" if fresh or not session else session
    _record(io, api, fleet, "relaunch", target.name, pane=final, session=logged)
    body = {"action": "relaunch", "name": target.name, "pane": final, "session": _reported(io, target, session, fresh)}
    api.emit(io, {**body, **(carried or {})})
    return 0


def _require_offline(io, api: Api, fleet: str, target: Target, *, live: Seat, session: str) -> None:
    """Refuse to move or start anything while the old agent is still up. The refusal records the session."""
    if _offline(io, target, live):
        return
    _record(io, api, fleet, "stop", target.name, pane=live.pane, session=session or "unknown")
    raise FleetError(f"{target.name} is not offline in {live.pane}; nothing was moved or started. "
                     f"Run agent stop {target.name}, then agent relaunch {target.name}")


def _move_session(io, api: Api, fleet: str, target: Target, *, live: Seat, move: session_move.Move,
                  session: str) -> tuple[Path, Path]:
    """Move the session once the agent is offline. A refusal first records the session, as a stop does."""
    try:
        return session_move.move(move, io.home, session, name=target.name)
    except FleetError:
        _record(io, api, fleet, "stop", target.name, pane=live.pane, session=session or "unknown")
        raise


def _offline(io, target: Target, live: Seat) -> bool:
    """Return whether the pane's shell is the foreground and herdr no longer lists the agent."""
    gone = unique_named_seat(agent_live.seats(io, target.kinds), live.name) is None
    return gone and agent_live.shell_foreground(io, live.pane)


def _finish_moved(io, api: Api, fleet: str, target: Target, plan: Plan, *, session: str, move: session_move.Move,
                  folders: tuple[Path, Path], carried: dict) -> int:
    """Start in the home, then confirm the moved session runs there. An unconfirmed start is not a resume."""
    final = _start_or_fail(io, api, fleet, target, plan, session=session, fresh=False, opened="exit sent")

    def running() -> bool:
        return session_move.running_here(move.files, io.home, target.home, session)

    if not agent_live.poll(io, running, EXIT_SEE_SECONDS):
        _record(io, api, fleet, "relaunch", target.name, pane=final, session="unknown")
        api.emit(io, {"action": "relaunch", "name": target.name, "pane": final, "session": None, "resumed": False,
                      **carried})
        raise FleetError(f"{target.name} started in {target.home}, but session {session} was not seen running there, "
                         f"so this is not a resume. Run agent relaunch {target.name} --session {session}")
    _record(io, api, fleet, "relaunch", target.name, pane=final, session=session)
    shown = {"action": "relaunch", "name": target.name, "pane": final, "session": session}
    if folders[0] != folders[1]:
        shown["moved"] = {"from": str(folders[0]), "to": str(folders[1])}
    api.emit(io, {**shown, **carried})
    return 0


def _start_or_fail(io, api: Api, fleet: str, target: Target, plan: Plan, *, session: str, fresh: bool,
                   opened: str) -> str:
    try:
        return _run_start(io, api, target, plan, session=session, fresh=fresh, opened=opened)
    except (FleetError, NeedsTrust):
        _record_failed(io, api, fleet, target.name, plan.pane)
        raise


def _record_stop(io, api: Api, fleet: str, target: Target, live: Seat, *, plan: Plan, spec: dict) -> None:
    """Log herdr's id, else the quit line this exit printed, else the last id the log already holds."""
    if trust.trusts_herdr_session(spec) and live.session.strip():
        _record(io, api, fleet, "stop", target.name, pane=live.pane, session=live.session.strip())
        _confirm_exit(io, api, target, live, plan.exiting, session=live.session)
        return
    if trust.names_quit_line(spec):
        _stop_at_quit_line(io, api, fleet, target, live=live, plan=plan, spec=spec)
        return
    _confirm_exit(io, api, target, live, plan.exiting, session=live.session)
    _record(io, api, fleet, "stop", target.name, pane=live.pane, session=session_log.held(io, fleet, target.name))


def _stop_at_quit_line(io, api: Api, fleet: str, target: Target, *, live: Seat, plan: Plan, spec: dict) -> None:
    """Read the session from this exit when herdr has none this kind can use."""
    before = _confirm_exit(io, api, target, live, plan.exiting, session=live.session)
    found = _take_session(io, fleet, target, spec, live, lines=agent_live.pane_history(io, live.pane),
                          before=before, herdr_id=live.session)
    chosen = found or session_log.held(io, fleet, target.name)
    _record(io, api, fleet, "stop", target.name, pane=live.pane, session=chosen)


def _confirm_exit(io, api: Api, target: Target, live: Seat, command: str, *, session: str,
                  rest: list[str] | None = None) -> list[str]:
    """Exit the agent and wait until its process and its herdr name are gone.

    The return is the pane history from before the first send. ``rest`` is what a relaunch still has to run.
    A prompt the exit opens stops the wait, and nothing answers it.
    """
    pending = list(rest or [])
    seen = agent_live.visible(io, live.pane)

    def refuse_prompt() -> None:
        shown = agent_live.exit_prompt(io, target, live, seen)
        if shown:
            _report_stop(io, api, "exit sent", [command, *pending], session, message=_prompt_open(target, live, shown))

    before = _send_exit(io, api, target, live, command, pending=pending, refuse_prompt=refuse_prompt)
    if not agent_live.wait_clear(io, live.pane, live.name, while_up=refuse_prompt):
        _timed_out(io, api, "exit sent", pending, session)
    return before


def _prompt_open(target: Target, live: Seat, shown: str) -> str:
    return (f"{target.name} is still running in {live.pane}: its exit opened a prompt ({shown}). "
            f"Nothing answered it, because an answer can end running work. In that pane, keep the session open, "
            f"let the background work finish or stop it, then run this command again")


def _send_exit(io, api: Api, target: Target, live: Seat, command: str, *, pending: list[str],
               refuse_prompt: Callable[[], None]) -> list[str]:
    """Send the exit once the input box is empty, and once more with `--again` if it was not typed.

    Nothing is typed once the shell is the foreground, or once the exit has opened a prompt.
    """
    if agent_live.shell_foreground(io, live.pane):
        return agent_live.pane_history(io, live.pane)
    if not agent_live.wait_box(io, target, live.pane):
        _exit_missed(io, api, live.pane, command, live.session, typed=False, rest=pending)
    before = agent_live.pane_history(io, live.pane)
    text = command_gen.send_text(command)
    _close(io, api, command, session=live.session, rest=pending)
    if _exit_landed(io, target, live, before, text=text, refuse_prompt=refuse_prompt):
        return before
    if agent_live.shell_foreground(io, live.pane):
        return before
    refuse_prompt()
    resend = command_gen.with_again(command)
    _close(io, api, resend, session=live.session, rest=pending)
    if _exit_landed(io, target, live, before, text=text, refuse_prompt=refuse_prompt):
        return before
    _exit_missed(io, api, live.pane, resend, live.session, typed=True, rest=pending)


def _exit_landed(io, target: Target, live: Seat, before: list[str], *, text: str,
                 refuse_prompt: Callable[[], None]) -> bool:
    """Return whether the process left or the exit text showed up within the short bound."""
    def ready() -> bool:
        if agent_live.shell_foreground(io, live.pane):
            return True
        refuse_prompt()
        seat = unique_named_seat(agent_live.seats(io, target.kinds), live.name)
        if seat is None:
            return True
        added = trust.lines_after(before, agent_live.pane_history(io, live.pane))
        return bool(text) and any(text in line for line in added)

    return agent_live.poll(io, ready, EXIT_SEE_SECONDS)


def _exit_missed(io, api: Api, pane: str, command: str, session: str, *, typed: bool,
                 rest: list[str] | None = None) -> NoReturn:
    """Fail with the pane's last lines and the exit command that did not land."""
    lines = agent_live.pane_text(io, pane)
    last = "exit sent" if typed else "stop"
    api.emit(io, {"last_step": last, "session": session, "remaining": [command, *(rest or [])],
                  "last_lines": list(lines)})
    detail = "exit was not typed" if typed else "input box was not ready"
    raise FleetError(f"{detail}; last step that worked: {last}")


def _name_seat(io, api: Api, target: Target, naming: tuple[str, ...], *, opened: str, session: str) -> None:
    """Send the naming line and require it to take. The ready wait has already required the input box."""
    for command in naming:
        _send_naming(io, api, target, command, opened=opened, session=session)


def _send_naming(io, api: Api, target: Target, command: str, *, opened: str, session: str) -> None:
    """Send the naming line, and send it once more when the title does not change within the bound."""
    before = _history_of(io, target)
    opened = _attempt(io, api, command, opened=opened, remaining=[command], session=session)
    if agent_live.confirm_named(io, target, before=before):
        return
    opened = _attempt(io, api, command, opened=opened, remaining=[command], session=session)
    if agent_live.confirm_named(io, target, before=before):
        return
    _report_stop(io, api, opened, [command], session, message=f"naming did not take; last step that worked: {opened}")


def _history_of(io, target: Target) -> list[str]:
    """Return the scrollback snapshot for the live seat, or nothing when the seat is gone."""
    seat = unique_named_seat(agent_live.seats(io, target.kinds), target.name)
    return agent_live.pane_history(io, seat.pane) if seat else []


def _record_fresh(io, api: Api, fleet: str, name: str, pane: str, *, fresh: bool) -> None:
    """Log unknown before a --fresh start. The id this replaces is gone once --fresh is asked for."""
    if fresh:
        _record(io, api, fleet, "relaunch", name, pane=pane, session="unknown")


def _record_failed(io, api: Api, fleet: str, name: str, pane: str) -> None:
    """Append a failed relaunch. It has no session field, so the last good session stays."""
    api.append(io, fleet, f"agents relaunch {name} pane={pane} failed")


def _resume_after_exit(io, target: Target, live: Seat, plan: Plan, *, fleet: str, session: str,
                       before: list[str] | None) -> tuple[Plan, str, list[str] | None]:
    """Take a quit-line kind's session from the shared source, once the exit is confirmed.

    The third value is the post-exit pane text when the quit line has no session.
    """
    if before is None:
        return plan, session, None
    spec = agent_live.kind_spec(target, live.kind)
    found = _take_session(io, fleet, target, spec, live, lines=agent_live.pane_history(io, live.pane),
                          before=before, herdr_id=live.session)
    if not found:
        return plan, "", agent_live.pane_text(io, live.pane)
    resumed = _plan(target, live.pane, found, False, agent_live.tools(io), exit_too=False, prelude=plan.prelude)
    return resumed, found, None


def _run_lines(io, api: Api, commands: list[str], *, opened: str, session: str, tail: list[str]) -> str:
    """Run each command. A failure reports the last one that worked and everything still to run."""
    for index, command in enumerate(commands):
        opened = _attempt(io, api, command, opened=opened, remaining=[*commands[index:], *tail], session=session)
    return opened


def _close(io, api: Api, command: str, *, session: str, rest: list[str]) -> None:
    """Run one send. An exit reaches this only from ``_confirm_exit``."""
    try:
        agent_live.close_send(io, command)
    except agent_live.SendTimeout as error:
        _report_stop(io, api, "recorded", [command, *rest], session,
                     message=f"{error}; last step that worked: recorded")


def _attempt(io, api: Api, command: str, *, opened: str, remaining: list[str], session: str) -> str:
    try:
        agent_live.execute(io, command)
    except FleetError as error:
        _report_stop(io, api, opened, remaining, session, message=f"{error}; last step that worked: {opened}")
    return command


def _require_startable(io, target: Target) -> None:
    """Refuse a kind herdr cannot start when the kind also has no launch template."""
    if target.spec.get("launch"):
        return
    kind = str(target.entry.get("kind") or "")
    if kind.casefold() in {name.casefold() for name in agent_live.start_kinds(io)}:
        return
    raise FleetError(f"kind {kind} is refused: herdr cannot start it and it has no launch template")


def _previewing(args, target: Target) -> bool:
    return bool(getattr(args, "dry_run", False) or not target.spec.get("verified", False))


def _show(io, api: Api, checks: dict, plan: Plan, spec: dict) -> None:
    body = {"dry_run": True, "checks": checks, "commands": plan.lines()}
    if not spec.get("verified", False):
        body["verified"] = False
    api.emit(io, body)


def _record_ready_session(io, api: Api, fleet: str, target: Target, pane: str) -> None:
    """After a launch reaches ready, append the session herdr reported. A failed start leaves unknown."""
    if not trust.trusts_herdr_session(target.spec):
        return
    found = unique_named_seat(agent_live.seats(io, target.kinds), target.name)
    session = (found.session if found else "").strip()
    if not session:
        return
    _record(io, api, fleet, "launch", target.name, pane=pane, session=session)


def _record(io, api: Api, fleet: str, action: str, name: str, *, pane: str, session: str,
            pending: bool = False) -> None:
    """Append one launch, relaunch, or stop. Pending has no session field, so the placeholder cannot be resumed."""
    if pending:
        api.append(io, fleet, f"agents {action} {name} pane={pane} pending")
        return
    api.append(io, fleet, f"agents {action} {name} pane={pane} session={session}")


def _take_session(io, fleet: str, target: Target, spec: dict, live: Seat, *, lines: list[str],
                  before: list[str] | None, herdr_id: str) -> str:
    """Return herdr's id when this kind trusts it and has one, else the quit line, else empty."""
    if trust.trusts_herdr_session(spec) and herdr_id.strip():
        return herdr_id.strip()
    if not trust.names_quit_line(spec):
        return ""
    started = session_log.started(io, fleet, target.name, live.pane)
    return trust.session_after_exit(spec, target.entry, lines, before, started=started)


def _timed_out(io, api: Api, last: str, remaining: list[str], session: str) -> None:
    _report_stop(io, api, last, remaining, session, message=f"timed out; last step that worked: {last}")


def _start_timed_out(io, api: Api, pane: str, remaining: list[str], session: str) -> None:
    """The ready wait ran out. Name the pane and the lines still on it."""
    lines = agent_live.pane_text(io, pane)
    api.emit(io, {"last_step": "start", "session": session, "remaining": list(remaining), "pane": pane,
                  "last_lines": list(lines)})
    raise FleetError("timed out; last step that worked: start")


def _report_down(io, api: Api, name: str, pane: str, lines: list[str]) -> NoReturn:
    """Stop after the exit when the quit line has no session. The agent is already down."""
    resume = f"agent relaunch {name} --session ID"
    fresh = f"agent relaunch {name} --fresh"
    api.emit(io, {"agent": "down", "pane": pane, "command": resume, "remedies": [resume, fresh],
                  "last_lines": list(lines)})
    raise FleetError(f"{name} is down in {pane}; the quit line had no session. {resume}. {fresh}")


def _report_stop(io, api: Api, last: str, remaining: list[str], session: str, *, message: str) -> NoReturn:
    api.emit(io, {"last_step": last, "session": session, "remaining": list(remaining)})
    raise FleetError(message)

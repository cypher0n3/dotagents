"""The agent areas of the fleet setup check: herdr, agent command line tools, names, daemon, and envoy.

Spec: docs/draft_specs/fleet-setup-check.md (Areas items 1 to 3, 11, and 13).
"""

from __future__ import annotations

import io
from collections.abc import Callable, Mapping

from . import detected_agents, units
from .errors import FleetError
from .herdr import Herdr, Runner, workspace_of
from .kinds import load_kinds
from .setup_config import Settings
from .setup_report import INFO, MISSING, PRESENT, WRONG, Report, step

Which = Callable[[str], "str | None"]
# The shipped role list of docs/draft_specs/fleet-roles.md (The Role List), until references/roles.yaml exists.
SHIPPED_ROLES = ("captain", "envoy", "quartermaster", "admiral", "watcher", "builder", "reviewer", "tester",
                 "writer", "spec-author", "feature-author", "planner", "researcher")


def check_herdr(run: Runner, which: Which, settings: Settings, report: Report,
                *, env: Mapping[str, str] | None = None, dry_run: bool = False) -> None:
    """Report herdr on the path, `herdr agent list` answering, and each live seat not in the agents map."""
    if which("herdr") is None:
        report.add("herdr", "herdr-installed", MISSING, "herdr is not on the path",
                   step("Every fleet agent runs in a herdr pane.", "Install herdr now?", "Yes, follow the herdr "
                        "install guide", "No, not now"))
        return
    report.add("herdr", "herdr-installed", PRESENT, "herdr is on the path")
    try:
        seats = Herdr(run).agents()
    except FleetError as error:
        report.add("herdr", "herdr-running", WRONG, f"herdr agent list failed: {error}",
                   step("The fleet tools read liveness from herdr.", "Start the herdr server now?", "Yes", "No"))
        return
    report.add("herdr", "herdr-running", PRESENT, "herdr agent list answered")
    if settings.paths is not None:
        notes = io.StringIO()
        settings.paths = detected_agents.sync(
            settings.paths, seats, env=env or {}, fleet=settings.fleet,
            herdr=Herdr(run), notes=notes, dry_run=dry_run)
        settings.agents = dict(settings.paths.entries)
        report.notes.extend(notes.getvalue().splitlines())
    known = {name.casefold() for name in settings.agents}
    for seat in seats:
        name = str(seat.get("name") or "")
        if name and name.casefold() not in known:
            report.add("herdr", f"seat-{name}", INFO, f"unconfigured seat {name}: pane {seat.get('pane_id', '?')}, "
                                                      f"workspace {workspace_of(seat)}")


def check_agent_clis(which: Which, settings: Settings, report: Report) -> None:
    """Report, per agent, that its kind is known and the command the kind starts is on the path."""
    try:
        kinds = load_kinds(settings.kinds)
    except FleetError as error:
        report.add("agent-clis", "kinds", WRONG, str(error))
        return
    for name, entry in settings.agents.items():
        kind = entry.get("kind")
        if kind not in kinds:
            report.add("agent-clis", name, WRONG, f"kind {kind!r} is not a known agent kind",
                       step("The kind says how to start and message the agent.", f"Which kind is {name}?",
                            *sorted(kinds)[:4]))
            continue
        command = str(kinds[kind].get("command") or kind)
        if which(command) is None:
            report.add("agent-clis", name, MISSING, f"{command} (kind {kind}) is not on the path",
                       step(f"{name} cannot start without {command}.", f"Install {command} now?", "Yes", "No"))
        else:
            report.add("agent-clis", name, PRESENT, f"{command} is on the path")


def _find_role(settings: Settings, role: str, default: str) -> str | None:
    """Return the agent with role, else, in a map with no role keys, the agent named default in any case."""
    with_role = [name for name, entry in settings.agents.items() if entry.get("role") == role]
    if with_role:
        return with_role[0]
    if any("role" in entry for entry in settings.agents.values()):
        return None
    return next((name for name in settings.agents if name.casefold() == default.casefold()), None)


def check_names(settings: Settings, report: Report) -> None:
    """Report a role outside the merged role list, and the captain."""
    roles = set(SHIPPED_ROLES) | set(settings.roles)
    for name, entry in settings.agents.items():
        if entry.get("lifetime") == "persistent" and "role" not in entry:
            report.add("names", f"role-{name}", MISSING, f"{name}: detected persistent agent needs a role",
                       step("A detected agent has no assigned fleet role.", f"Which role does {name} have?",
                            *SHIPPED_ROLES[:4]))
        if "role" in entry and entry["role"] not in roles:
            report.add("names", f"role-{name}", WRONG, f"{name}: role {entry['role']!r} is not in the role list",
                       step("Tools find the captain and the envoy by role.", f"Which role does {name} have?",
                            *SHIPPED_ROLES[:4]))
    captain = _find_role(settings, "captain", "captain")
    if captain is None:
        report.add("names", "captain", MISSING, "no agent has role captain, or is named captain",
                   step("Unique names make agents easy to tell apart, and more fun to work with; the captain "
                        "dispatches the work.", "What should the captain be called?", "captain", "Another name"))
    else:
        report.add("names", "captain", PRESENT, f"captain is {captain}")


def check_daemon(system: str, run: units.Runner, fleet: str | None, report: Report) -> None:
    """Report the fleet monitor unit with read-only scheduler queries; nothing starts or enables it."""
    if not fleet:
        report.add("daemon", "fleet-monitor", MISSING, "no fleet name, so the unit cannot be found",
                   step("The unit name holds the fleet name.", "What is the fleet called?", "Rerun with --fleet NAME",
                        "Set FLEET_MONITOR_FLEET"))
        return
    state = units.daemon_state(system, run, fleet)
    if system not in ("Linux", "Darwin"):
        report.add("daemon", "fleet-monitor", INFO, state.detail)
        return
    install = step("The fleet monitor wakes the captain and watches for hangs.",
                   "Install and enable the unit from the skill's templates?",
                   "Yes, follow references/fleet-monitor-setup.md", "No, not now")
    if not state.enabled:
        report.add("daemon", "fleet-monitor", MISSING, f"not installed or not enabled: {state.detail}", install)
    elif not state.running:
        report.add("daemon", "fleet-monitor", WRONG, f"not running: {state.detail}", install)
    else:
        report.add("daemon", "fleet-monitor", PRESENT, state.detail)


def check_envoy(settings: Settings, report: Report) -> None:
    """Report the envoy, or the user's recorded decline."""
    envoy = _find_role(settings, "envoy", "Envoy")
    if envoy is not None:
        report.add("envoy", "envoy-agent", PRESENT, f"envoy is {envoy}")
    elif settings.setup.get("envoy") == "declined":
        report.add("envoy", "envoy-agent", PRESENT, "declined (setup.envoy: declined)")
    else:
        report.add("envoy", "envoy-agent", MISSING, "no agent has role envoy, or is named Envoy",
                   step("An envoy gives the user one clean thread to direct the fleet.",
                        "Do you want an envoy agent?", "Yes, add an envoy", "No, not now"))

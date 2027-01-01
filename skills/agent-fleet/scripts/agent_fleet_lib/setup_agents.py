"""The agent areas of the fleet setup check: herdr, agent command line tools, names, daemon, and envoy.

Spec: docs/specs/fleet-setup-check.md (Areas items 1 to 3, 11, and 13).
"""

from __future__ import annotations

import io
from collections.abc import Callable, Collection, Mapping
from pathlib import Path

from fleet_config import unique_named

from . import captain_spaces, detected_agents, fleet_config, lifetimes, units
from .errors import FleetError
from .herdr import Herdr, Runner, workspace_of
from .kinds import load_kinds
from .paths import find_config_dir, user_home
from .policy import PolicyStore
from .setup_config import Settings
from .setup_report import INFO, MISSING, PRESENT, WRONG, Report, step

Which = Callable[[str], "str | None"]


def check_herdr(run: Runner, which: Which, settings: Settings, report: Report,
                *, env: Mapping[str, str] | None = None, dry_run: bool = False, workers: Collection[str] = (),
                worker_labels: Collection[str] = ()) -> None:
    """Report herdr on the path, `herdr agent list` answering, and each live seat not in the agents map.

    workers and worker_labels hold the captains' worker workspace IDs and labels, which join the resolved fleet
    workspaces in the seat scope; a label herdr does not list adds no workspace.
    """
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
    scope = set(workers) - {""}
    if worker_labels:
        try:
            found, missing = fleet_config.resolve_labels(sorted(worker_labels), Herdr(run).workspaces())
        except FleetError as error:
            found, missing = {}, []
            report.notes.append(f"Note: herdr workspace list unreadable: {error}")
        report.notes.extend(f"Note: herdr workspace {label} not found" for label in missing)
        scope |= set(found)
    if settings.paths is not None:
        herdr = Herdr(run)
        notes = io.StringIO()
        workspaces = detected_agents.fleet_workspaces(settings.paths, env=env or {}, fleet=settings.fleet,
                                                      herdr=herdr, notes=notes)
        settings.paths = detected_agents.register_in(settings.paths, seats, workspaces, notes, dry_run=dry_run)
        settings.agents = dict(settings.paths.entries)
        report.notes.extend(notes.getvalue().splitlines())
        scope |= set(workspaces)
    _report_seats(seats, settings, scope, report)


def captain_workers(env: Mapping[str, str], fleet: str | None, work_root: Path) -> tuple[set[str], set[str]]:
    """Return the worker workspace IDs and labels of each policy captain whose work_area is the work root.

    Both are empty when the policy is unreadable.
    """
    if not fleet:
        return set(), set()
    try:
        captains = PolicyStore(find_config_dir(env, user_home(env), fleet)).load_valid()["captains"]
    except FleetError:
        return set(), set()
    own = [captain for captain in captains if Path(captain["work_area"]).resolve() == work_root.resolve()]
    return ({space for captain in own for space in captain_spaces.listed(captain, "worker_workspace_id")},
            {label for captain in own for label in captain_spaces.listed(captain, "worker_workspace_label")})


def _report_seats(seats: list[dict], settings: Settings, scope: set[str], report: Report) -> None:
    """List unregistered seats in the fleet's workspaces and count the rest; unscoped, ask which is the fleet's."""
    known = {name.casefold() for name in settings.agents}
    unknown = sorted((seat for seat in seats if seat.get("name") and str(seat["name"]).casefold() not in known),
                     key=lambda seat: (workspace_of(seat), str(seat["name"])))
    listed = [seat for seat in unknown if not scope or workspace_of(seat) in scope]
    fleet = (settings.fleet or "unknown") if scope else "unresolved"
    for seat in listed:
        _report_seat(seat, settings, fleet, report)
    others = [seat for seat in unknown if seat not in listed]
    if others:
        spaces = ", ".join(sorted({workspace_of(seat) for seat in others}))
        report.add("herdr", "other-workspaces", INFO,
                   f"{len(others)} seats in other workspaces ({spaces}) are not this fleet's")
    if unknown and not scope:
        report.add("herdr", "fleet-workspace", MISSING, "no herdr workspace is resolved as this fleet's",
                   step("Several fleets can share one herdr server; the fleet's workspace is found by its label, "
                        "so the check cannot tell which seats are this fleet's.",
                        "Which workspace is this fleet's? Setup labels it with the fleet name.",
                        *_workspace_options(unknown)))


def _report_seat(seat: dict, settings: Settings, fleet: str, report: Report) -> None:
    """Add the info item of one unregistered seat to the herdr and agent-homes areas."""
    name = str(seat["name"])
    kind = str(seat.get("agent") or (seat.get("agent_session") or {}).get("agent") or "")
    lifetime = "ephemeral" if lifetimes.ephemeral_seat(settings.agents, name, kind) else "unconfigured persistent"
    detail = f"{lifetime} seat {name}: pane {seat.get('pane_id', '?')}, workspace {workspace_of(seat)}, fleet {fleet}"
    for area in ("herdr", "agent-homes"):
        report.add(area, f"seat-{name}", INFO, detail)


def _workspace_options(seats: list[dict]) -> list[str]:
    """Return one option per workspace naming its seats, then none of them."""
    names: dict[str, list[str]] = {}
    for seat in seats:
        names.setdefault(workspace_of(seat), []).append(str(seat["name"]))
    return [f"{space}: {', '.join(found)}" for space, found in names.items()] + ["None of these"]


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
    return unique_named(settings.agents, default, error=FleetError)


def _role_step(roles: dict, name: str, default: str = "builder") -> dict:
    """Offer every role with its purpose, then ask for the agent's own name."""
    options = [f"{role}: {spec['purpose']}" for role, spec in roles.items()]
    recommended = chr(ord("A") + list(roles).index(default)) if default in roles else "A"
    question = step("Unique names help you tell agents apart and make the fleet more fun to work with.",
                    f"Which role should the agent named {name} have?", *options, recommended=recommended)
    question.update(name_question="What should this agent be called? The name is your choice; "
                    f"{name} is only a suggestion.", suggested_name=name)
    return question


def check_names(settings: Settings, report: Report) -> None:
    """Report a role outside the merged role list, and the captain."""
    try:
        roles = fleet_config.load_roles(settings.roles, settings.paths.work_root if settings.paths else None)
    except fleet_config.FleetConfigError as error:
        report.add("names", "roles", WRONG, str(error))
        return
    for name, entry in settings.agents.items():
        fallback = not any("role" in item for item in settings.agents.values()) and name.casefold() in (
            "captain", "envoy")
        if "role" not in entry and not fallback:
            report.add("names", f"role-{name}", MISSING, f"{name}: persistent or on-call agent needs a role",
                       _role_step(roles, name))
        if "role" in entry and entry["role"] not in roles:
            report.add("names", f"role-{name}", WRONG, f"{name}: role {entry['role']!r} is not in the role list",
                       _role_step(roles, name))
    check_relays(settings, report)
    _check_captain(settings, roles, report)


def _check_captain(settings: Settings, roles: dict, report: Report) -> None:
    """Report the seat that fills the captain role: the captain, else an admiral acting as captain."""
    captain = _find_role(settings, "captain", "captain")
    admiral = next((name for name, entry in settings.agents.items() if entry.get("role") == "admiral"), None)
    if captain is not None:
        report.add("names", "captain", PRESENT, f"captain is {captain}")
    elif admiral is not None:
        report.add("names", "captain", PRESENT, f"no captain; admiral {admiral} acts as captain")
    else:
        report.add("names", "captain", MISSING,
                   "no agent has role captain or is named captain, and no agent has role admiral to act as captain",
                   _role_step(roles, "captain", "captain"))


STANDALONE_MONITOR = "a standalone captain needs no fleet monitor until it deploys a task force"


def check_relays(settings: Settings, report: Report) -> None:
    """Report the relays list, missing until setup records it (Trusted Relays and Routine Work)."""
    if settings.relays is None:
        report.add("names", "relays", MISSING, "no relays list is recorded",
                   step("A trusted relay may hand the captain routine work; anyone else is told to ask you.",
                        "Who besides you may hand the captain routine work?",
                        "Only me (record relays: [])",
                        "These agents, as name@fleet (record relays: [name@fleet, ...])"))
        return
    listed = ", ".join(settings.relays) or "none; only the owner"
    report.add("names", "relays", PRESENT, f"relays: {listed}")


def check_daemon(system: str, run: units.Runner, fleet: str | None, report: Report, standalone: bool = False, *,
                 declined: bool = False) -> None:
    """Report the fleet monitor unit with read-only scheduler queries; nothing starts or enables it.

    A standalone captain's unit is information only, since only a task force needs it.
    A declined monitor asks for nothing, so neither its unit nor its boot order is looked up.
    """
    if declined:
        report.add("daemon", "fleet-monitor", PRESENT, "declined (setup.fleet_monitor: declined)")
        return
    if not fleet and standalone:
        report.add("daemon", "fleet-monitor", INFO, f"no fleet name; {STANDALONE_MONITOR}")
        return
    if not fleet:
        report.add("daemon", "fleet-monitor", MISSING, "no fleet name, so the unit cannot be found",
                   step("The unit name holds the fleet name.", "What is the fleet called?", "Rerun with --fleet NAME",
                        "Set FLEET_MONITOR_FLEET"))
        return
    state = units.daemon_state(system, run, fleet)
    if system not in ("Linux", "Darwin") or (standalone and not (state.enabled and state.running)):
        report.add("daemon", "fleet-monitor", INFO, f"{state.detail}; {STANDALONE_MONITOR}" if standalone
                   else state.detail)
        return
    install = step("The fleet monitor wakes the captain and watches for hangs.",
                   "Install and enable the unit from the skill's templates?",
                   "Yes, follow references/fleet-monitor-setup.md", "No, not now",
                   "No, and stop asking (record setup.fleet_monitor: declined)")
    if not state.enabled:
        report.add("daemon", "fleet-monitor", MISSING, f"not installed or not enabled: {state.detail}", install)
    elif not state.running:
        report.add("daemon", "fleet-monitor", WRONG, f"not running: {state.detail}", install)
    else:
        report.add("daemon", "fleet-monitor", PRESENT, state.detail)
    check_boot_order(system, run, fleet, report)


def check_boot_order(system: str, run: units.Runner, fleet: str, report: Report) -> None:
    """Report an ordering cycle among the daemon and herdr user units, or that the check does not apply."""
    cycle = units.ordering_cycle(run, fleet) if system == "Linux" else None
    if cycle is None:
        report.add("daemon", "boot-order", INFO, f"not applicable: no systemd-analyze on {system}")
    elif cycle:
        report.add("daemon", "boot-order", WRONG,
                   f"ordering cycle among {', '.join(cycle)}: systemd drops one of them at boot; remove "
                   "After=default.target from herdr.service (see references/fleet-monitor-setup.md#boot-order)",
                   step("The fleet monitor or herdr may not start at boot while the cycle remains.",
                        "Remove After=default.target from herdr.service and run systemctl --user daemon-reload?",
                        "Yes, follow references/fleet-monitor-setup.md#boot-order", "No, not now"))
    else:
        report.add("daemon", "boot-order", PRESENT, "systemd-analyze --user verify reports no ordering cycle")


def check_envoy(settings: Settings, report: Report) -> None:
    """Report the envoy, or the user's recorded decline."""
    envoy = _find_role(settings, "envoy", "Envoy")
    if envoy is not None:
        report.add("envoy", "envoy-agent", PRESENT, f"envoy is {envoy}")
    elif settings.setup.get("envoy") == "declined":
        report.add("envoy", "envoy-agent", PRESENT, "declined (setup.envoy: declined)")
    elif settings.standalone:
        report.add("envoy", "envoy-agent", INFO, "no envoy; a standalone captain takes tasks directly")
    else:
        report.add("envoy", "envoy-agent", MISSING, "no agent has role envoy, or is named Envoy",
                   step("An envoy gives the user one clean thread to direct the fleet.",
                        "Do you want an envoy agent?", "Yes, add an envoy", "No, not now"))

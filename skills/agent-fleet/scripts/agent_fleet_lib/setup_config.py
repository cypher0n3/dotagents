"""The config area of the fleet setup check: which file is used, and what it holds.

Spec: docs/specs/fleet-setup-check.md (The Script, Areas item 4).
"""

from __future__ import annotations

import io
from collections.abc import Mapping
from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import TextIO

from . import cli_tolerance, fleet_config
from .errors import EXIT_USAGE, FleetError
from .names import NAME_PATTERN
from .setup_layout import FLEETS_NAME, ConfigPlaces, config_places, user_config_dir
from .setup_report import MISSING, PRESENT, WRONG, Report, step
from .yamlio import load_mapping, plain

AREA = "config"


class AmbiguousFleet(FleetError):
    """A fleets.yaml holds several fleets and none was named; a usage error."""

    exit_code = EXIT_USAGE


@dataclass
class Settings:
    """What the chosen configuration says about one fleet."""

    fleet: str | None
    agents: dict[str, dict] = field(default_factory=dict)
    roles: dict = field(default_factory=dict)
    setup: dict = field(default_factory=dict)
    kinds: dict = field(default_factory=dict)
    has_meta: bool = False
    paths: fleet_config.FleetConfig | None = None
    relays: list[str] | None = None

    @property
    def standalone(self) -> bool:
        """Return whether the agents map holds a captain and no other agent (Standalone Captain)."""
        return fleet_config.standalone_captain(self.agents) is not None


def _report_places(places: ConfigPlaces, report: Report) -> None:
    """Report two files in one place, a tracked file the per-user one hides, and files at old places."""
    for label, found in (("both-user-files", places.user), ("both-files", places.tracked)):
        if len(found) == 2:
            report.add(AREA, label, WRONG, f"{found[0]} and {found[1]} both exist; keep one",
                       step("A place holds fleet-config.yaml for one fleet or fleets.yaml for several, never both.",
                            "Which file should stay?", f"Keep {found[0].name}", f"Keep {found[1].name}"))
    if places.user and places.tracked:
        report.add(AREA, "tracked-ignored", WRONG,
                   f"{places.tracked[0]} is ignored because the per-user {places.user[0]} wins",
                   step("Two files with different contents confuse whoever edits the ignored one.",
                        "Which file should stay?", "Keep the per-user file and delete the tracked one",
                        "Keep the tracked file and delete the per-user one"))
    if places.old:
        report.add(AREA, "old-place", WRONG, "nothing reads " + ", ".join(map(str, places.old)),
                   step("The agents/ layout reads only the per-user folder and agents/.",
                        "Where should this configuration move?", "To the per-user folder",
                        "To agents/ in the work root"))


def _chosen(named: Path | None, places: ConfigPlaces) -> Path | None:
    """Return the named file, else the per-user file, else the tracked one."""
    return named or next(iter(places.user + places.tracked), None)


def _select_fleet(data: dict, path: Path, fleet: str | None, err: TextIO) -> tuple[dict, str | None]:
    """Return the fleets.yaml entry of fleet; one entry needs no name, several without one are ambiguous."""
    fleets = data.get("fleets")
    if not isinstance(fleets, dict):
        raise FleetError(f"{path}: fleets must be a mapping of fleet names")
    if fleet is None and len(fleets) == 1:
        fleet = next(iter(fleets))
        cli_tolerance.note_default(err, "--fleet", fleet)
    if fleet is None:
        raise AmbiguousFleet(f"{path} holds fleets {', '.join(sorted(fleets))}; pass --fleet NAME")
    if fleet not in fleets:
        raise FleetError(f"{path} holds no fleet {fleet}; it holds {', '.join(sorted(fleets))}")
    entry = fleets[fleet]
    return (entry if isinstance(entry, dict) else {}), fleet


def _is_safe(value: object) -> bool:
    """Return whether value, in lowercase, is a safe agent or lane name: never a path."""
    return isinstance(value, str) and NAME_PATTERN.fullmatch(value.lower()) is not None


def _safe_agents(agents: dict, path: Path, report: Report) -> dict:
    """Return the entries whose name and lane are safe names; report and drop the others."""
    unsafe = sorted(str(name) for name, entry in agents.items()
                    if not _is_safe(name) or ("lane" in entry and not _is_safe(entry["lane"])))
    if unsafe:
        report.add(AREA, "names", WRONG, f"{path}: unsafe agent name or lane for {', '.join(unsafe)}; names "
                                         "and lanes match [a-z][a-z0-9_-]{0,31} in any case",
                   step("Names become folder names, so they must never be paths.", "Rename these agents now?",
                        "Yes, show the change first", "No, not now"))
    return {name: entry for name, entry in agents.items() if str(name) not in unsafe}


def _settings(data: dict, path: Path, fleet: str | None, report: Report, project: Path) -> Settings:
    """Return the settings of data, reporting unknown keys, a bad agents map, and another fleet's name."""
    problems = []
    try:
        fleet_config.check_document(path, data, project)
    except fleet_config.FleetConfigError as error:
        problems.append(str(error))
    agents = data.get("agents") or {}
    if not isinstance(agents, dict) or not all(isinstance(entry, dict) for entry in agents.values()):
        problems.append("agents must map each agent name to a mapping")
        agents = {}
    if problems:
        report.add(AREA, "schema", WRONG, f"{path}: " + "; ".join(problems),
                   step("Tools refuse a configuration they cannot read.", "Fix the file now?",
                        "Yes, show the change first", "No, not now"))
    agents = _safe_agents(agents, path, report)
    named = data.get("fleet")
    if named and fleet and named != fleet:
        report.add(AREA, "fleet-name", WRONG, f"{path} names fleet {named}, not {fleet}",
                   step("A file for another fleet sets up the wrong agents.", "Which fleet is this?",
                        f"{fleet}: change the file", f"{named}: rerun with --fleet {named}"))

    def mapping(key: str) -> dict:
        value = data.get(key)
        return plain(value) if isinstance(value, dict) else {}
    return Settings(fleet or named or None, {str(k): plain(v) for k, v in agents.items()}, mapping("roles"),
                    mapping("setup"), mapping("kinds"), "meta" in data,
                    relays=[str(item) for item in data["relays"]] if isinstance(data.get("relays"), list) else None)


def _repair_names(path: Path, report: Report, dry_run: bool) -> bool:
    """Collect a refused safe repair and retain proposed changes as dry-run findings."""
    repairs = io.StringIO()
    try:
        fleet_config.repair_names(path, repairs, dry_run=dry_run)
    except fleet_config.FleetConfigError as error:
        report.add(AREA, "name-repair", WRONG, str(error),
                   step("Names must stay unique when @ becomes _.", "Resolve the name collision now?",
                        "Yes, choose distinct names", "No, not now"))
        return False
    notes = repairs.getvalue().splitlines()
    report.notes.extend(notes)
    if dry_run and notes:
        report.add(AREA, "name-repair", WRONG, "agent or fleet names need the repairs listed in notes",
                   step("A dry run never writes the replacement names.", "Apply these safe name repairs?",
                        "Rerun without --dry-run", "Keep the dry-run report"))
    return not dry_run


def check_config(env: Mapping[str, str], work_root: Path, *, named: Path | None, fleet: str | None, report: Report,
                 err: TextIO, dry_run: bool = False) -> Settings:
    """Report the config area and return the chosen file's settings; an unreadable file raises FleetError."""
    fleet_config.check_legacy(work_root)
    places = config_places(env, work_root)
    _report_places(places, report)
    path = _chosen(named, places)
    if path is None:
        report.add(AREA, "config-file", MISSING, "no fleet-config.yaml or fleets.yaml exists",
                   step("Every fleet tool reads its agents and settings from this file.",
                        "Where should the fleet configuration live?",
                        f"Per-user, in {user_config_dir(env)}", f"Tracked, in {work_root / 'agents'}"))
        return Settings(fleet)
    fleet_config.check_config_path(path)
    repaired = _repair_names(path, report, dry_run)
    if fleet is not None and repaired:
        fleet = fleet.replace("@", "_")
    data = load_mapping(path)
    if path.name == FLEETS_NAME:
        data, fleet = _select_fleet(data, path, fleet, err)
    report.add(AREA, "config-file", PRESENT, f"using {path}")
    settings = _settings(data, path, fleet, report, work_root)
    if not any(item["id"] == "schema" for item in report.items):
        defaults = fleet_config.FleetConfig(work_root)
        try:
            meta = fleet_config.meta.parse(path, data.get("meta"))
        except fleet_config.FleetConfigError as error:
            report.add(AREA, "meta", WRONG, str(error),
                       step("Tools refuse a meta block they cannot read.", "Fix the meta block now?",
                            "Yes, show the change first", "No, not now"))
            meta = None
        try:
            workspaces = fleet_config.workspace_labels(path, data.get("workspaces"))
        except fleet_config.FleetConfigError as error:
            report.add(AREA, "workspaces", WRONG, str(error),
                       step("Tools refuse a workspaces list they cannot read.", "Fix the workspaces list now?",
                            "Yes, show the change first", "No, not now"))
            workspaces = ()
        settings.paths = replace(defaults, root=data.get("root", defaults.root),
                                 agents_file=data.get("layout", {}).get("agents_file", defaults.agents_file),
                                 inbox=data.get("layout", {}).get("inbox", defaults.inbox), entries=settings.agents,
                                 project_path=path, fleet_name=fleet if path.name == FLEETS_NAME else None,
                                 fleet=data.get("fleet"), roles=settings.roles, setup=settings.setup,
                                 meta=meta, mail=data.get("mail") or {}, workspaces=workspaces)
        settings.paths.validate_layout(path)
        fleet_config.check_legacy(work_root, settings.paths.root)
    return settings

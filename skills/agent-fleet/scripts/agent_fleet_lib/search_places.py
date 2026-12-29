"""Where fleet_search.py looks: the files of each fleet in scope, found as the other fleet tools find them.

Spec: docs/specs/fleet-search.md.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, field
from pathlib import Path

from . import armada_policy, fleet_config
from .errors import FleetError
from .paths import config_dir, configured_fleets, user_home
from .policy import PolicyStore
from .workroot import config_for

USER_FLEET = "user"
# Set for the current fleet only; a search that names fleets must not read the caller's own files for them.
_OWN_FILES = ("AGENT_WORK_ROOT", "AGENT_FLEET_CONFIG", "FLEET_MONITOR_FLEET")


@dataclass(frozen=True)
class Place:
    """The files of one fleet, or of the user outside any fleet; a missing file is not an error."""

    fleet: str
    decisions: Path
    worklog: Path
    board: Path
    inboxes: dict[str, Path] = field(default_factory=dict)


@dataclass
class Scope:
    """The places to search, and the problems found while resolving them."""

    places: list[Place] = field(default_factory=list)
    problems: list[str] = field(default_factory=list)

    def add(self, place: Place, seen: set[Path], root: Path | None) -> None:
        """Add place unless the same work root is already in scope."""
        key = root.resolve() if root is not None else Path(USER_FLEET)
        if key not in seen:
            seen.add(key)
            self.places.append(place)


def _fleet_place(config: fleet_config.FleetConfig, fleet: str, todos: str) -> Place:
    """Return the place of a fleet from its configuration; todos is the policy's work.todos, relative to the root."""
    root = config.require_work_root()
    log_root = Path(config.work_log["root"]) if "root" in config.work_log else config.worklog_dir()
    names: dict[str, str] = {}
    for name in [*config.entries, *(name for name, _ in config.agents())]:
        names.setdefault(name.casefold(), name)
    return Place(fleet, config.data_dir() / "decisions.yaml", log_root,
                 root / todos if todos else config.data_dir() / "todos.yaml",
                 {name: config.planned_inbox_dir(name) for name in sorted(names.values(), key=str.casefold)})


def _user_place(env: Mapping[str, str], cwd: Path) -> Place:
    """Return the per-user files the other tools fall back to outside a fleet."""
    data = Path(env["XDG_DATA_HOME"]) if env.get("XDG_DATA_HOME", "").strip() else user_home(env) / ".local/share"
    return Place(USER_FLEET, Path(env.get("DECISION_LOG_FILE") or data / "decision-log" / "decisions.yaml"),
                 Path(env.get("WORK_LOG_ROOT") or data / "work-log"),
                 Path(env.get("TODOS_FILE") or cwd / "todos.yaml"))


def _own_name(env: Mapping[str, str], config: fleet_config.FleetConfig) -> str:
    """Return the current fleet's name: $FLEET_MONITOR_FLEET, the configuration's fleet key, else its folder name."""
    return env.get("FLEET_MONITOR_FLEET") or config.fleet or config.require_work_root().name


def _todos_setting(env: Mapping[str, str], fleet: str, work_root: Path, scope: Scope) -> str:
    """Return work.todos of the fleet's policy for the captain working at work_root, or "" when it says none."""
    try:
        directory = config_dir(env, user_home(env), fleet)
        store = PolicyStore(directory)
        if not store.exists():
            return ""
        policy = store.load_valid()
    except FleetError as error:
        scope.problems.append(f"fleet {fleet}: policy unusable, using the default board: {error}")
        return ""
    if not any(Path(captain["work_area"]).resolve() == work_root.resolve() for captain in policy["captains"]):
        return ""
    return str(policy["work"].get("todos") or "")


def _own_place(env: Mapping[str, str], cwd: Path, config_flag: str | None, scope: Scope) -> tuple[Place, Path | None]:
    """Return the current fleet's place and its work root, or the per-user place outside a fleet."""
    config = config_for(env, cwd, config_flag)
    if config.work_root is None:
        return _user_place(env, cwd), None
    fleet = _own_name(env, config)
    return _fleet_place(config, fleet, _todos_setting(env, fleet, config.work_root, scope)), config.work_root


def _named_places(env: Mapping[str, str], names: list[str], scope: Scope, seen: set[Path], *,
                  explicit: bool) -> None:
    """Add the places of the named fleets, one for each work area of the fleet's captains.

    A fleet with no work area has no files; a fleet the caller named says so, one found by --all-fleets does not.
    """
    clean = {key: value for key, value in env.items() if key not in _OWN_FILES}
    for name in names:
        try:
            policy = PolicyStore(config_dir(env, user_home(env), name)).load_valid()
            areas = [Path(captain["work_area"]) for captain in armada_policy.captains(policy)]
            if not areas and explicit:
                scope.problems.append(f"fleet {name}: its policy names no captain work area, so it has no files")
            for area in areas:
                config = config_for(clean, area, work_root=area)
                scope.add(_fleet_place(config, name, str(policy["work"].get("todos") or "")),
                          seen, config.require_work_root())
        except (FleetError, fleet_config.FleetConfigError) as error:
            scope.problems.append(f"fleet {name}: {error}")


def resolve(env: Mapping[str, str], cwd: Path, *, config_flag: str | None, fleets: list[str],
            all_fleets: bool) -> Scope:
    """Return the places to search: the current fleet, else the named fleets, or every fleet on the host.

    A named fleet is one with a policy on this host, or the current fleet. Outside a fleet, with no fleet named,
    the places are the per-user files.
    """
    scope, seen = Scope(), set()
    known = [name for name, _ in configured_fleets(env, user_home(env))]
    search_own = all_fleets or not fleets
    try:
        own, root = _own_place(env, cwd, config_flag, scope)
    except (FleetError, fleet_config.FleetConfigError):
        if search_own:
            raise
        own, root = None, None
    named = list(known) if all_fleets else []
    if search_own:
        scope.add(own, seen, root)
    for name in [] if search_own else fleets:
        if own is not None and root is not None and name == own.fleet:
            scope.add(own, seen, root)
        elif name in known:
            named.append(name)
        else:
            raise FleetError(f"no fleet named {name!r}; known fleets: {', '.join(known) or 'none'}")
    _named_places(env, named, scope, seen, explicit=not all_fleets)
    return scope

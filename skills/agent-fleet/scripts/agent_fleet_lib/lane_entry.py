"""Turn one agent into a peer of a lane, or rename an agent (spec: docs/specs/agent-fleet.md, Turning an Agent Into
a Lane; docs/specs/fleet-config.md, Renaming an Agent).

Every check runs before the first change. The folder moves by one rename, so the inbox, its read/ history, and its
.gitignore arrive whole. The map, board, and hang watch list are each changed only through their own locked writers.
"""

from __future__ import annotations

import copy
import re
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path

from fleet_config import unique_named

from . import agent_live, board, fleet_config, kinds, locked_file, session_move
from .errors import FleetError
from .herdr import Seat
from .paths import config_dir
from .policy import PolicyStore, board_path, set_key
from .watchlist import WatchEdit, edit_watch, entry_key, load_watch
from .tools import BOARD
from .yamlio import load_mapping, write_checked

_TRAILING_DIGITS = re.compile(r"\d+$")


@dataclass
class Api:
    """Entry-file operations owned by fleet_agents, so this module never writes the map itself."""

    loaded: Callable
    find: Callable
    write: Callable
    append: Callable
    emit: Callable


@dataclass
class Plan:
    """What the conversion will do, worked out before anything changes."""

    source: str
    old: str
    peer: str
    lane: str
    homes: tuple[Path, Path]
    new_peers: list[str]
    files: tuple[Path, Path]
    steps: list[str] = field(default_factory=list)
    captains: list[str] = field(default_factory=list)
    policy: list[tuple[str, str | None]] = field(default_factory=list)
    watch_lists: bool = False

    @property
    def renamed(self) -> bool:
        """Whether references to the old name move to the peer name."""
        return self.old.casefold() != self.peer.casefold()

    def has(self, prefix: str) -> bool:
        """Return whether the plan holds a step of this kind."""
        return any(step.startswith(prefix) for step in self.steps)


def run(io, args, fleet: str, api: Api) -> None:
    """Plan and check the conversion, then carry it out unless --dry-run."""
    if args.add < 0:
        raise FleetError("--add must be 0 or more")
    config, _path, document = api.loaded(io)
    plan = _plan(io, args, fleet, api, (config, document))
    _check_running(io, config, plan)
    shared = config.root_dir() / f"+{plan.lane}" / "AGENTS.md"
    if not shared.is_file():
        print(f"Note: shared instructions for lane {plan.lane} go in {shared}", file=io.err)
    if not args.dry_run:
        _carry_out(io, fleet, api, plan)
    api.emit(io, {"agent": plan.old, "lane": plan.lane, "peer": plan.peer, "dry_run": bool(args.dry_run),
                  "steps": plan.steps})


def _plan(io, args, fleet: str, api: Api, loaded: tuple) -> Plan:
    config, document = loaded
    entries = document.get("agents") or {}
    lane = _require_name("lane", args.lane)
    source = unique_named(entries, args.source, error=FleetError)
    peer = args.peer or source or args.source
    _require_name("peer", peer)
    fleet_config.names.require_agent_name(peer)
    if source is None:
        source = api.find(entries, peer)
        if str(entries[source].get("lane", "")).casefold() != lane:
            api.find(entries, args.source)
    elif source.casefold() == peer.casefold():
        peer = source
    _check_names(entries, source, peer, lane)
    plan = Plan(source=source, old=args.source if source.casefold() != args.source.casefold() else source,
                peer=peer, lane=lane, homes=(config.home(source), config.root_dir() / f"+{lane}" / peer.lower()),
                new_peers=_new_peers(entries, source, peer, lane, args.add),
                files=(_board_path(io, fleet, config), _watch_path(io, fleet)))
    _plan_move(config, plan)
    _plan_map(io, fleet, api, plan, entries)
    _plan_board(plan)
    _plan_watch(plan)
    return plan


def _require_name(label: str, name: str) -> str:
    name = fleet_config.names.tidy_name(name)
    try:
        fleet_config.names.require_name(name)
    except fleet_config.FleetConfigError as error:
        raise FleetError(f"{label} {error}") from error
    return name.lower()


def _check_names(entries: dict, source: str, peer: str, lane: str) -> None:
    agent = unique_named(entries, lane, error=FleetError)
    if agent is not None or lane == peer.casefold():
        raise FleetError(f"lane {lane!r} equals agent name {agent or peer!r}; a lane may not share an agent's name")
    holder = unique_named(entries, peer, error=FleetError)
    if holder is not None and holder != source:
        raise FleetError(f"peer name {peer!r} is already the agent {holder!r}")


def _new_peers(entries: dict, source: str, peer: str, lane: str, wanted: int) -> list[str]:
    members = [name for name, entry in entries.items()
               if name != source and str(entry.get("lane", "")).casefold() == lane]
    taken = {name.casefold() for name in entries} | {peer.casefold(), lane}
    base = _TRAILING_DIGITS.sub("", peer) or peer
    names: list[str] = []
    number = 1
    while len(members) + len(names) < wanted:
        name = f"{base}{number}"
        number += 1
        if name.casefold() not in taken:
            _require_name("new peer", name)
            names.append(name)
    return names


def _plan_move(config, plan: Plan) -> None:
    old_home, new_home = plan.homes
    if old_home == new_home or not old_home.is_dir():
        return
    if new_home.exists():
        raise FleetError(f"{new_home} already exists beside {old_home}; move one of them by hand")
    root = config.require_work_root()
    plan.steps.append(f"move {old_home.relative_to(root)} to {new_home.relative_to(root)}")


def _plan_map(io, fleet: str, api: Api, plan: Plan, entries: dict) -> None:
    """Record the map steps, and validate the changed map now; the converted entry's lane is checked by hand,
    because its folder has not moved yet."""
    entry = entries[plan.source]
    if plan.source != plan.peer:
        plan.steps.append(f"map: rename {plan.source} to {plan.peer}")
        plan.steps.extend(f"map: {name} captain {plan.source} to {plan.peer}" for name, other in entries.items()
                          if str(other.get("captain", "")).casefold() == plan.source.casefold())
    if str(entry.get("lane", "")).casefold() != plan.lane:
        plan.steps.append(f"map: set {plan.peer} lane {plan.lane}")
    plan.steps.extend(f"map: add peer {name} with its home and inbox" for name in plan.new_peers)
    _check_lane_shares(entries, plan)
    api.write(io, fleet, _map_change(plan, keep_lane=False), dry_run=True)


def _check_lane_shares(entries: dict, plan: Plan) -> None:
    entry = entries[plan.source]
    for name, other in entries.items():
        if name == plan.source or str(other.get("lane", "")).casefold() != plan.lane:
            continue
        if str(other.get("captain", "")).casefold() != str(entry.get("captain", "")).casefold():
            raise FleetError(f"lane {plan.lane!r}: {plan.source} names captain {entry.get('captain')}, "
                             f"but peer {name} names {other.get('captain')}; peers must share a captain")
        if other.get("role") != entry.get("role"):
            raise FleetError(f"lane {plan.lane!r}: {plan.source} has role {entry.get('role')}, "
                             f"but peer {name} has {other.get('role')}; peers must share a role")


def _map_change(plan: Plan, *, keep_lane: bool = True) -> Callable[[dict], tuple[object, object]]:
    """Return the change the map writer applies; idempotent, so a repeat changes nothing."""

    def change(entries: dict) -> tuple[object, object]:
        key = unique_named(entries, plan.source, error=FleetError) or plan.peer
        if key != plan.peer:
            entries[plan.peer] = entries.pop(key)
            for other in entries.values():
                if str(other.get("captain", "")).casefold() == key.casefold():
                    other["captain"] = plan.peer
        entry = entries[plan.peer]
        if keep_lane:
            entry["lane"] = plan.lane
        else:
            entry.pop("lane", None)
        for name in plan.new_peers:
            entries[name] = {**copy.deepcopy(dict(entry)), "lane": plan.lane}
        return plan.source, plan.peer

    return change


def _board_path(io, fleet: str, config) -> Path:
    store = PolicyStore(config_dir(io.env, io.home, fleet))
    return board_path(store.load_valid(), config) if store.exists() else config.data_dir() / "todos.yaml"


def _watch_path(io, fleet: str) -> Path:
    return PolicyStore(config_dir(io.env, io.home, fleet)).hang_watch_path()


def _plan_board(plan: Plan) -> None:
    path = plan.files[0]
    if not plan.renamed or not path.is_file():
        return
    for task in _open_tasks(load_mapping(path).get("todos")):
        _plan_task(plan, task)


def _plan_task(plan: Plan, task: dict) -> None:
    folded = plan.old.casefold()
    claimed = str(task.get("claimed_by") or "").casefold() == folded
    if claimed and board.status(task) == "in_progress":
        raise FleetError(f"task {task.get('id')} is in_progress and claimed by {plan.old}; its captain releases the "
                         f"claim by setting it to pending before {plan.old} is renamed")
    if board.assignee_name(task).casefold() == folded:
        plan.steps.append(f"board: {task.get('id')} assignee {plan.old} to {plan.peer}")
    if claimed:
        plan.steps.append(f"board: {task.get('id')} claimed_by {plan.old} to {plan.peer}")


def _open_tasks(tasks: object) -> list[dict]:
    found = []
    for task in tasks if isinstance(tasks, list) else []:
        if isinstance(task, dict):
            if board.is_open(task):
                found.append(task)
            found.extend(_open_tasks(task.get("subtasks")))
    return found


def _plan_watch(plan: Plan) -> None:
    if not plan.renamed:
        return
    for captain, names in load_watch(plan.files[1]).items():
        if any(entry_key(name) == plan.old.casefold() for name in names):
            plan.captains.append(captain)
            plan.steps.append(f"watch: {captain} {plan.old} to {plan.peer}")


def live_seats(io, kinds_map: dict, subject: str, *, name: str | None = None) -> list[Seat]:
    """Return the live seats, all or those named name; a failed read never passes for a stopped subject."""
    try:
        return agent_live.seats(io, kinds_map, name=name)
    except FleetError as error:
        raise FleetError(f"cannot confirm {subject} is stopped: {error}") from error


def _check_running(io, config, plan: Plan) -> None:
    live = live_seats(io, kinds.load_kinds(config.kinds), plan.source, name=plan.source)
    if live:
        raise FleetError(f"{plan.source} is running in pane {live[0].pane}; stop it first with "
                         f"fleet_agents.py agent stop {plan.source}")


def _carry_out(io, fleet: str, api: Api, plan: Plan) -> None:
    old_home, new_home = plan.homes
    moved = plan.has("move ")
    old_inbox = api.loaded(io)[0].inbox_dir(plan.source)
    made_lane = moved and not new_home.parent.exists()
    if moved:
        new_home.parent.mkdir(exist_ok=True)
        old_home.rename(new_home)
        api.append(io, fleet, f"agents lane {plan.source} moved {old_home} to {new_home}")
    try:
        if plan.has("map: "):
            api.write(io, fleet, _map_change(plan), written=lambda _old, _new: api.append(
                io, fleet, f"agents lane {plan.source} map peer={plan.peer} lane={plan.lane} "
                           f"added={','.join(plan.new_peers) or 'none'}"))
    except BaseException:
        if moved:
            new_home.rename(old_home)
        if made_lane:
            new_home.parent.rmdir()
        raise
    _finish_inboxes(io, api, plan, old_inbox)
    _rewrite_board(io, fleet, api, plan)
    _rewrite_watch(io, fleet, api, plan)


def _finish_inboxes(io, api: Api, plan: Plan, old_inbox: Path) -> None:
    """Move an inbox configured outside the home, then complete every peer's home and inbox."""
    config = api.loaded(io)[0]
    new_inbox = config.inbox_dir(plan.peer)
    if old_inbox != new_inbox and old_inbox.is_dir() and not old_inbox.is_relative_to(plan.homes[0]):
        if new_inbox.exists():
            raise FleetError(f"cannot move inbox {old_inbox}: {new_inbox} already exists")
        new_inbox.parent.mkdir(parents=True, exist_ok=True)
        old_inbox.rename(new_inbox)
    for name in (plan.peer, *plan.new_peers):
        config.ensure_inbox(name, io.err, create_home=True)


def _rewrite_board(io, fleet: str, api: Api, plan: Plan) -> None:
    if not plan.has("board: "):
        return
    path = plan.files[0]
    with locked_file.locked(path):
        data = load_mapping(path)
        for task in _open_tasks(data.get("todos")):
            _rename_in_task(task, plan)
        write_checked(path, data, BOARD)
    api.append(io, fleet, f"agents lane {plan.source} board {plan.old} to {plan.peer}")


def _rename_in_task(task: dict, plan: Plan) -> None:
    folded = plan.old.casefold()
    who = task.get("assignee")
    if isinstance(who, str) and who.casefold() == folded:
        task["assignee"] = plan.peer
    elif isinstance(who, dict):
        for key in ("agent_type", "name"):
            if str(who.get(key) or "").casefold() == folded:
                who[key] = plan.peer
    if str(task.get("claimed_by") or "").casefold() == folded:
        task["claimed_by"] = plan.peer


def _rewrite_watch(io, fleet: str, api: Api, plan: Plan) -> None:
    """Add the peer before removing the old name, so a failed edit never drops the agent from the list."""
    now = datetime.fromtimestamp(io.now(), timezone.utc)
    for captain in plan.captains:
        edit_watch(plan.files[1], WatchEdit("add", captain, plan.peer, now))
        edit_watch(plan.files[1], WatchEdit("remove", captain, plan.old, now))
        api.append(io, fleet, f"agents lane {plan.source} watch {captain} {plan.old} to {plan.peer}")


# Each policy holder of an agent name, as (where, name key, inbox key); a list holder's where ends in a dot.
_POLICY_NAMES = (("captains.", "name", "inbox"), ("captains.", "quartermaster", "quartermaster_inbox"),
                 ("captains.", "admiral", "admiral_inbox"), ("quartermaster", "name", "inbox"),
                 ("admiral", "name", "inbox"))


def rename(io, args, fleet: str, api: Api) -> None:
    """Plan and check a rename of one agent, then carry it out unless --dry-run (R-FLEET-210, R-FLEET-211)."""
    config, _path, document = api.loaded(io)
    plan = _rename_plan(io, args, fleet, api, (config, document))
    _check_running(io, config, plan)
    if not args.dry_run:
        _carry_out_rename(io, fleet, api, plan)
    entry = (document.get("agents") or {})[plan.source]
    shown = {"agent": plan.source, "new_name": plan.peer, "dry_run": bool(args.dry_run), "steps": plan.steps,
             "relaunch": f"fleet_agents.py agent launch {plan.peer}"}
    note = _sessions_note(io, config, str(entry.get("kind", "")), plan.homes)
    api.emit(io, {**shown, **({"sessions": note} if note else {})})


def _rename_plan(io, args, fleet: str, api: Api, loaded: tuple) -> Plan:
    config, document = loaded
    entries = document.get("agents") or {}
    source = api.find(entries, args.old)
    new = args.new
    try:
        fleet_config.names.require_name(new.lower())
        fleet_config.names.require_agent_name(new)
    except fleet_config.FleetConfigError as error:
        raise FleetError(f"new name {error}") from error
    holder = unique_named(entries, new, error=FleetError)
    if holder is not None and holder != source:
        raise FleetError(f"new name {new!r} is already the agent {holder!r}")
    if any(str(entry.get("lane", "")).casefold() == new.casefold() for entry in entries.values()):
        raise FleetError(f"new name {new!r} equals a lane name; a lane may not share an agent's name")
    lane = str(entries[source].get("lane", "")).lower()
    new_home = config.root_dir() / f"+{lane}" / new.lower() if lane else config.planned_home(new)
    plan = Plan(source=source, old=source, peer=new, lane=lane, homes=(config.home(source), new_home),
                new_peers=[], files=(_board_path(io, fleet, config), _watch_path(io, fleet)))
    _plan_move(config, plan)
    if source != new:
        plan.steps.append(f"map: rename {source} to {new}")
        plan.steps.extend(f"map: {name} captain {source} to {new}" for name, other in entries.items()
                          if str(other.get("captain", "")).casefold() == source.casefold())
    api.write(io, fleet, _rename_change(plan), dry_run=True)
    _plan_policy(io, fleet, plan)
    _plan_board(plan)
    _plan_watch(plan)
    _plan_watch_lists(plan)
    return plan


def _rename_change(plan: Plan) -> Callable[[dict], tuple[object, object]]:
    """Return the map change for a rename; idempotent, so a repeat changes nothing."""

    def change(entries: dict) -> tuple[object, object]:
        key = unique_named(entries, plan.source, error=FleetError) or plan.peer
        if key != plan.peer:
            entries[plan.peer] = entries.pop(key)
            for other in entries.values():
                if str(other.get("captain", "")).casefold() == key.casefold():
                    other["captain"] = plan.peer
        return plan.source, plan.peer

    return change


def _policy_holders(policy: dict) -> list[tuple[str, dict, str, str]]:
    """Return (dotted prefix, holder, name key, inbox key) for each policy place that may name an agent."""
    found = []
    for where, name_key, inbox_key in _POLICY_NAMES:
        if where.endswith("."):
            items = policy.get(where[:-1]) or []
            found.extend((f"{where}{index}.", item, name_key, inbox_key) for index, item in enumerate(items))
        elif isinstance(policy.get(where), dict):
            found.append((f"{where}.", policy[where], name_key, inbox_key))
    return found


def _plan_policy(io, fleet: str, plan: Plan) -> None:
    """Record each policy key that names the agent, with the inbox key beside it."""
    store = PolicyStore(config_dir(io.env, io.home, fleet))
    if plan.source == plan.peer or not store.exists():
        return
    policy = store.load_valid()
    folded = plan.source.casefold()
    for prefix, holder, name_key, inbox_key in _policy_holders(policy):
        if str(holder.get(name_key) or "").casefold() == folded:
            plan.policy.append((f"{prefix}{name_key}", f"{prefix}{inbox_key}"))
    if str(policy.get("quartermaster_captain") or "").casefold() == folded:
        plan.policy.append(("quartermaster_captain", None))
    plan.steps.extend(f"policy: {key} {plan.source} to {plan.peer}" for key, _inbox in plan.policy)


def _plan_watch_lists(plan: Plan) -> None:
    if plan.renamed and any(captain.casefold() == plan.old.casefold() for captain in load_watch(plan.files[1])):
        plan.watch_lists = True
        plan.steps.append(f"watch: captain list {plan.old} to {plan.peer}")


def _carry_out_rename(io, fleet: str, api: Api, plan: Plan) -> None:
    old_home, new_home = plan.homes
    moved = plan.has("move ")
    old_inbox = api.loaded(io)[0].inbox_dir(plan.source)
    if moved:
        old_home.rename(new_home)
        api.append(io, fleet, f"agents rename {plan.source} moved {old_home} to {new_home}")
    try:
        if plan.has("map: "):
            api.write(io, fleet, _rename_change(plan), written=lambda _old, _new: api.append(
                io, fleet, f"agents rename {plan.source} map to {plan.peer}"))
    except BaseException:
        if moved:
            new_home.rename(old_home)
        raise
    _finish_inboxes(io, api, plan, old_inbox)
    _rewrite_policy(io, fleet, api, plan, old_inbox)
    _rewrite_board(io, fleet, api, plan)
    _rewrite_watch(io, fleet, api, plan)
    _rewrite_watch_lists(io, fleet, api, plan)


def _rewrite_policy(io, fleet: str, api: Api, plan: Plan, old_inbox: Path) -> None:
    """Set each planned policy key through the policy setter under its lock; an old inbox path follows the name."""
    if not plan.policy:
        return
    new_inbox = str(api.loaded(io)[0].inbox_dir(plan.peer))

    def change(policy: dict) -> None:
        for name_key, inbox_key in plan.policy:
            set_key(policy, name_key, plan.peer, io.env)
            inbox = _get(policy, inbox_key) if inbox_key else None
            if isinstance(inbox, str) and Path(inbox).resolve() == old_inbox.resolve():
                set_key(policy, inbox_key, new_inbox, io.env)

    PolicyStore(config_dir(io.env, io.home, fleet)).edit(change)
    api.append(io, fleet, f"agents rename {plan.source} policy {','.join(key for key, _ in plan.policy)}")


def _get(policy: dict, key: str) -> object:
    node: object = policy
    for part in key.split("."):
        node = node[int(part)] if isinstance(node, list) else node.get(part) if isinstance(node, dict) else None
    return node


def _rewrite_watch_lists(io, fleet: str, api: Api, plan: Plan) -> None:
    """Move a captain's own watch list to its new name, adding each entry before removing it."""
    if not plan.watch_lists:
        return
    now = datetime.fromtimestamp(io.now(), timezone.utc)
    watch = load_watch(plan.files[1])
    captain = next(name for name in watch if name.casefold() == plan.old.casefold())
    for name in watch[captain]:
        edit_watch(plan.files[1], WatchEdit("add", plan.peer, name, now))
        edit_watch(plan.files[1], WatchEdit("remove", captain, name, now))
    api.append(io, fleet, f"agents rename {plan.source} watch list {captain} to {plan.peer}")


def _sessions_note(io, config, kind: str, homes: tuple[Path, Path]) -> str:
    """Name where a start-folder kind keeps sessions and memory for the old and new homes; the tool writes none."""
    spec = _kind_spec(config, kind)
    if spec.get("session_scope") != session_move.START_FOLDER or homes[0] == homes[1]:
        return ""
    files = spec.get("session_files")
    if not files:
        return (f"{kind} files sessions by start folder in a place this tool cannot name; "
                f"sessions started in {homes[0]} stay filed there")
    old, new = (session_move.transcripts_folder(files, io.home, home) for home in homes)
    return (f"{kind} files sessions and memory by start folder: {old} holds them for the old home, and the new "
            f"home uses {new}; agent launch moves and copies nothing, so move or link {old} to {new} before "
            f"the launch to keep them")


def _kind_spec(config, kind: str) -> dict:
    merged = kinds.load_kinds(config.kinds)
    key = unique_named(merged, kind, error=FleetError)
    return merged[key] if key is not None else {}

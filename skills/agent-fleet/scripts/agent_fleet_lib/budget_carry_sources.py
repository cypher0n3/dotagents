"""Policy and running-seat snapshots for Fleet Budget: Event Log Rotation."""

from __future__ import annotations

from collections.abc import Mapping
from datetime import datetime
from pathlib import Path

from . import backends, board, budget, budget_history, notional_gate, quartermaster_role
from .errors import FleetError
from .paths import configured_fleets, find_config_dir
from .policy import PolicyStore, board_path
from .workroot import config_for


def policy_for(log: Path, env: Mapping[str, str], home: Path) -> dict:
    """Read the event log owner's policy, without repairing or creating it."""
    return PolicyStore(find_config_dir(env, home, log.parent.name)).load_valid()


def _tasks(policy: dict, env: Mapping[str, str]) -> list[dict]:
    paths = set()
    for captain in policy["captains"]:
        root = Path(captain["work_area"])
        config = config_for(env, root, work_root=root)
        paths.add(board_path(policy, config))
    return [task for path in sorted(paths) for task in board.load_board(path)]


def running(policy: dict, pools: set[str], env: Mapping[str, str], home: Path) -> dict[str, set[str]]:
    """Read every board sharing the resource holder; use the gate's one running-seat rule."""
    holder = quartermaster_role.resolve_role_holder(policy, env, home)
    found = {pool: set() for pool in pools}
    for _fleet, directory in configured_fleets(env, home):
        member = PolicyStore(directory).load_valid()
        member_holder = quartermaster_role.resolve_role_holder(member, env, home)
        if (member_holder or "").casefold() != (holder or "").casefold():
            continue
        tasks = _tasks(member, env)
        try:
            registry = backends.load_registry(backends.registry_path(member, env, home))
        except FleetError:
            registry = None
        for pool in pools:
            found[pool].update(notional_gate.running(
                tasks, pool, lambda seat, member=member, registry=registry:
                backends.agent_backend(env, member, seat, registry) is not None))
    return found


def meter_indices(lines: list[str], policy: dict, now: datetime) -> set[int]:
    """Retain stable-window history for every configured pool."""
    pools = {pool["name"]: pool for pool in budget.pools(policy)}
    for line in lines:
        words = line.split()
        if len(words) >= 3 and words[1] == "METER":
            pools.setdefault(words[2], {"name": words[2]})
    return set().union(*(budget_history.window_indices(lines, pool, now) for pool in pools.values()))

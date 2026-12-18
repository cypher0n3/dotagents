"""fleet-monitor-policy grant: the one writer of budget.grants, behind the quartermaster guard.

docs/specs/agent-fleet.md, Budget Allowance Policy, defines the entries, the commands, and the guard.
"""

from __future__ import annotations

import argparse
import re
from collections.abc import Callable, Mapping
from datetime import datetime, timedelta, timezone
from pathlib import Path

from . import admiral_role, budget, cli_tolerance, quartermaster_role, eventlog
from .errors import FleetError
from .herdr import Herdr, HerdrUnavailable
from .meter import STAMP, parse_stamp
from .policy import PolicyStore
from .yamlio import dump_yaml

_DURATION = re.compile(r"(\d+)([mhd])")
_UNITS = {"m": "minutes", "h": "hours", "d": "days"}


def add_arguments(grant: argparse.ArgumentParser) -> None:
    """Add the grant actions to the fleet-monitor-policy grant parser."""
    actions = grant.add_subparsers(dest="grant_command", required=True)
    actions.add_parser("list", help="Print the grants with their ids and whether each is expired")
    add = actions.add_parser("add", synonyms={"--expires": "--until", "--expiry": "--until"},
                             help="Grant AMOUNT percentage points of POOL until a time")
    add.add_argument("pool")
    add.add_argument("amount", type=int, help="Percentage points, 1 to 100")
    add.add_argument("--until", required=True, metavar="TIMESTAMP",
                     help="Expiry: a timestamp or a duration from now such as 24h")
    add.add_argument("--models", help="Comma-separated models that replace the pool's cheap_models")
    remove = actions.add_parser("remove", help="Remove one grant by id")
    remove.add_argument("id")


def parse_until(text: str, now: datetime) -> datetime | None:
    """Return the expiry text names, a timestamp or a whole-number duration from now, or None."""
    duration = _DURATION.fullmatch(text.strip())
    if duration:
        return now + timedelta(**{_UNITS[duration[2]]: int(duration[1])})
    moment = cli_tolerance.parse_timestamp(text)
    return moment.astimezone(timezone.utc) if moment else None


def add_error(policy: dict, args: argparse.Namespace, now: datetime) -> str | None:
    """Return the usage error of a grant add, or None."""
    if not 1 <= args.amount <= 100:
        return f"argument amount: {args.amount} must be 1 to 100"
    if not any(pool["name"] == args.pool for pool in budget.pools(policy)):
        return f"argument pool: unknown pool {args.pool!r}"
    until = parse_until(args.until, now)
    if until is None or until <= now:
        return f"argument --until: {args.until!r} must be a timestamp or duration in the future"
    return None


def quartermaster_name(policy: dict, env: Mapping[str, str] | None = None, home: Path | None = None) -> str | None:
    """Resolve the resource authority from the policy and optional host context."""
    if env is not None and home is not None:
        return quartermaster_role.resolve_role_holder(policy, env, home)
    return quartermaster_role.policy_quartermaster_name(policy) or admiral_role.name(policy)


def guard(policy: dict, pool: str, env: Mapping[str, str], herdr: Herdr, home: Path | None = None) -> dict:
    """Return granted_by for an allowed caller, or raise FleetError naming who decides budget."""
    pane = env.get("HERDR_PANE_ID") or ""
    if not pane:
        return {"role": "operator", "name": "operator", "pane": "outside herdr"}
    name = quartermaster_name(policy, env, home)
    refusal = FleetError(f"budget decisions belong to the quartermaster ({name or 'the operator'})")
    if name is None or budget.find_pool(policy, pool).get("money"):
        raise refusal
    try:
        seat_pane = quartermaster_role.named_pane(herdr, name)
    except HerdrUnavailable as error:
        raise refusal from error
    if seat_pane != pane:
        raise refusal
    return {"role": admiral_role.resource_role(policy, name), "name": name, "pane": pane}


def list_grants(policy: dict, now: datetime) -> str:
    """Return the grants as YAML, each with whether it is expired."""
    entries = [{**entry, "expired": parse_stamp(entry["until"]) <= now}
               for entry in (policy.get("budget") or {}).get("grants") or []]
    return dump_yaml(entries) if entries else "[]\n"


def add_grant(store: PolicyStore, args: argparse.Namespace, granted_by: dict, now: datetime) -> tuple[dict, str]:
    """Append one grant to the policy; return it and its GRANT-ADD event text."""
    until = parse_until(args.until, now)
    if until is None:
        raise FleetError(f"cannot read --until {args.until!r}")
    entry: dict = {"id": f"{args.pool}-{now:%Y%m%dT%H%M%SZ}", "pool": args.pool, "amount": args.amount,
                   "until": until.strftime(STAMP)}
    if args.models:
        entry["models"] = [model.strip() for model in args.models.split(",") if model.strip()]
    entry.update(granted_by=granted_by, granted_at=now.strftime(STAMP))
    store.edit(lambda policy: policy.setdefault("budget", {}).setdefault("grants", []).append(entry))
    return entry, f"GRANT-ADD {entry['id']} {entry['pool']} {entry['amount']} {entry['until']} by {granted_by['name']}"


def find_entry(policy: dict, grant_id: str) -> dict:
    """Return the grant with grant_id, or raise FleetError."""
    for entry in (policy.get("budget") or {}).get("grants") or []:
        if entry["id"] == grant_id:
            return entry
    raise FleetError(f"no grant {grant_id!r}; see: grant list")


def remove_grant(store: PolicyStore, grant_id: str, granted_by: dict) -> str:
    """Delete one grant from the policy; return its GRANT-REMOVE event text."""
    def change(policy: dict) -> None:
        grants = policy["budget"]["grants"]
        grants.remove(find_entry(policy, grant_id))
        if not grants:
            del policy["budget"]["grants"]
    store.edit(change)
    return f"GRANT-REMOVE {grant_id} by {granted_by['name']}"


def run(args: argparse.Namespace, store: PolicyStore, now: datetime,
        guard_for: Callable[[dict, str], dict], log: Path) -> str:
    """Run one grant command; a change is logged through the event log writer."""
    policy = store.load_valid()
    if args.grant_command == "list":
        return list_grants(policy, now)
    if args.grant_command == "add":
        entry, text = add_grant(store, args, guard_for(policy, args.pool), now)
        message = f"added grant {entry['id']} in {store.policy_path}\n"
    else:
        text = remove_grant(store, args.id, guard_for(policy, find_entry(policy, args.id)["pool"]))
        message = f"removed grant {args.id} in {store.policy_path}\n"
    eventlog.append(log, text, now.timestamp(), eventlog.limits(policy))
    return message

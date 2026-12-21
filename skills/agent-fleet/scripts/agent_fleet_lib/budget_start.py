"""Budget rules at seat start (Fleet Budget: Seat Start)."""

from __future__ import annotations

from datetime import datetime, timezone

from . import budget_context, budget_records, budget_seat_rules, eventlog, paths, quartermaster_role
from .budget_watch_recipients import matches_member
from .errors import FleetError
from .herdr import inside
from .policy import PolicyStore


def check(io, args, fleet: str, api) -> None:
    """Refuse a start that breaks a hold or allowed_models, unless the operator overrides it."""
    override = getattr(args, "budget_override", False)
    if override and inside(io.env):
        raise FleetError("--budget-override belongs to the operator outside herdr")
    store = PolicyStore(paths.config_dir(io.env, io.home, fleet))
    if not store.exists() or not quartermaster_role.resolve_role_holder(store.load_valid(), io.env, io.home):
        return
    context = budget_context.resolve(fleet, io.env, io.home)
    _config, _path, document = api.loaded(io)
    entries = api.entries(document)
    name = api.find(entries, args.name)
    broken = _broken(io, context, fleet, name, entries[name])
    if not broken:
        return
    if not override:
        raise FleetError("; ".join(reason for _, reason in broken) + "; the operator may use --budget-override")
    for pool, reason in broken:
        io.err.write(f"Warning: starting {name} anyway: {reason}\n")
        eventlog.append(context.log, f"BUDGET-OVERRIDE {fleet} {name} {pool} {reason}", io.now(),
                        eventlog.limits(context.policy))


def _broken(io, context: budget_context.Context, fleet: str, name: str, entry: dict) -> list[tuple[str, str]]:
    now = datetime.fromtimestamp(io.now(), timezone.utc).replace(microsecond=0)
    path = budget_records.state_directory(io.env, io.home) / "budget-records.yaml"
    records = budget_records.Store(path, io.err).load()
    model, effort = entry.get("model"), entry.get("effort")
    broken = []
    for pool in context.pools:
        if name.casefold() in {lead.casefold() for lead in pool.get("coordinators", [])}:
            continue
        if not any(matches_member(rule, name, entry["kind"]) for rule in pool.get("members", [])):
            continue
        holds = budget_seat_rules.scoped(records, now, "hold", pool=pool["name"], fleet=fleet, seat=name,
                                         model=model, effort=effort)
        if holds:
            broken.append((pool["name"], budget_seat_rules.hold_reason(holds[0])))
        refusal = budget_seat_rules.model_refusal(pool, model, effort)
        if refusal:
            broken.append((pool["name"], refusal))
    return broken

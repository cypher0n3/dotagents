"""Backend Capacity: Allocation at Seat Start, serialized launch and relaunch enforcement."""

from __future__ import annotations

from contextlib import nullcontext
from dataclasses import replace
from datetime import datetime, timezone

from . import (backend_allocation, backend_seats, backends, captain_spaces, eventlog, kinds, paths,
               quartermaster_role, tools, yamlio)
from .errors import FleetError
from .herdr import Herdr, HerdrUnavailable, inside, seats, subprocess_runner
from .lockfile import locked
from .policy import PolicyStore


def run(io, args, fleet: str, api, start):
    """Select and hold a backend place until launch or relaunch finishes, under one host lock."""
    override = getattr(args, "over_allocation", False)
    if override and inside(io.env):
        raise FleetError("--over-allocation belongs to the operator outside herdr")
    config, _path, document = api.loaded(io)
    entries = api.entries(document)
    name = api.find(entries, args.name)
    policy = _policy(io, fleet)
    registry = _registry(backends.registry_path(policy, io.env, io.home), entries[name], override)
    if not backend_allocation.candidates(entries[name], registry):
        return start(io)
    spec = api.kind(kinds.load_kinds(config.kinds), entries[name]["kind"]) or {}
    preview = args.dry_run or not spec.get("verified", False)
    lock = nullcontext() if preview else locked(backend_seats.record_path(io.env, io.home))
    with lock:
        holders = list((policy.get("backends") or {}).get("holders") or [fleet])
        checked = backend_allocation.checked(entries[name], registry, holders)
        live = listing(io.herdr_run, override=override or not checked)
        records = backend_seats.read(backend_seats.record_path(io.env, io.home), live)
        choice = select(io.env, io.home, policy, fleet, entries, name=name, registry=registry,
                        live=live, records=records, override=override,
                        rows=workspace_rows(io.herdr_run),
                        warn=lambda message: io.err.write(f"Warning: {message}\n"))
        result = start(replace(io, backend_choice=choice, allocation_override=override))
        if not preview and choice is not None:
            _record(io, policy, fleet, name, choice, records=records, override=override)
        return result


def _policy(io, fleet: str) -> dict:
    store = PolicyStore(paths.config_dir(io.env, io.home, fleet))
    return store.load_valid() if store.exists() else {}


def workspace_rows(runner) -> captain_spaces.Rows:
    """Return a reader of herdr's workspace list, which each call chain reads at most once."""
    return captain_spaces.Rows(Herdr(runner or subprocess_runner).workspaces)


def listing(runner, *, override: bool = False):
    """Read the live listing once; an override can preserve the record when it cannot be read."""
    try:
        return seats(Herdr(runner or subprocess_runner).agents(), kinds.load_kinds(None))
    except HerdrUnavailable as error:
        if override:
            return None
        raise FleetError(f"live herdr listing unreadable: {error}; operator may use --over-allocation") from error


def select(env, home, policy: dict, fleet: str, entries: dict, *, name: str, registry: list[dict],
           live, records: list[dict], override: bool = False, warn=None,
           rows: captain_spaces.Rows | None = None) -> str | None:
    """Use the one chooser and live counter for starts and the notional gate's local check.

    rows reads herdr's workspace list, so a captain's worker labels count; what does not resolve goes to warn.
    Without warn, an unreadable list raises, since nothing could say the counts are short.
    """
    holders = list((policy.get("backends") or {}).get("holders") or [fleet])
    try:
        counts = (backend_seats.counts(env, home, live, registry, records, warn=warn, rows=rows)
                  if live is not None else {})
    except FleetError as error:
        if warn is None or (backend_allocation.checked(entries[name], registry, holders) and not override):
            raise
        warn(f"live counts unknown, the chooser counts only this fleet's own seats: {error}")
        counts = {}
    assigned = backend_allocation.assignments(entries, registry, records, fleet)
    own_seats = [seat for seat in live or [] if seat.name.casefold() in {key.casefold() for key in entries}]
    own = counts.get(fleet, backend_allocation.count_live(own_seats, assigned))
    total: dict[str | None, int] = {}
    for found in [*counts.values(), *([] if fleet in counts else [own])]:
        for backend, count in found.items():
            total[backend] = total.get(backend, 0) + count
    present = any(seat.name.casefold() == name.casefold() for seat in live or [])
    current = assigned.get(name.casefold()) if present else None
    return backend_allocation.choose(entries[name], registry, holders, own, total,
                                     current=current, override=override)


def _registry(path, entry: dict, override: bool) -> list[dict]:
    """An unreadable registry refuses an explicit backend unless the operator overrides it."""
    try:
        return backends.load_registry(path)
    except FleetError as error:
        if not backend_allocation.names(entry) and not path.exists():
            return []
        if override and not backend_allocation.names(entry):
            return []
        if not override:
            raise FleetError(f"backend registry unreadable: {error}; operator may use --over-allocation") from error
        return [{"name": name, "type": "cloud", "lanes": 1, "status": "available"}
                for name in backend_allocation.names(entry)]


def _record(io, policy: dict, fleet: str, name: str, choice: str, *, records: list[dict], override: bool) -> None:
    """Persist the chosen backend and, for an override, append the resource holder's audit event."""
    rows = [row for row in records if (row["fleet"], row["agent"].casefold()) != (fleet, name.casefold())]
    rows.append({"fleet": fleet, "agent": name, "backend": choice,
                 "started_at": datetime.fromtimestamp(io.now(), timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")})
    yamlio.write_checked(backend_seats.record_path(io.env, io.home), {"seats": rows}, tools.FLEET_BACKENDS)
    if override:
        eventlog.append(_event_path(io, policy, fleet), f"OVER-ALLOCATION {fleet} {name} {choice}",
                        io.now(), eventlog.limits(policy or None))


def _event_path(io, policy: dict, fleet: str):
    holder = quartermaster_role.resolve_role_holder(policy, io.env, io.home) if policy else None
    candidates = []
    for candidate, directory in paths.configured_fleets(io.env, io.home):
        other = PolicyStore(directory).load_valid()
        if holder and quartermaster_role.resolve_role_holder(other, io.env, io.home) == holder:
            if any((other.get(role) or {}).get("name") == holder for role in ("quartermaster", "admiral")):
                candidates.append(candidate)
    if len(candidates) > 1:
        raise FleetError("quartermaster event log is ambiguous: " + ", ".join(candidates))
    return paths.state_dir(io.env, io.home, candidates[0] if candidates else fleet) / eventlog.EVENT_LOG

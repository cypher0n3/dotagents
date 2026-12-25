"""Budget validation (spec: Fleet Budget, Pools in Policy; Agent Fleet, Budget Allowance Policy)."""

from __future__ import annotations

import re
from datetime import date

from .errors import FleetError
from .kinds import load_kinds
from .names import NAME_PATTERN, is_safe_name

CLOCK = re.compile(r"([01]\d|2[0-3]):[0-5]\d")
ALLOWANCE_DEFAULTS = {"reserve_percent": 15, "reset_eve_hours": 0, "burn_check_minutes": 15}


def is_clock(value: object) -> bool:
    """Return whether value is an HH:MM wall-clock time."""
    return bool(CLOCK.fullmatch(str(value)))


def quiet_hours_errors(where: str, quiet: dict | None) -> list[str]:
    """Return one error per quiet-hours key whose value is not an HH:MM wall-clock time."""
    return [f"{where}.{key}: {value!r} must be HH:MM" for key, value in (quiet or {}).items() if not is_clock(value)]


def pools(policy: dict) -> list[dict]:
    """Return budget.pools, or an empty list."""
    return list((policy.get("budget") or {}).get("pools") or [])


def find_pool(policy: dict, name: str) -> dict:
    """Return the pool entry named name, or raise FleetError."""
    for pool in pools(policy):
        if pool["name"] == name:
            return pool
    raise FleetError(f"no budget pool named {name!r} in the policy")


def over_pace_percent(policy: dict) -> int:
    """Return budget.over_pace_percent of a validated policy."""
    return int(policy["budget"]["over_pace_percent"])


def default_meter_timeout(pool: dict) -> int:
    """Return the built-in meter_timeout_seconds of the one kind every member names, else 10 (spec: The Watch)."""
    named = {str(member.get("agent_kind", "")).lower() for member in pool.get("members", [])}
    if len(named) != 1 or "" in named:
        return 10
    return int(load_kinds(None).get(named.pop(), {}).get("meter_timeout_seconds", 10))


def meter_settings(pool: dict) -> tuple[list[str], int, int]:
    """Return the pool's meter argv, timeout_seconds (default from its members' kind), and max_age_seconds (1800)."""
    meter = pool["meter"]
    timeout = int(meter["timeout_seconds"]) if "timeout_seconds" in meter else default_meter_timeout(pool)
    return list(meter["command"]), timeout, int(meter.get("max_age_seconds", 1800))


def _model_key(entry: dict) -> tuple[str, str | None]:
    """Return what identifies a cheap_models entry: its model and its effort, if it names one."""
    return entry["model"], entry.get("effort")


def _raises(allowance: dict, override: dict) -> list[str]:
    """Return each override key that raises the allowance instead of lowering it."""
    base = {**ALLOWANCE_DEFAULTS, **allowance}
    raised = [key for key in ("reserve_percent", "burn_check_minutes")
              if key in override and override[key] < base[key]]
    if "reset_eve_hours" in override and override["reset_eve_hours"] > base["reset_eve_hours"]:
        raised.append("reset_eve_hours")
    listed = {_model_key(entry) for entry in allowance.get("cheap_models") or []}
    if any(_model_key(entry) not in listed for entry in override.get("cheap_models") or []):
        raised.append("cheap_models")
    return raised


def _allowance_errors(where: str, allowance: dict) -> list[str]:
    """Return the allowance or override rules the schema cannot state."""
    errors = []
    if allowance.get("reserve_percent", 0) > 100:
        errors.append(f"{where}.reserve_percent: must be 0 to 100")
    if "cheap_models" in allowance and not allowance["cheap_models"]:
        errors.append(f"{where}.cheap_models: must not be empty")
    return errors


def _pool_errors(index: int, pool: dict) -> list[str]:
    """Return the pool rules the schema cannot state, including that an override only lowers the allowance."""
    where = f"$.budget.pools[{index}]"
    errors = []
    if not is_safe_name(pool["name"]):
        errors.append(f"{where}.name: {pool['name']!r} must match {NAME_PATTERN.pattern}")
    if "meter" not in pool:
        extra = sorted(set(pool) - {"name", "fleet_override"})
        errors.extend(f"{where}.{key}: a pool reference accepts only name and fleet_override" for key in extra)
        errors.extend(_allowance_errors(f"{where}.fleet_override", pool.get("fleet_override") or {}))
        return errors
    if not pool["meter"]["command"]:
        errors.append(f"{where}.meter.command: must not be empty")
    errors.extend(_membership_errors(where, pool))
    override = pool.get("fleet_override")
    if "allowance" not in pool:
        return errors + ([f"{where}.fleet_override: a pool with no allowance cannot have one"] if override else [])
    allowance = pool["allowance"]
    if not allowance.get("cheap_models"):
        errors.append(f"{where}.allowance.cheap_models: required and non-empty when an allowance is present")
    errors.extend(_allowance_errors(f"{where}.allowance", allowance))
    if override is not None:
        errors.extend(_allowance_errors(f"{where}.fleet_override", override))
        errors.extend(f"{where}.fleet_override.{key}: may only lower the allowance"
                      for key in _raises(allowance, override))
    return errors


def _membership_errors(where: str, pool: dict) -> list[str]:
    """Check the member regex, kind names, and coordinator names (Fleet Budget, Pools in Policy)."""
    errors = []
    for index, entry in enumerate(pool.get("members") or []):
        path = f"{where}.members[{index}]"
        if not entry:
            errors.append(f"{path}: give name_pattern, agent_kind, or both")
        if "name_pattern" in entry:
            try:
                re.compile(entry["name_pattern"])
            except re.error:
                errors.append(f"{path}.name_pattern: must be a valid regular expression")
        if "agent_kind" in entry and not is_safe_name(entry["agent_kind"].lower()):
            errors.append(f"{path}.agent_kind: must match {NAME_PATTERN.pattern} without regard to case")
    errors.extend(f"{where}.coordinators[{index}]: must match {NAME_PATTERN.pattern} without regard to case"
                  for index, name in enumerate(pool.get("coordinators") or []) if not is_safe_name(name.lower()))
    return errors


def _spill_errors(declared: list[dict]) -> list[str]:
    """Check that spills_to names another declared amount pool and comes with models (Pools in Policy)."""
    units = {pool["name"]: pool.get("unit", "percent") for pool in declared if "meter" in pool}
    errors = []
    for index, pool in enumerate(declared):
        where = f"$.budget.pools[{index}]"
        if "spills_to" not in pool:
            if "models" in pool:
                errors.append(f"{where}.models: only a pool with spills_to takes models")
            continue
        if not pool.get("models"):
            errors.append(f"{where}.models: required and non-empty with spills_to")
        target = pool["spills_to"]
        if target == pool["name"] or units.get(target) != "amount":
            candidates = ", ".join(name for name, unit in units.items() if unit == "amount") or "none"
            errors.append(f"{where}.spills_to: must name another declared amount pool; candidates: {candidates}")
    return errors


def _quiet_day_errors(days: list[str]) -> list[str]:
    """Validate local calendar dates (Fleet Budget, Pools in Policy)."""
    errors = []
    for index, day in enumerate(days):
        try:
            if date.fromisoformat(day).isoformat() != day:
                raise ValueError("not an ISO date")
        except ValueError:
            errors.append(f"$.budget.quiet_days[{index}]: must be a local date YYYY-MM-DD")
    return errors


ROLE_BUDGET_MOVED = ("budget settings moved to the top-level budget; set budget.over_pace_percent, "
                     "budget.behind_pace_percent, and budget.small_adjustment_max_percent there and remove this key")


def budget_errors(policy: dict) -> list[str]:
    """Return the budget rules the JSON Schema subset cannot state, refusing a removed role-level budget mapping."""
    budget = policy.get("budget") or {}
    errors = [f"$.{role}.budget: {ROLE_BUDGET_MOVED}" for role in ("admiral", "quartermaster")
              if "budget" in (policy.get(role) or {})]
    errors.extend(quiet_hours_errors("$.budget.quiet_hours", budget.get("quiet_hours")))
    errors.extend(_quiet_day_errors(budget.get("quiet_days") or []))
    names = [pool["name"] for pool in pools(policy)]
    if len(set(names)) != len(names):
        errors.append("$.budget.pools: pool names must be unique")
    for index, pool in enumerate(pools(policy)):
        errors.extend(_pool_errors(index, pool))
    errors.extend(_spill_errors(pools(policy)))
    if "grants" in budget:
        errors.append("$.budget.grants is retired; use fleet-budget add grant")
    return errors


def effective_allowance(pool: dict) -> dict | None:
    """Return the allowance with the fleet override applied, each key at its more restrictive value; None if absent."""
    if "allowance" not in pool:
        return None
    base = {**ALLOWANCE_DEFAULTS, **pool["allowance"]}
    override = pool.get("fleet_override") or {}
    result = dict(base)
    for key in ("reserve_percent", "burn_check_minutes"):
        result[key] = max(base[key], override.get(key, base[key]))
    result["reset_eve_hours"] = min(base["reset_eve_hours"], override.get("reset_eve_hours", base["reset_eve_hours"]))
    if "cheap_models" in override:
        listed = {_model_key(entry) for entry in base["cheap_models"]}
        result["cheap_models"] = [entry for entry in override["cheap_models"] if _model_key(entry) in listed]
    return result

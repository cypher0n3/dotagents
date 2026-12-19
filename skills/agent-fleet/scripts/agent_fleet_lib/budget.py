"""Budget pools: allowance checks, the lower-only fleet override, and quiet hours (spec: Budget Allowance Policy)."""

from __future__ import annotations

import re

from .errors import FleetError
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


def meter_settings(pool: dict) -> tuple[list[str], int, int]:
    """Return the pool's meter argv, timeout_seconds (default 10), and max_age_seconds (default 1800)."""
    meter = pool["meter"]
    return list(meter["command"]), int(meter.get("timeout_seconds", 10)), int(meter.get("max_age_seconds", 1800))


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
    if not pool["meter"]["command"]:
        errors.append(f"{where}.meter.command: must not be empty")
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


ROLE_BUDGET_MOVED = ("budget settings moved to the top-level budget; set budget.over_pace_percent, "
                     "budget.behind_pace_percent, and budget.small_adjustment_max_percent there and remove this key")


def budget_errors(policy: dict) -> list[str]:
    """Return the budget rules the JSON Schema subset cannot state, refusing a removed role-level budget mapping."""
    budget = policy.get("budget") or {}
    errors = [f"$.{role}.budget: {ROLE_BUDGET_MOVED}" for role in ("admiral", "quartermaster")
              if "budget" in (policy.get(role) or {})]
    errors.extend(quiet_hours_errors("$.budget.quiet_hours", budget.get("quiet_hours")))
    names = [pool["name"] for pool in pools(policy)]
    if len(set(names)) != len(names):
        errors.append("$.budget.pools: pool names must be unique")
    for index, pool in enumerate(pools(policy)):
        errors.extend(_pool_errors(index, pool))
    errors.extend(f"$.budget.grants[{index}].pool: {grant['pool']!r} is not a pool in budget.pools"
                  for index, grant in enumerate(budget.get("grants") or []) if grant["pool"] not in names)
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

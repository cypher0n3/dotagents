"""Hold and allowed-model rules shared by the gate and the seat start (Fleet Budget: Seat Start)."""

from __future__ import annotations

from datetime import datetime

from . import budget_records


def scoped(records: list[dict], now: datetime, kind: str, *, pool: str, fleet: str | None, seat: str,
           model: str | None, effort: str | None) -> list[dict]:
    """Match active seat rules of a kind, preferring the fleet's rules over unscoped ones."""
    matches = []
    for row in budget_records.active(records, now, pool=pool, fleet=fleet):
        scope = row["scope"]
        if row["kind"] == kind and scope.get("agent", seat) == seat and model in scope.get("model", [model]) \
                and scope.get("effort", effort) == effort:
            matches.append(row)
    fleet_rows = [row for row in matches if row["scope"].get("fleet") == fleet]
    return fleet_rows or matches


def hold_reason(hold: dict) -> str:
    """Name a hold and its expiry, or say that it stands until ended."""
    return f"hold {hold['id']} until {hold.get('until', 'ended (standing)')}"


def model_refusal(pool: dict, model: str | None, effort: str | None) -> str | None:
    """Return why the pool's allowed_models refuse this model and effort, or None when they allow it."""
    allowed = pool.get("allowed_models")
    if allowed is None:
        return None
    listing = "; ".join(entry["model"] + (f" ({', '.join(entry['efforts'])})" if "efforts" in entry else "")
                        for entry in allowed)
    entry = next((item for item in allowed if item["model"] == model), None)
    if entry is None:
        return f"pool {pool['name']} allows only {listing}, not model {model or 'unset'}"
    if "efforts" in entry and effort not in entry["efforts"]:
        return f"pool {pool['name']} allows only {listing}, not {model} at effort {effort or 'unset'}"
    return None

"""Permanent input aliases for the armada names; written data uses canonical fields."""

from __future__ import annotations

from collections.abc import Mapping

KEY_ALIASES = {
    "lead": "captain", "leads": "captains", "lead_anchor": "captain_anchor",
    "coordinator": "quartermaster", "coordinator_inbox": "quartermaster_inbox",
    "coordinator_lead": "quartermaster_captain", "coordinator_captain": "quartermaster_captain",
    "missing_lead_refire_hours": "missing_captain_refire_hours",
}


def key(name: str) -> str:
    """Return a canonical configuration key, including dotted policy paths."""
    return ".".join(KEY_ALIASES.get(part, part) for part in name.split("."))


def role(value: object) -> object:
    """Canonicalize the former role names without changing user-defined roles."""
    if isinstance(value, str):
        return {"lead": "captain", "captain": "captain", "coordinator": "quartermaster",
                "quartermaster": "quartermaster", "admiral": "admiral"}.get(value.casefold(), value)
    return value


def fields(data: dict) -> dict:
    """Rename known fields in place; an explicitly canonical field wins over an alias."""
    for old, new in KEY_ALIASES.items():
        if old in data:
            data.setdefault(new, data.pop(old))
    if "role" in data:
        data["role"] = role(data["role"])
    return data


# The captain keys that hold a list of workspaces; a single string is a list of one (fleet-config.md).
WORKSPACE_LIST_KEYS = ("workspace_label", "worker_workspace_id", "worker_workspace_label")


def workspace_lists(entry: dict) -> None:
    """Turn a single string under each workspace list key of a captain or admiral entry into a list of one."""
    for field in WORKSPACE_LIST_KEYS:
        if isinstance(entry.get(field), str):
            entry[field] = [entry[field]]


def policy(data: dict) -> dict:
    """Normalize structural policy fields, preserving agent names and user payloads."""
    fields(data)
    entries = data.get("captains")
    for entry in entries if isinstance(entries, list) else []:
        if isinstance(entry, dict):
            fields(entry)
            workspace_lists(entry)
    if isinstance(data.get("admiral"), dict):
        workspace_lists(data["admiral"])
    if isinstance(data.get("no_idle"), dict):
        fields(data["no_idle"])
    grants = (data.get("budget") or {}).get("grants") if isinstance(data.get("budget"), dict) else None
    for grant in grants if isinstance(grants, list) else []:
        authority = grant.get("granted_by") if isinstance(grant, dict) else None
        if isinstance(authority, dict):
            fields(authority)
    return data


def pin_owner_role(value: str) -> str:
    """Normalize the permanent lead role alias while preserving explicitly named pin owners."""
    return "captain" if value.casefold() in ("captain", "lead") else value


def config(data: dict) -> dict:
    """Normalize configured roles and fields while preserving explicitly named agents."""
    meta = data.get("meta")
    if isinstance(meta, dict) and isinstance(meta.get("pin_owner"), str):
        meta["pin_owner"] = pin_owner_role(meta["pin_owner"])
    entries = data.get("agents")
    for entry in entries.values() if isinstance(entries, dict) else []:
        if isinstance(entry, dict):
            fields(entry)
    fleets = data.get("fleets")
    for fleet in fleets.values() if isinstance(fleets, dict) else []:
        if isinstance(fleet, dict):
            config(fleet)
    return data


def environment(env: Mapping[str, str]) -> dict[str, str]:
    """Accept old role words in environment variable names; canonical names win."""
    result = dict(env)
    for name, value in env.items():
        parts = name.split("_")
        canonical = "_".join({"LEAD": "CAPTAIN", "LEADS": "CAPTAINS", "COORDINATOR": "QUARTERMASTER"}.get(
            part, part) for part in parts)
        result.setdefault(canonical, value)
    return result

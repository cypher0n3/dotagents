"""Semantic policy checks and acting-captain configuration for the armada hierarchy."""

from __future__ import annotations

import os

from . import admiral_role
from .names import is_safe_name

CAPTAIN_FIELDS = ("name", "work_area", "inbox", "workspace_id", "worker_workspace_id")
ACTING_FIELDS = ("work_area", "workspace_id", "worker_workspace_id")


def captains(policy: dict) -> list[dict]:
    """Use configured captains, or derive the absent captain's operational settings from the admiral."""
    configured = policy.get("captains") or []
    admiral = policy.get("admiral") or {}
    if configured or not all(field in admiral for field in CAPTAIN_FIELDS):
        return configured
    fields = (*CAPTAIN_FIELDS, "workspace_label", "worker_workspace_label")
    return [{field: admiral[field] for field in fields if field in admiral}]


def admiral_only(policy: dict) -> bool:
    """Return whether policy has an admiral, no captains, and no acting-captain setting, so no crew to wake here."""
    admiral = policy.get("admiral") or {}
    return bool(admiral) and not policy.get("captains") and not any(field in admiral for field in ACTING_FIELDS)


def notes(policy: dict) -> list[str]:
    """Return the policy check's note for an admiral with no crew here, so the unwatched board is no surprise."""
    if not admiral_only(policy):
        return []
    return [f"Note: no captains, and admiral {policy['admiral']['name']} has no {', '.join(ACTING_FIELDS)}, so the "
            "fleet monitor watches no task board; set all three under admiral for it to act as captain"]


def errors(policy: dict) -> list[str]:
    """Reject invalid identities, incomplete acting-captain settings, and a quartermaster block naming the admiral."""
    findings = _admiral_errors(policy) if policy.get("admiral") else []
    for index, captain in enumerate(policy.get("captains") or []):
        if ("admiral" in captain) != ("admiral_inbox" in captain):
            findings.append(f"$.captains[{index}]: admiral and admiral_inbox must be set together")
        if "admiral" in captain and not is_safe_name(captain["admiral"].lower()):
            findings.append(f"$.captains[{index}].admiral: must be a valid agent name")
        if "admiral_inbox" in captain and not os.path.isabs(captain["admiral_inbox"]):
            findings.append(f"$.captains[{index}].admiral_inbox: must be an absolute path")
    return findings


def _admiral_errors(policy: dict) -> list[str]:
    """Return what is wrong with the admiral block of policy."""
    findings = []
    admiral = policy["admiral"]
    if not is_safe_name(admiral["name"].lower()):
        findings.append("$.admiral.name: must be a valid agent name")
    findings.extend(f"$.admiral.{key}: must be an absolute path" for key in ("inbox", "operator_inbox", "work_area")
                    if key in admiral and not os.path.isabs(admiral[key]))
    quartermaster = policy.get("quartermaster") or {}
    if admiral["name"].casefold() == str(quartermaster.get("name") or "").casefold():
        findings.append("$.admiral.name: omit quartermaster; the admiral covers its duties")
    missing = [field for field in ACTING_FIELDS if field not in admiral]
    if missing and not policy.get("captains") and not admiral_only(policy):
        findings.append(f"$.admiral: acting as captain also requires {', '.join(missing)}")
    return findings


def migrate_outcome_checks(state: dict) -> None:
    """Move saved pre-armada duty checks out of the captain checks without losing pending wake IDs."""
    checks = state.get("outcome_checks") or {}
    for name, check in list(checks.items()):
        if check.get("reason") not in ("duty", "admiral-duty") or "ids" not in check:
            continue
        role = "admiral" if check["reason"] == "admiral-duty" else "quartermaster"
        destination = state.setdefault(role, {}).setdefault("outcome_checks", {})
        destination.setdefault(name, checks.pop(name))


def pending_maps(state: dict) -> list[dict]:
    """Return active saved pending wake scopes; retained legacy metadata never starts a retry."""
    return [state.get("pending_wake") or {},
            *((state.get(role) or {}).get("pending_wake") or {} for role in ("quartermaster", "admiral"))]


def migrate_pending_wakes(state: dict, policy: dict) -> None:
    """Move old duty wakes to their one known role, retaining uncertain metadata without guessing a retry."""
    pending = state.get("pending_wake") or {}
    for name, saved in list(pending.items()):
        if "reasons" in saved:
            continue
        candidates = _pending_candidates(state, policy, name)
        if len(candidates) == 1:
            role, record = candidates[0]
            target = pending if role == "captain" else record.setdefault("pending_wake", {})
            if name not in target or target[name]["id"] == saved["id"]:
                saved["reasons"] = list(record["pending_reasons"])
                target[name] = saved
                if role != "captain":
                    del pending[name]
                continue
        state.setdefault("legacy_pending_wake", {})[saved["id"]] = {"actor": name, **pending.pop(name)}
        unresolved = state.setdefault("unresolved_wakes", [])
        if saved["id"] not in unresolved:
            unresolved.append(saved["id"])


def _pending_candidates(state: dict, policy: dict, name: str) -> list[tuple[str, dict]]:
    """Identify historical scopes with their own saved reason metadata for this actor."""
    captain = (state.get("captains") or {}).get(name) or {}
    candidates = [("captain", captain)] if captain.get("pending_reasons") is not None else []
    for role in ("quartermaster", "admiral"):
        holder = admiral_role.infrastructure(policy) if role == "quartermaster" else admiral_role.identity(policy)
        record = state.get(role) or {}
        if str(holder.get("name") or "").casefold() == name.casefold() and record.get("pending_reasons") is not None:
            candidates.append((role, record))
    return candidates

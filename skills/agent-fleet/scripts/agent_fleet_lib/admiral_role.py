"""Strategic role resolution; the admiral holds the quartermaster duties unless a quartermaster is configured."""

from __future__ import annotations


def identity(policy: dict) -> dict:
    """Return the explicitly configured admiral identity, or an empty mapping."""
    return policy.get("admiral") or {}


def name(policy: dict) -> str | None:
    """Return the admiral's name without assigning the strategic role to another agent."""
    value = identity(policy).get("name")
    return str(value) if value else None


def resource_role(policy: dict, holder: str | None) -> str:
    """Label resource records with the actor's role, retaining a separate resource audit trail."""
    return "admiral" if holder and holder == name(policy) else "quartermaster"


def infrastructure(policy: dict) -> dict:
    """Return the quartermaster duty settings: a configured quartermaster, else the admiral by default."""
    return policy.get("quartermaster") or identity(policy)


def escalation(policy: dict, captain: dict) -> dict:
    """Return a captain's strategic escalation recipient; no admiral means the operator is next."""
    admiral = identity(policy)
    target = captain.get("admiral") or admiral.get("name")
    if target and str(target).casefold() == captain["name"].casefold():
        return {**captain, "admiral": None, "admiral_inbox": None}
    return {**captain, "admiral": target,
            "admiral_inbox": captain.get("admiral_inbox") or admiral.get("inbox")}

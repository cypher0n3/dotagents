"""The policy schema and the defaults it states: the one place a policy setting's default lives.

Spec: Fleet Monitor Daemon; the schema is references/policy-schema.yaml.
"""

from __future__ import annotations

import copy

from .paths import REFERENCES
from .yamlio import load_mapping, plain_mapping

POLICY_SCHEMA_SOURCE = REFERENCES / "policy-schema.yaml"


def policy_schema() -> dict:
    """Return the policy JSON Schema from the skill reference."""
    return plain_mapping(load_mapping(POLICY_SCHEMA_SOURCE))


def with_defaults(policy: dict) -> dict:
    """Return a copy of policy with every absent setting at its schema default.

    An absent section is added when it has no required keys and holds a default. List items stay as given,
    since a pool's allowance or override that is present means something different from one that is absent.
    """
    filled = copy.deepcopy(policy)
    _fill(filled, policy_schema())
    return filled


def default(key: str) -> object:
    """Return the schema default at a dotted key, such as quartermaster.event_log.max_entries."""
    node = policy_schema()
    for part in key.split("."):
        node = node["properties"][part]
    return copy.deepcopy(node["default"])


def _fill(node: dict, schema: dict) -> None:
    """Fill node's absent keys from schema in place."""
    for key, sub in (schema.get("properties") or {}).items():
        if key in node:
            if isinstance(node[key], dict) and sub.get("type") == "object":
                _fill(node[key], sub)
        elif "default" in sub:
            node[key] = copy.deepcopy(sub["default"])
        elif sub.get("type") == "object" and not sub.get("required"):
            section: dict = {}
            _fill(section, sub)
            if section:
                node[key] = section

"""Shipped and project roles (spec: Fleet Roles, The Role List and Project Roles)."""

from __future__ import annotations

import importlib
import json
from pathlib import Path

from .layout import FleetConfigError

schema_lite = importlib.import_module("schema_lite")
yaml_lite = importlib.import_module("yaml_lite")
OWN_ROOT = Path(__file__).resolve().parents[3]
REFERENCES = OWN_ROOT / "skills" / "agent-fleet" / "references"


def _catalog() -> tuple[dict, dict]:
    """Read and validate shipped data, reporting installation and parse errors as configuration errors."""
    try:
        document = yaml_lite.load(REFERENCES / "roles.yaml")
        schema = json.loads((REFERENCES / "roles.schema.json").read_text(encoding="utf-8"))
    except (OSError, yaml_lite.YamlLiteError, json.JSONDecodeError) as error:
        raise FleetConfigError(f"cannot read role catalog {REFERENCES / 'roles.yaml'}: {error}") from error
    if not isinstance(schema, dict):
        raise FleetConfigError(f"role catalog schema {REFERENCES / 'roles.schema.json'} must be a mapping")
    problems = [str(error) for error in schema_lite.iter_errors(document, schema)]
    if problems:
        raise FleetConfigError("invalid role catalog: " + "; ".join(problems))
    return document["roles"], schema


def load_roles(override: dict | None, project: Path | None = None) -> dict[str, dict]:
    """Merge project roles over shipped roles and validate their data and subagent definitions."""
    shipped, schema = _catalog()
    merged = {name: dict(spec) for name, spec in shipped.items()}
    for name, spec in (override or {}).items():
        if not isinstance(spec, dict):
            raise FleetConfigError(f"role {name!r} must be a mapping")
        merged[name] = {**merged.get(name, {}), **spec}
    problems = [str(error) for error in schema_lite.iter_errors(
        {"roles": merged}, schema)]
    if not problems:
        for name, spec in merged.items():
            subagent = spec["subagent"]
            if subagent is None:
                continue
            if not subagent or Path(subagent).name != subagent or subagent in (".", ".."):
                problems.append(f"role {name!r}: invalid subagent {subagent!r}")
                continue
            candidates = [OWN_ROOT / "agent_sources" / f"{subagent}.md"]
            if project is not None:
                candidates.extend(project / folder / f"{subagent}.md" for folder in (
                    "agent_sources", ".claude/agents", ".codex/agents", ".cursor/agents"))
            if not any(path.is_file() for path in candidates):
                problems.append(f"role {name!r}: unknown subagent {subagent!r}")
    if problems:
        raise FleetConfigError("invalid fleet roles: " + "; ".join(problems))
    return merged

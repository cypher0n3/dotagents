"""Agent-kinds data: the skill default merged key by key with a project override (spec: Task Delivery, Q13)."""

from __future__ import annotations

import re
from pathlib import Path

from . import schema_lite
from .errors import FleetError
from .paths import REFERENCES
from .workroot import AGENT_FILES
from .yamlio import load_json, load_mapping, plain

DEFAULT_KINDS = REFERENCES / "agent-kinds.yaml"
KINDS_SCHEMA = REFERENCES / "agent-kinds.schema.json"
OVERRIDE_NAME = "agent-kinds.yaml"


def _kinds_section(path: Path) -> dict:
    """Return the agent_kinds mapping of a kinds file as plain dicts."""
    section = plain(load_mapping(path).get("agent_kinds") or {})
    if not isinstance(section, dict):
        raise FleetError(f"agent_kinds in {path} must be a mapping")
    return section


def merge_kinds(default: dict, override: dict) -> dict:
    """Return default with each override key replacing the same key of the same kind; new kinds are added."""
    merged = {name: dict(spec) for name, spec in default.items()}
    for name, spec in override.items():
        if not isinstance(spec, dict):
            raise FleetError(f"agent kind {name!r} in the override must be a mapping")
        merged[name] = {**merged.get(name, {}), **spec}
    return merged


def ignore_patterns(spec: dict) -> list[str]:
    """Return a kind's stall_ignore regexes; an entry is a bare regex or a mapping with regex, sample, stripped."""
    return [entry if isinstance(entry, str) else entry["regex"] for entry in spec.get("stall_ignore") or []]


def all_patterns(spec: dict) -> list[str]:
    """Return every regex a kind declares: stall_ignore, compacting, and blocked_pattern."""
    return [*ignore_patterns(spec), *(spec[key] for key in ("compacting", "blocked_pattern") if spec.get(key))]


def _regex_problems(name: str, patterns: list[str]) -> list[str]:
    """Return one problem per pattern that does not compile."""
    problems = []
    for pattern in patterns:
        try:
            re.compile(pattern)
        except re.error as error:
            problems.append(f"{name}: invalid regex {pattern!r}: {error}")
    return problems


def _kind_problems(name: str, spec: dict) -> list[str]:
    """Return the rules a JSON Schema subset cannot state that this kind breaks."""
    problems = []
    if spec["verified"] and not (spec["stall_ignore"] or spec.get("stall_ignore_reason")):
        problems.append(f"{name}: verified needs a non-empty stall_ignore or a stall_ignore_reason")
    if spec["delivery"]["mode"] == "run" and not spec["delivery"].get("tui"):
        problems.append(f"{name}: delivery mode run needs a tui profile")
    if not spec["goal_loop"]:
        problems.extend(f"{name}: task_commands.{key} must start with TASK: when goal_loop is false"
                        for key, command in spec["task_commands"].items() if not command.startswith("TASK:"))
    return problems + _regex_problems(name, all_patterns(spec))


def validate_kinds(document: dict) -> None:
    """Raise FleetError listing every way document breaks the agent-kinds schema or its extra rules."""
    errors = [str(error) for error in schema_lite.iter_errors(document, load_json(KINDS_SCHEMA))]
    if not errors:
        for name, spec in document["agent_kinds"].items():
            errors.extend(_kind_problems(name, spec))
    if errors:
        raise FleetError("invalid agent kinds: " + "; ".join(errors))


def load_kinds(work_root: Path | None) -> dict[str, dict]:
    """Return the validated agent kinds, merged with <work_root>/agent_files/agent-kinds.yaml when it exists."""
    override: dict = {}
    if work_root is not None:
        path = work_root / AGENT_FILES / OVERRIDE_NAME
        if path.is_file():
            override = _kinds_section(path)
    merged = merge_kinds(_kinds_section(DEFAULT_KINDS), override)
    validate_kinds({"agent_kinds": merged})
    return merged

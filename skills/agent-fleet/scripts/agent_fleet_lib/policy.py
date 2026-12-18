"""The fleet-monitor policy: defaults, the one shared validation, and dotted-key reads and writes.

Spec: Fleet Monitor Daemon; the schema is references/policy-schema.yaml.
"""

from __future__ import annotations

import copy
import itertools
import json
import os
from collections.abc import Callable, Iterator, Mapping
from pathlib import Path

from . import budget, file_repair, fleet_config, schema_lite, yaml_lite
from .errors import FleetError
from .lockfile import locked
from .names import NAME_PATTERN, is_safe_name
from .paths import REFERENCES
from .wakefile import WakeBody, render
from .workroot import config_for
from .yamlio import atomic_write, dump_yaml, load_mapping, load_yaml, plain_mapping

POLICY_SCHEMA_SOURCE = REFERENCES / "policy-schema.yaml"
POLICY_FILE = "policy.yaml"
SCHEMA_FILE = "policy.schema.json"

# Values from the policy schema's example; the leads list starts empty until a lead's work_area is set.
DEFAULT_POLICY: dict = {
    "leads": [],
    "work": {"statuses": ["pending", "in_progress"],
             "assignee_kinds": ["agent"]},
    "gates": {"min_other_agents_working": 1},
    "evergreen": {"min_units": 3},
    "stall": {"seconds": 1800, "hash_lines": 20, "evidence_lines": 6},
    "prompting": {"cooldown_seconds": 300, "max_prompts_per_hour": 6,
                  "duty_seconds": 3600, "stuck_input_ticks": 2,
                  "wake_file_ttl_seconds": 3600, "wake_file_retention_days": 7},
    "log": {"max_entries": 2000},
    "hang_watch": {"file": "hang_watch.yaml", "min_minutes_between_wakes": 30, "miss_ticks": 3},
    "backups": {"keep": 10},
    "tick_seconds": 600,
    "prompt": {"header": "", "verify_line": "", "hourly_duties": "", "running_review": "", "board_blocked": "",
               "no_idle_violation": ""},
}


def backups_keep(policy: dict | None) -> int:
    """Return backups.keep, defaulting to 10 when the policy or the optional section is absent."""
    return int(((policy or {}).get("backups") or {}).get("keep", 10))


def miss_ticks(policy: dict) -> int:
    """Return hang_watch.miss_ticks, defaulting to 3."""
    return int(policy["hang_watch"].get("miss_ticks", 3))


def policy_schema() -> dict:
    """Return the policy JSON Schema from the skill reference."""
    return plain_mapping(load_mapping(POLICY_SCHEMA_SOURCE))


def _name_error(where: str, name: str) -> list[str]:
    """Return the error for an agent name that breaks the name rule after case folding."""
    return [] if is_safe_name(name.lower()) else [f"{where}: {name!r} must match {NAME_PATTERN.pattern}"]


def _lead_errors(leads: list[dict]) -> list[str]:
    """Return the lead rules the schema cannot state: unique names and workspaces, safe names, absolute paths."""
    errors = [] if leads else ["$.leads: at least one lead is required"]
    for key, label in (("name", "lead names"), ("worker_workspace_id", "worker_workspace_id values")):
        values = [lead[key] for lead in leads]
        compared = [value.casefold() for value in values] if key == "name" else values
        if len(set(compared)) != len(values):
            detail = f": {', '.join(values)}" if key == "name" else ""
            errors.append(f"$.leads: {label} must be unique{detail}")
    for index, lead in enumerate(leads):
        errors.extend(_name_error(f"$.leads[{index}].name", lead["name"]))
        errors.extend(f"$.leads[{index}].{key}: {lead[key]!r} must be an absolute path"
                      for key in ("work_area", "inbox") if not os.path.isabs(lead[key]))
        if ("coordinator" in lead) != ("coordinator_inbox" in lead):
            command = f"set leads.{index}.coordinator NAME leads.{index}.coordinator_inbox PATH"
            errors.append(f"$.leads[{index}]: coordinator and coordinator_inbox must be set together: {command}")
        if "coordinator" in lead:
            errors.extend(_name_error(f"$.leads[{index}].coordinator", lead["coordinator"]))
        if "coordinator_inbox" in lead and not os.path.isabs(lead["coordinator_inbox"]):
            errors.append(f"$.leads[{index}].coordinator_inbox: {lead['coordinator_inbox']!r} must be an absolute path")
    return errors


def _coordinator_errors(coordinator: dict) -> list[str]:
    """Return the coordinator rules the schema cannot state: a safe name and absolute inbox paths."""
    errors = _name_error("$.coordinator.name", coordinator["name"])
    errors.extend(f"$.coordinator.{key}: {coordinator[key]!r} must be an absolute path"
                  for key in ("inbox", "operator_inbox") if not os.path.isabs(coordinator[key]))
    return errors


def _schedule_errors(schedule: dict) -> list[str]:
    """Return the schedule rules the schema cannot state: HH:MM clock times and one timing per duty."""
    errors = budget.quiet_hours_errors("$.schedule.quiet_hours", schedule.get("quiet_hours"))
    for index, duty in enumerate(schedule.get("duties") or []):
        if ("every_minutes" in duty) == ("at" in duty):
            errors.append(f"$.schedule.duties[{index}]: give exactly one of every_minutes and at")
        errors.extend(f"$.schedule.duties[{index}].at: {value!r} must be HH:MM"
                      for value in duty.get("at") or [] if not budget.is_clock(value))
    return errors


def _semantic_errors(policy: dict) -> list[str]:
    """Return the rules the JSON Schema subset cannot state."""
    errors = _lead_errors(policy["leads"])
    hang_file = policy["hang_watch"]["file"]
    if not hang_file or Path(hang_file).name != hang_file:
        errors.append(f"$.hang_watch.file: {hang_file!r} must be a file name inside the policy directory")
    if "coordinator" in policy:
        errors.extend(_coordinator_errors(policy["coordinator"]))
    if "coordinator_lead" in policy:
        coord_lead = policy["coordinator_lead"]
        lead_names = {lead["name"].casefold() for lead in policy["leads"]}
        if not is_safe_name(coord_lead.lower()):
            errors.append(f"$.coordinator_lead: {coord_lead!r} must match [a-z][a-z0-9_-]{{0,31}}")
        elif coord_lead.casefold() not in lead_names:
            errors.append(f"$.coordinator_lead: {coord_lead!r} must match a lead name in leads")
    if "schedule" in policy:
        errors.extend(_schedule_errors(policy["schedule"]))
    inbox = policy.get("operator_inbox")
    if inbox is not None and not os.path.isabs(inbox):
        errors.append(f"$.operator_inbox: {inbox!r} must be an absolute path")
    errors.extend(budget.quiet_hours_errors("$.notify.quiet_hours", (policy.get("notify") or {}).get("quiet_hours")))
    registry = (policy.get("backends") or {}).get("registry")
    if registry is not None and not (os.path.isabs(registry) or registry.startswith("~")):
        errors.append(f"$.backends.registry: {registry!r} must be an absolute or ~-relative path")
    return errors + budget.budget_errors(policy)


IGNORED_SETTINGS = (("prompting", "backlog_review_seconds"), ("prompting", "review_seconds"),
                    ("gates", "running_review_max_agents"))


def ignored_settings(policy: dict) -> list[str]:
    """Name obsolete settings accepted only for compatibility with existing policy files."""
    return [f"ignored: {section}.{key}" for section, key in IGNORED_SETTINGS
            if key in (policy.get(section) or {})]


def policy_errors(policy: dict) -> list[str]:
    """Return every way policy breaks the schema or its extra rules; the one validation every reader shares."""
    data = plain_mapping(policy)
    for section, key in IGNORED_SETTINGS:
        if isinstance(data.get(section), dict):
            data[section].pop(key, None)
    errors = [str(error) for error in schema_lite.iter_errors(data, policy_schema())]
    return errors or _semantic_errors(data)


def require_valid(policy: dict, source: str) -> dict:
    """Return policy as plain data, or raise FleetError naming source when it is invalid."""
    errors = policy_errors(policy)
    if errors:
        raise FleetError(f"invalid policy {source}: " + "; ".join(errors))
    return plain_mapping(policy)


class PolicyStore:
    """The per-fleet policy directory: policy.yaml, its seeded schema, and the hang watch list."""

    def __init__(self, directory: Path, *, reader: Callable[[Path], object] = load_yaml) -> None:
        self._reader = reader
        self.directory = directory
        self.policy_path = directory / POLICY_FILE
        self.schema_path = directory / SCHEMA_FILE

    def exists(self) -> bool:
        """Return whether policy.yaml exists."""
        return self.policy_path.is_file()

    def load(self) -> dict:
        """Return the policy as loaded, comments kept, without validating it."""
        if not self.exists():
            raise FleetError(f"no policy at {self.policy_path}; start with: set leads.0.work_area <absolute path>")
        return load_mapping(self.policy_path, reader=self._reader)

    def load_valid(self) -> dict:
        """Return the validated policy as plain data."""
        return require_valid(self.load(), str(self.policy_path))

    def seed_schema(self) -> None:
        """Write policy.schema.json beside the policy when it is missing."""
        if not self.schema_path.exists():
            atomic_write(self.schema_path, json.dumps(policy_schema(), indent=2) + "\n")

    def update(self, key: str, value: object, env: Mapping[str, str]) -> None:
        """Set one key under the lock, validate the result, and replace policy.yaml; the one writer (R-FLEET-020)."""
        self.edit(lambda policy: set_key(policy, key, value, env))

    def edit(self, change: Callable[[dict], object]) -> None:
        """Apply change to the policy under the lock, validate the whole result, and replace policy.yaml."""
        with locked(self.policy_path):
            policy = self.load() if self.exists() else copy.deepcopy(DEFAULT_POLICY)
            change(policy)
            require_valid(policy, "(not written)")
            self.seed_schema()
            atomic_write(self.policy_path, dump_yaml(file_repair.schema_order(policy, policy_schema())))

    def hang_watch_path(self, policy: dict | None = None) -> Path:
        """Return the hang watch list path named by policy, else by policy.yaml as it stands, else the default.

        A long-running caller passes its validated in-memory policy, so a broken edit never moves the list.
        """
        if policy is None and self.exists():
            policy = self.load()
        name = str((policy or {}).get("hang_watch", {}).get("file") or DEFAULT_POLICY["hang_watch"]["file"])
        return self.directory / Path(name).name


def _walk_schema(schema: dict, key: str) -> dict:
    """Return the schema of a dotted key, where a number addresses a list item; unknown keys raise FleetError."""
    node = schema
    for part in key.split("."):
        if node.get("type") == "array" and part.isdigit():
            node = node.get("items") or {}
            continue
        properties = node.get("properties") or {}
        if part not in properties:
            raise FleetError(f"unknown policy key {key!r}")
        node = properties[part]
    return node


def _parse_scalar(text: str) -> object:
    """Parse text as a one-line YAML scalar, so numbers and booleans get their types."""
    try:
        return yaml_lite.loads(f"v: {text}\n")["v"]
    except yaml_lite.YamlLiteError as error:
        raise FleetError(f"cannot parse value {text!r}: {error}") from error


def parse_value(key: str, raw: str) -> object:
    """Convert a single-line value to the type the schema gives key; arrays are comma-separated."""
    kind = _walk_schema(policy_schema(), key).get("type")
    if kind == "object":
        raise FleetError(f"{key} is a section; set one of its keys")
    if kind == "array":
        return [item.strip() for item in raw.split(",") if item.strip()]
    if kind == "string":
        return raw
    return _parse_scalar(raw)


def get_key(policy: dict, key: str) -> object:
    """Return the value at a dotted key."""
    _walk_schema(policy_schema(), key)
    node: object = policy
    for part in key.split("."):
        if isinstance(node, list) and part.isdigit() and int(part) < len(node):
            node = node[int(part)]
        elif isinstance(node, dict) and part in node:
            node = node[part]
        else:
            raise FleetError(f"policy has no value for {key!r}")
    return node


def default_inbox(work_area: str, name: str, env: Mapping[str, str]) -> str:
    """Return the inbox a lead named name gets by default: the work area's layout.inbox for that name (R-FLEET-076)."""
    config = config_for(env, Path(work_area), work_root=Path(work_area))
    try:
        return str(config.inbox_dir(name))
    except fleet_config.FleetConfigError as error:
        raise FleetError(str(error)) from error


def board_path(policy: dict, config: fleet_config.FleetConfig) -> Path:
    """Return the board: work.todos under the work root when set, else {root}/_data/todos.yaml (R-FLEET-073)."""
    todos = policy["work"].get("todos")
    return config.require_work_root() / todos if todos else config.data_dir() / "todos.yaml"


def _first_unused(candidates: Iterator[str], used: set[str]) -> str:
    """Return the first candidate not in used; candidates must be endless."""
    return next(candidate for candidate in candidates if candidate not in used)


def new_lead(field: str, value: object, env: Mapping[str, str], existing: list | None = None) -> dict:
    """Return a new leads item seeded from its work_area; any other first field is refused.

    The name is the first of lead, lead2, lead3, ... and the workspace the first of w1, w2, ... that no existing
    lead uses, so a second lead is valid without further edits.
    """
    if field != "work_area" or not isinstance(value, str):
        raise FleetError("a new lead starts from its work_area: set leads.<index>.work_area <absolute path> first")
    leads = [lead for lead in existing or [] if isinstance(lead, dict)]
    name = _first_unused((f"lead{n}" if n > 1 else "lead" for n in itertools.count(1)),
                         {str(lead.get("name")) for lead in leads})
    workspace = _first_unused((f"w{n}" for n in itertools.count(1)),
                              {str(lead.get(key)) for lead in leads for key in ("workspace_id", "worker_workspace_id")})
    return {"name": name, "work_area": value, "inbox": default_inbox(value, name, env),
            "workspace_id": workspace, "worker_workspace_id": workspace}


def _rename_lead(lead: dict, name: object, env: Mapping[str, str]) -> None:
    """Rename a lead; an inbox still at the old name's default follows the new name, a chosen one is kept."""
    work_area = str(lead.get("work_area", ""))
    inbox = lead.get("inbox")
    old_default = default_inbox(work_area, str(lead.get("name")), env)
    if isinstance(inbox, str) and Path(inbox).resolve() == Path(old_default).resolve():
        lead["inbox"] = default_inbox(work_area, str(name), env)
    lead["name"] = name


def _list_item(items: list, index: int, field: str, value: object, *, env: Mapping[str, str]) -> dict:
    """Return items[index], appending a new lead when index is the next free slot."""
    if index > len(items):
        raise FleetError(f"list index {index} is past the end; the next new item is {len(items)}")
    if index == len(items):
        items.append(new_lead(field, value, env, items))
    return items[index]


def set_key(policy: dict, key: str, value: object, env: Mapping[str, str]) -> dict:
    """Set a dotted key in policy, creating missing sections; leads.<len>.work_area appends a new lead."""
    kind = _walk_schema(policy_schema(), key).get("type")
    parts = key.split(".")
    if parts[-1].isdigit() or kind == "object":
        raise FleetError(f"{key} is not a single value; set one field, such as leads.0.name")
    node: dict = policy
    for index, part in enumerate(parts[:-1]):
        following = parts[index + 1]
        if part.isdigit():
            continue
        if following.isdigit():
            if not isinstance(node.get(part), list):
                node[part] = []
            node = _list_item(node[part], int(following), parts[index + 2], value, env=env)
        else:
            if not isinstance(node.get(part), dict):
                node[part] = {}
            node = node[part]
    if parts[0] == "leads" and parts[-1] == "name" and len(parts) == 3:
        _rename_lead(node, value, env)
    else:
        node[parts[-1]] = value
    return policy


def render_wake_sample(policy: dict) -> str:
    """Return a sample wake file body from the policy's prompt overrides, for fleet-monitor-policy prompt."""
    body = WakeBody(reasons=["work-pending", "stall-likely:<agent>", "hourly-duties"],
                    board_blocked=["<task>: <blocker>"], duties=True, running_review=True)
    return render(body, policy.get("prompt") or {})

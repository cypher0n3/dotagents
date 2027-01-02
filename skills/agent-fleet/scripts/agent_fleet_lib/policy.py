"""The fleet-monitor policy: defaults, the one shared validation, and dotted-key reads and writes.

Spec: Fleet Monitor Daemon; the schema is references/policy-schema.yaml.
"""

from __future__ import annotations

import copy
import itertools
import importlib
import json
import os
from collections.abc import Callable, Iterator, Mapping
from pathlib import Path

from . import armada_policy, budget, captain_spaces, file_repair, fleet_config, schema_lite, yaml_lite
from .errors import FleetError
from .lockfile import locked
from .names import NAME_PATTERN, is_safe_name
from .paths import configured_fleets
from .policy_defaults import policy_schema, with_defaults
from .wakefile import WakeBody, render
from .tools import FLEET_MONITOR_POLICY
from .yamlio import atomic_write, dump_file, load_mapping, load_yaml, plain_mapping

fleet_terms = importlib.import_module("fleet_terms")

POLICY_FILE = "policy.yaml"
SCHEMA_FILE = "policy.schema.json"

# Values from the policy schema's example; the captains list starts empty until a captain's work_area is set.
DEFAULT_POLICY: dict = {
    "captains": [],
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


def _name_error(where: str, name: str) -> list[str]:
    """Return the error for an agent name that breaks the name rule after case folding."""
    return [] if is_safe_name(name.lower()) else [f"{where}: {name!r} must match {NAME_PATTERN.pattern}"]


def _worker_errors(captains: list[dict]) -> list[str]:
    """Return one error for each worker workspace ID, or label ignoring case, listed under two captains."""
    errors = []
    for key in ("worker_workspace_id", "worker_workspace_label"):
        first: dict[str, tuple[str, str]] = {}
        for captain in captains:
            for value in captain_spaces.listed(captain, key):
                earlier = first.setdefault(value if key.endswith("id") else value.casefold(),
                                           (captain["name"], value))
                if earlier[0] != captain["name"]:
                    errors.append(f"$.captains: {key} {value!r} is listed under captains {earlier[0]} and "
                                  f"{captain['name']}; a worker workspace has one captain")
    return errors


def _captain_errors(captains: list[dict]) -> list[str]:
    """Return the captain rules the schema cannot state: unique names and workspaces, safe names, absolute paths."""
    errors = [] if captains else ["$.captains: at least one captain is required"]
    names = [captain["name"] for captain in captains]
    if len({name.casefold() for name in names}) != len(names):
        errors.append(f"$.captains: captain names must be unique: {', '.join(names)}")
    errors.extend(_worker_errors(captains))
    for index, captain in enumerate(captains):
        errors.extend(_name_error(f"$.captains[{index}].name", captain["name"]))
        errors.extend(f"$.captains[{index}].{key}: {captain[key]!r} must be an absolute path"
                      for key in ("work_area", "inbox") if not os.path.isabs(captain[key]))
        if ("quartermaster" in captain) != ("quartermaster_inbox" in captain):
            command = f"set captains.{index}.quartermaster NAME captains.{index}.quartermaster_inbox PATH"
            errors.append(f"$.captains[{index}]: quartermaster and quartermaster_inbox must be set together: {command}")
        if "quartermaster" in captain:
            errors.extend(_name_error(f"$.captains[{index}].quartermaster", captain["quartermaster"]))
        if "quartermaster_inbox" in captain and not os.path.isabs(captain["quartermaster_inbox"]):
            errors.append(f"$.captains[{index}].quartermaster_inbox: "
                          f"{captain['quartermaster_inbox']!r} must be an absolute path")
    return errors


def _quartermaster_errors(quartermaster: dict) -> list[str]:
    """Return the quartermaster rules the schema cannot state: a safe name and absolute inbox paths."""
    errors = _name_error("$.quartermaster.name", quartermaster["name"])
    errors.extend(f"$.quartermaster.{key}: {quartermaster[key]!r} must be an absolute path"
                  for key in ("inbox", "operator_inbox") if not os.path.isabs(quartermaster[key]))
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


def budget_only(policy: dict) -> bool:
    """Return whether policy holds a quartermaster and no fleet (Fleet Budget, Budget-Only Policies)."""
    return "quartermaster" in policy and not policy.get("captains") and "admiral" not in policy


def crew_fleets(env: Mapping[str, str], home: Path, *, adopt: bool = False) -> list[tuple[str, Path]]:
    """Return the configured fleets that have a crew: budget-only policies are left out, and so counted by no
    one-fleet rule; an unreadable policy is kept so its reader still reports it."""
    found = []
    for name, directory in configured_fleets(env, home, adopt=adopt):
        try:
            raw = PolicyStore(directory).load()
        except FleetError:
            raw = {}
        if not budget_only(raw):
            found.append((name, directory))
    return found


def _filled(policy: dict) -> dict:
    """Return policy with a budget-only policy's missing fleet keys taken from their defaults."""
    if not budget_only(policy):
        return policy
    return {**copy.deepcopy(DEFAULT_POLICY), **policy}


def _semantic_errors(policy: dict) -> list[str]:
    """Return the rules the JSON Schema subset cannot state."""
    crewless = budget_only(policy) or armada_policy.admiral_only(policy)
    captains = [] if crewless else _captain_errors(armada_policy.captains(policy))
    errors = captains + armada_policy.errors(policy)
    hang_file = policy["hang_watch"]["file"]
    if not hang_file or Path(hang_file).name != hang_file:
        errors.append(f"$.hang_watch.file: {hang_file!r} must be a file name inside the policy directory")
    if "quartermaster" in policy:
        errors.extend(_quartermaster_errors(policy["quartermaster"]))
    if "quartermaster_captain" in policy:
        coord_captain = policy["quartermaster_captain"]
        captain_names = {captain["name"].casefold() for captain in policy["captains"]}
        if not is_safe_name(coord_captain.lower()):
            errors.append(f"$.quartermaster_captain: {coord_captain!r} must match [a-z][a-z0-9_-]{{0,31}}")
        elif coord_captain.casefold() not in captain_names:
            errors.append(f"$.quartermaster_captain: {coord_captain!r} must match a captain name in captains")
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
    data = _filled(fleet_terms.policy(plain_mapping(policy)))
    for section, key in IGNORED_SETTINGS:
        if isinstance(data.get(section), dict):
            data[section].pop(key, None)
    errors = [str(error) for error in schema_lite.iter_errors(data, policy_schema())]
    return errors or _semantic_errors(data)


def require_valid(policy: dict, source: str) -> dict:
    """Return policy as plain data with its schema defaults filled, or raise FleetError naming source when invalid."""
    policy = fleet_terms.policy(plain_mapping(policy))
    errors = policy_errors(policy)
    if errors:
        raise FleetError(f"invalid policy {source}: " + "; ".join(errors))
    policy = _filled(policy)
    policy["captains"] = armada_policy.captains(policy)
    return with_defaults(plain_mapping(policy))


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
            raise FleetError(f"no policy at {self.policy_path}; start with: set captains.0.work_area <absolute path>")
        return fleet_terms.policy(load_mapping(self.policy_path, reader=self._reader))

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
            atomic_write(self.policy_path,
                         dump_file(file_repair.schema_order(policy, policy_schema()), FLEET_MONITOR_POLICY))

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
    key = fleet_terms.key(key)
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
    key = fleet_terms.key(key)
    schema = _walk_schema(policy_schema(), key)
    kind = schema.get("type")
    if kind == "object":
        raise FleetError(f"{key} is a section; set one of its keys")
    if kind == "array":
        items = [item.strip() for item in raw.split(",") if item.strip()]
        if schema.get("items", {}).get("type") in {"number", "integer"}:
            return [_parse_scalar(item) for item in items]
        return items
    if kind == "string":
        return raw
    return _parse_scalar(raw)


def get_key(policy: dict, key: str) -> object:
    """Return the value at a dotted key."""
    key = fleet_terms.key(key)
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
    """Return the captain's default inbox from the work area's layout.inbox (R-FLEET-076)."""
    try:
        return str(fleet_config.load(env, Path(work_area), work_root=Path(work_area)).planned_inbox_dir(name))
    except fleet_config.FleetConfigError as error:
        raise FleetError(str(error)) from error


def board_path(policy: dict, config: fleet_config.FleetConfig) -> Path:
    """Return the board: work.todos under the work root when set, else {root}/_data/todos.yaml (R-FLEET-073)."""
    todos = policy["work"].get("todos")
    return config.require_work_root() / todos if todos else config.data_dir() / "todos.yaml"


def _first_unused(candidates: Iterator[str], used: set[str]) -> str:
    """Return the first candidate not in used; candidates must be endless."""
    return next(candidate for candidate in candidates if candidate not in used)


def new_captain(field: str, value: object, env: Mapping[str, str], existing: list | None = None) -> dict:
    """Return a new captains item seeded from its work_area; any other first field is refused.

    Pick the first unused name captain, captain2, ... and workspace w1, w2, ... that no existing
    captain uses, so a second captain is valid without further edits.
    """
    if field != "work_area" or not isinstance(value, str):
        raise FleetError("a new captain starts from its work_area: "
                         "set captains.<index>.work_area <absolute path> first")
    captains = [captain for captain in existing or [] if isinstance(captain, dict)]
    name = _first_unused((f"captain{n}" if n > 1 else "captain" for n in itertools.count(1)),
                         {str(captain.get("name")) for captain in captains})
    used = {str(captain.get("workspace_id")) for captain in captains}
    used.update(space for captain in captains for space in captain_spaces.listed(captain, "worker_workspace_id"))
    workspace = _first_unused((f"w{n}" for n in itertools.count(1)), used)
    return {"name": name, "work_area": value, "inbox": default_inbox(value, name, env),
            "workspace_id": workspace, "worker_workspace_id": [workspace]}


def _rename_captain(captain: dict, name: object, env: Mapping[str, str]) -> None:
    """Rename a captain; an inbox still at the old name's default follows the new name, a chosen one is kept."""
    work_area = str(captain.get("work_area", ""))
    inbox = captain.get("inbox")
    old_default = default_inbox(work_area, str(captain.get("name")), env)
    if isinstance(inbox, str) and Path(inbox).resolve() == Path(old_default).resolve():
        captain["inbox"] = default_inbox(work_area, str(name), env)
    captain["name"] = name


def _list_item(items: list, path: str, index: int, field: str, value: object, *, env: Mapping[str, str]) -> dict:
    """Return items[index], appending a new item when index is the next free slot.

    A new captain is seeded from its work_area; a new item of any other list starts empty, and the
    whole-policy validation after the edit names any required field still missing.
    """
    if index > len(items):
        raise FleetError(f"list index {index} is past the end; the next new item is {len(items)}")
    if index == len(items):
        items.append(new_captain(field, value, env, items) if path == "captains" else {})
    return items[index]


def set_key(policy: dict, key: str, value: object, env: Mapping[str, str]) -> dict:
    """Set a dotted key in policy, creating missing sections and list items; a new captain starts from work_area."""
    key = fleet_terms.key(key)
    kind = _walk_schema(policy_schema(), key).get("type")
    parts = key.split(".")
    if parts[-1].isdigit() or kind == "object":
        raise FleetError(f"{key} is not a single value; set one field, such as captains.0.name")
    node: dict = policy
    for index, part in enumerate(parts[:-1]):
        following = parts[index + 1]
        if part.isdigit():
            continue
        if following.isdigit():
            if not isinstance(node.get(part), list):
                node[part] = []
            path = ".".join(part for part in parts[:index + 1] if not part.isdigit())
            node = _list_item(node[part], path, int(following), parts[index + 2], value, env=env)
        else:
            if not isinstance(node.get(part), dict):
                node[part] = {}
            node = node[part]
    if parts[0] == "captains" and parts[-1] == "name" and len(parts) == 3:
        _rename_captain(node, value, env)
    else:
        node[parts[-1]] = value
    return policy


def _parent_schema(key: str) -> dict:
    """Return the schema of the section or list item that holds the last part of a dotted key."""
    parent = key.rpartition(".")[0]
    return _walk_schema(policy_schema(), parent) if parent else policy_schema()


def unset_key(policy: dict, key: str) -> bool:
    """Remove a dotted key, section, or list item from policy; return False when the policy does not hold it.

    A key the schema requires is refused, so validation never has to explain a missing required key.
    """
    key = fleet_terms.key(key)
    _walk_schema(policy_schema(), key)
    *parents, last = key.split(".")
    node: object = policy
    for part in parents:
        if isinstance(node, list) and part.isdigit() and int(part) < len(node):
            node = node[int(part)]
        elif isinstance(node, dict) and part in node:
            node = node[part]
        else:
            return False
    if isinstance(node, list) and last.isdigit():
        if int(last) >= len(node):
            return False
        del node[int(last)]
        return True
    if not isinstance(node, dict) or last not in node:
        return False
    if last in _parent_schema(key).get("required", []):
        raise FleetError(f"{key} is required and cannot be unset; change it with set")
    del node[last]
    return True


def render_wake_sample(policy: dict) -> str:
    """Return a sample wake file body from the policy's prompt overrides, for fleet-monitor-policy prompt."""
    body = WakeBody(reasons=["work-pending", "stall-likely:<agent>", "hourly-duties"],
                    board_blocked=["<task>: <blocker>"], duties=True, running_review=True)
    return render(body, policy.get("prompt") or {})

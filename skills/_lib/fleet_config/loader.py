"""Finding, layering, and validating fleet-config.yaml (spec: docs/specs/fleet-config.md, Discovery and Precedence).

An explicit --config or AGENT_FLEET_CONFIG file wins over the user-wide file.
The user-wide file wins whole over the tracked file.
"""

from __future__ import annotations

import importlib
import json
import os
from collections.abc import Mapping
from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import TextIO

from . import inboxes, lanes, layout, names
from .layout import FleetConfigError, FleetSelectionError

yaml_lite = importlib.import_module("yaml_lite")
config_paths = importlib.import_module("config_paths")
schema_lite = importlib.import_module("schema_lite")
SCHEMA_PATH = Path(__file__).resolve().parents[2] / "agent-fleet" / "references" / "fleet-config.schema.json"

CONFIG_NAME = "fleet-config.yaml"
LEGACY_NAME = "agent-kinds.yaml"
# Tracked files live only under agents/.
PLACES = ("agents",)
DEFAULTS = {"root": "agents", "agents_file": "{root}/{name}/AGENTS.md", "inbox": "{root}/{name}/_inbox/"}
KEY_NAMES = {"root": "root", "agents_file": "layout.agents_file", "inbox": "layout.inbox"}


@dataclass(frozen=True)
class FleetConfig:
    """The effective fleet configuration for one work root."""

    work_root: Path | None
    root: str = DEFAULTS["root"]
    agents_file: str = DEFAULTS["agents_file"]
    inbox: str = DEFAULTS["inbox"]
    kinds: dict = field(default_factory=dict)
    entries: dict = field(default_factory=dict)
    project_path: Path | None = None
    fleet_name: str | None = None

    def validate_layout(self, source: Path) -> None:
        """Apply the shared loader's root and template checks before using these paths."""
        _validate({key: getattr(self, key) for key in DEFAULTS}, dict.fromkeys(DEFAULTS, str(source)))

    def require_work_root(self) -> Path:
        """Return the work root, or raise FleetConfigError when none was found."""
        if self.work_root is None:
            raise FleetConfigError("no work root")
        return self.work_root

    def root_dir(self) -> Path:
        """Return the agent root under the work root, matching an existing directory in any case."""
        return self._contained(layout.resolve(self.require_work_root(), self.root))

    def _contained(self, path: Path) -> Path:
        """Refuse paths, including symlinks, outside the work root's agents directory."""
        boundary = layout.resolve(self.require_work_root(), "agents")
        if not boundary.resolve().is_relative_to(self.require_work_root().resolve()):
            raise FleetConfigError(f"{boundary} resolves outside the work root's agents directory")
        if not path.resolve().is_relative_to(boundary.resolve()):
            raise FleetConfigError(f"{path} resolves outside {boundary}")
        return path

    def data_dir(self) -> Path:
        """Return the fleet's shared records directory."""
        return self._contained(layout.resolve(self.root_dir(), "_data"))

    def worklog_dir(self) -> Path:
        """Return the directory holding the fleet's work log."""
        return self._contained(layout.resolve(self.data_dir(), "worklog"))

    def ensure_inbox(self, name: str, notes: TextIO | None = None, dry_run: bool = False) -> Path:
        """Complete a known agent's home and inbox, validating every path before any creation."""
        names.require_name(name)
        if not any(key.casefold() == name.casefold() for key in self.entries):
            raise FleetConfigError(f"unknown agent {name!r}; known: {', '.join(self.entries)}")
        home = self.home(name)
        inbox = self.inbox_dir(name)
        for path in (home, inbox, inbox / "read", inbox / ".gitignore"):
            self._contained(path)
        inboxes.complete(home, inbox, notes, dry_run)
        return inbox

    def ensure_agents(self, notes: TextIO | None = None, dry_run: bool = False) -> None:
        """Complete paths for every configured agent before a tool checks their homes."""
        for name in self.entries:
            self.ensure_inbox(name, notes, dry_run)

    def agents_file_path(self, name: str) -> Path:
        """Return the resolved AGENTS.md path of an agent."""
        names.require_name(name.lower())
        homes = [home for key, home in self.agents() if key.casefold() == name.casefold()]
        if homes:
            return self._contained(homes[0] / Path(self.agents_file).name)
        template = self._lane_template(self.agents_file, name)
        return self._contained(layout.resolve(self.require_work_root(), layout.expand(template, self.root, name)))

    def home(self, name: str) -> Path:
        """Return the agent's home: the directory part of its resolved agents file."""
        return self.agents_file_path(name).parent

    def inbox_dir(self, name: str) -> Path:
        """Return the resolved inbox directory of an agent."""
        names.require_name(name.lower())
        if self.inbox == DEFAULTS["inbox"]:
            return self._contained(layout.resolve(self.home(name), "_inbox"))
        template = self._lane_template(self.inbox, name)
        return self._contained(layout.resolve(self.require_work_root(), layout.expand(template, self.root, name)))

    def _lane_template(self, template: str, name: str) -> str:
        """Insert the discovered lane, or a configured missing home's lane, before the name component."""
        folder = self.lane_dir(name)
        declared = next((entry.get("lane") for key, entry in self.entries.items()
                         if key.casefold() == name.casefold()), None)
        lane = folder.name if folder else f"+{declared.lower()}" if declared else None
        if lane is None:
            return template
        parts = template.split("/")
        index = next((index for index, part in enumerate(parts)
                      if any(token in part for token in layout.NAME_TOKENS)), None)
        if index is not None:
            parts.insert(index, lane)
        return "/".join(parts)

    def canonical_name(self, name: str) -> str:
        """Return the agent name as its home is found on disk, or name itself when the home does not exist."""
        found = self.infer_agent(self.home(name))
        return found if found is not None and found.casefold() == name.casefold() else name

    def infer_agent(self, cwd: Path) -> str | None:
        """Return the agent whose home holds cwd, or None."""
        return layout.infer_name(self.require_work_root(), cwd, self.agents_file, self.root)

    def agents(self) -> list[tuple[str, Path]]:
        """Return (name, home) for every agent the layout finds."""
        return [(name, self._contained(home)) for name, home, _ in
                layout.discover(self.require_work_root(), self.agents_file, self.root)]

    def lane_dir(self, name: str) -> Path | None:
        """Return the lane folder captured at the template's name component, or None."""
        found = next((lane for key, _, lane in layout.discover(self.require_work_root(), self.agents_file, self.root)
                      if key.casefold() == name.casefold()), None)
        return self._contained(found) if found is not None else None

    def lane_problems(self, entries: dict | None = None, check_folders: bool = True) -> list[str]:
        """Return mismatches between configured agents and the folders on disk."""
        return lanes.problems(self, self.entries if entries is None else entries, check_folders)

    def message_agent(self, name: str) -> str:
        """Return the canonical agent address; a lane is never an address."""
        return lanes.message_agent(self, name)

    def instruction_paths(self, name: str, user: Path) -> list[Path]:
        """Return existing instruction files from least to most specific."""
        lane = self.lane_dir(name)
        paths = [user, self.require_work_root() / "AGENTS.md", self.root_dir() / "AGENTS.md"]
        if lane:
            paths.append(lane / "AGENTS.md")
        paths.append(self.agents_file_path(name))
        return list(dict.fromkeys(path for path in paths if path.is_file()))


def _read_mapping(path: Path) -> dict:
    """Parse the YAML mapping at path; an empty file is an empty mapping."""
    try:
        data = yaml_lite.load(path)
    except OSError as error:
        raise FleetConfigError(f"cannot read {path}: {error.strerror}") from error
    except yaml_lite.YamlLiteError as error:
        raise FleetConfigError(f"invalid YAML in {path}: {error}") from error
    if data is None:
        return {}
    if not isinstance(data, dict):
        raise FleetConfigError(f"{path} must hold a YAML mapping")
    return data


def _mapping(path: Path, key: str, value: object) -> dict:
    """Return value as a mapping, an absent value as an empty one; refuse any other type."""
    if not isinstance(value or {}, dict):
        raise FleetConfigError(f"{path}: {key} must be a mapping")
    return value or {}


def _schema() -> dict:
    """Return the shipped fleet-config schema."""
    try:
        schema = json.loads(SCHEMA_PATH.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as error:
        raise FleetConfigError(f"cannot read {SCHEMA_PATH}: {error}") from error
    if not isinstance(schema, dict):
        raise FleetConfigError(f"{SCHEMA_PATH} must hold a JSON object")
    return schema


def _schema_message(error: schema_lite.SchemaValidationError) -> str:
    """Return a configuration error that names the key, in the words the reader already uses."""
    message = error.message
    if message.startswith("additional property "):
        key = message.split("'", 2)[1]
        parent = error.path.removeprefix("$").lstrip(".")
        return f"unknown key {parent + '.' if parent else ''}{key}"
    leaf = error.path.rsplit(".", 1)[-1].removeprefix("$")
    if "is not of type object" in message:
        return f"{leaf} must be a mapping"
    if "is not of type string" in message or "shorter than" in message:
        name = KEY_NAMES.get(leaf, leaf)
        return f"{name} must be a non-empty string"
    return f"{error.path}: {message}"


def _check_schema(path: Path, data: dict) -> None:
    """Raise FleetConfigError when data breaks the fleet-config schema."""
    problems = [_schema_message(error) for error in schema_lite.iter_errors(data, _schema())]
    if problems:
        raise FleetConfigError(f"{path}: " + "; ".join(problems))


def _case_clash(path: Path, entries: dict) -> None:
    """Raise FleetConfigError when two agent names differ only in case."""
    folded: dict[str, str] = {}
    for name in entries:
        previous = folded.setdefault(name.casefold(), name)
        if previous != name:
            raise FleetConfigError(f"{path}: agents names differ only in case: {previous}, {name}")


def _check_names(entries: dict) -> None:
    """Validate every configured agent key and lane before either becomes a path."""
    for name, entry in entries.items():
        names.require_name(name)
        if "lane" in entry:
            names.require_name(entry["lane"])


def check_document(path: Path, data: dict) -> None:
    """Raise FleetConfigError when a fleet-config document breaks the schema or the case rule."""
    if not isinstance(data, dict):
        raise FleetConfigError(f"{path} must hold a YAML mapping")
    check_config_path(path)
    _check_schema(path, data)
    entries = data.get("agents") or {}
    if not isinstance(entries, dict):
        raise FleetConfigError(f"{path}: agents must be a mapping")
    _case_clash(path, entries)
    _check_names(entries)


def _select_fleet(path: Path, data: dict, fleet: str | None) -> tuple[dict, str | None]:
    """Select one fleets.yaml entry by name, defaulting only when exactly one exists."""
    if path.name != "fleets.yaml":
        return data, None
    fleets = data.get("fleets")
    if not isinstance(fleets, dict):
        raise FleetConfigError(f"{path}: fleets must be a mapping")
    fleet = fleet or (next(iter(fleets)) if len(fleets) == 1 else None)
    if fleet is None:
        raise FleetSelectionError(f"{path} holds fleets {', '.join(fleets)}; pass --fleet NAME")
    if fleet not in fleets or not isinstance(fleets[fleet], dict):
        raise FleetSelectionError(f"{path}: no fleet mapping for {fleet!r}; known: {', '.join(fleets)}")
    return fleets[fleet], fleet


def _layer(path: Path, project: bool = False, fleet: str | None = None) -> dict:
    """Return the settings one file sets as flat keys root, agents_file, inbox, kinds, and entries."""
    check_config_path(path)
    data = _read_mapping(path)
    data, fleet = _select_fleet(path, data, fleet)
    _check_schema(path, data)
    section = _mapping(path, "layout", data.get("layout"))
    settings = {**section, **({"root": data["root"]} if "root" in data else {})}
    entries = data.get("agents") or {}
    _case_clash(path, entries)
    _check_names(entries)
    return {**settings, "fleet_name": fleet, "kinds": _mapping(path, "kinds", data.get("kinds")),
            "entries": entries, "project": project}


def exclusive_file(directory: Path) -> Path:
    """Return the single-fleet path; refuse conflicting files or a multi-fleet write target."""
    single = layout.resolve(directory, CONFIG_NAME)
    multiple = layout.resolve(directory, "fleets.yaml")
    if single.exists() and multiple.exists():
        raise FleetConfigError(f"both {single} and {multiple} exist; keep only one")
    return multiple if multiple.exists() else single


def writable_path(config: FleetConfig) -> Path:
    """Return the selected file, refusing to create a single-fleet file beside fleets.yaml."""
    path = config.project_path or config.root_dir() / CONFIG_NAME
    selected = exclusive_file(path.parent)
    if selected.name == "fleets.yaml" and selected != path:
        raise FleetConfigError(f"{selected} exists; do not create {CONFIG_NAME} beside it")
    return path


def _first(directory: Path, name: str) -> Path | None:
    """Return the file name in the first of PLACES under directory that holds it, or None."""
    return next((path for place in PLACES if (path := layout.resolve(directory, f"{place}/{name}")).is_file()),
                None)


def _refuse_legacy(path: Path) -> None:
    """Refuse a removed legacy kinds file without parsing it or manufacturing identities."""
    raise FleetConfigError(f"legacy {path} is no longer supported; move its agent_kinds map into kinds in "
                           f"{CONFIG_NAME} and remove {LEGACY_NAME}")


def check_config_path(path: Path) -> None:
    """Refuse a removed legacy filename selected by any fleet configuration reader."""
    if path.name.casefold() == LEGACY_NAME:
        _refuse_legacy(path)


def check_legacy(work_root: Path, root: str = DEFAULTS["root"]) -> None:
    """Refuse legacy kinds files discovered at the work root or either agent root."""
    for relative in (LEGACY_NAME, f"agents/{LEGACY_NAME}", f"{root}/{LEGACY_NAME}"):
        path = layout.resolve(work_root, relative)
        if path.is_file():
            _refuse_legacy(path)


def _project_in(directory: Path) -> Path | None:
    """Return the tracked configuration file, refusing legacy files before any reader uses them."""
    for place in PLACES:
        exclusive_file(layout.resolve(directory, place))
    current = _first(directory, CONFIG_NAME) or _first(directory, "fleets.yaml")
    if current is not None or layout.resolve(directory, "agents").is_dir():
        check_legacy(directory)
    return current.resolve() if current is not None else None


def _walk(cwd: Path, root: str) -> tuple[Path | None, Path | None]:
    """Return the work root found walking up from cwd, and the configuration file it holds."""
    directories = (cwd, *cwd.parents)
    for directory in directories:
        # A config directly in agents/ belongs to its parent, even when an agent is also named agents.
        if directory.name.casefold() == "agents" and exclusive_file(directory).is_file():
            continue
        found = _project_in(directory)
        if found is not None:
            return directory.resolve(), found
        if layout.resolve(directory, root).is_dir():
            return directory.resolve(), None
    return None, None


def _validate(settings: dict, sources: dict) -> None:
    """Raise FleetConfigError naming the key and its file when an effective setting breaks the rules."""
    for key in DEFAULTS:
        try:
            relative = settings["root"]
            if key != "root":
                layout.check_template(KEY_NAMES[key], settings[key], agents_file=key == "agents_file")
                relative = layout.expand(settings[key], settings["root"], "agent")
            layout.check_inside(KEY_NAMES[key], relative)
        except FleetConfigError as error:
            raise FleetConfigError(f"fleet configuration ({sources[key]}): {error}") from error


def _named_file(flag: str | None, env: Mapping[str, str]) -> Path | None:
    """Return the file --config or AGENT_FLEET_CONFIG names, or None; refuse one that does not exist."""
    named = flag or env.get("AGENT_FLEET_CONFIG")
    if not named:
        return None
    path = Path(named).expanduser()
    if not path.is_file():
        raise FleetConfigError(f"fleet configuration {path} does not exist")
    check_config_path(path)
    return path.resolve()


def _named_work_root(path: Path, root: str) -> Path:
    """Return W for a named file at <W>/fleet-config.yaml or <W>/<root>/fleet-config.yaml."""
    parts = [part.casefold() for part in Path(root).parts]
    parent = path.parent
    if parent.name.casefold() == "agents":
        return parent.parent
    if len(parent.parts) > len(parts) and [part.casefold() for part in parent.parts[-len(parts):]] == parts:
        return parent.parents[len(parts) - 1]
    return parent


def _user_file(env: Mapping[str, str]) -> Path | None:
    """Return the user-wide file without parsing an unselected configuration.

    The file is ~/.config/agent-fleet/fleet-config.yaml (docs/specs/config-paths.md).
    """
    if not (env.get("XDG_CONFIG_HOME", "").strip() or env.get("HOME", "").strip()):
        return None
    directory = config_paths.folder(env)
    user = exclusive_file(directory)
    return user if user.is_file() else None


def _locate(env: Mapping[str, str], cwd: Path, work_root: Path | None, layers: list[tuple[Path, dict]], *,
            flag: str | None) -> tuple[Path | None, Path | None, bool, Path | None]:
    """Return the work root, its file, whether AGENT_WORK_ROOT named it, and an explicit configuration file."""
    named = _named_file(flag, env)
    root = layers[0][1].get("root", DEFAULTS["root"]) if layers else DEFAULTS["root"]
    from_env = work_root is None and bool(env.get("AGENT_WORK_ROOT"))
    if work_root is not None or from_env:
        work_root = Path(work_root or env["AGENT_WORK_ROOT"]).expanduser().resolve()
        found = _project_in(work_root)
    else:
        work_root, found = _walk(cwd, root)
    if named is not None:
        found = named
    return work_root, found, from_env, named


def _apply_layers(layers: list[tuple[Path, dict]]) -> tuple[dict, dict, dict, dict, Path | None]:
    """Merge layers over the defaults. A project layer supplies the agents map; a user layer cannot."""
    settings, sources, kinds = dict(DEFAULTS), dict.fromkeys(DEFAULTS, "built-in defaults"), {}
    entries: dict = {}
    project_path = None
    for path, layer in layers:
        kinds.update(layer.pop("kinds"))
        if layer.pop("project"):
            entries = layer.pop("entries")
            project_path = path
        else:
            layer.pop("entries")
        settings.update(layer)
        sources.update(dict.fromkeys(layer, str(path)))
    return settings, sources, kinds, entries, project_path


def load(env: Mapping[str, str], cwd: Path, flag: str | None = None,
         work_root: Path | None = None) -> FleetConfig:
    """Return the effective fleet configuration; raise FleetConfigError on a missing named file or bad value.

    work_root, when given, is a known work root such as a lead's work_area; otherwise AGENT_WORK_ROOT, else the walk.
    """
    named = _named_file(flag, env)
    user_path = _user_file(env)
    user = ((user_path, _layer(user_path, project=True, fleet=env.get("FLEET_MONITOR_FLEET")))
            if user_path is not None and named is None else None)
    layers = [user] if user is not None else []
    work_root, found, from_env, named = _locate(env, cwd, work_root, layers, flag=flag)
    if found is not None and (user is None or named is not None):
        selected = _layer(found, project=True, fleet=env.get("FLEET_MONITOR_FLEET"))
        layers = [(found, selected)]
    settings, sources, kinds, entries, project_path = _apply_layers(layers)
    _validate(settings, sources)
    if work_root is None and named is not None:
        work_root = _named_work_root(named, settings["root"])
    if from_env and not layout.resolve(work_root, settings["root"]).is_dir():
        raise FleetConfigError(f"AGENT_WORK_ROOT={env['AGENT_WORK_ROOT']} holds no {settings['root']}/ directory")
    if work_root is not None:
        check_legacy(work_root, settings["root"])
    config = FleetConfig(work_root, settings["root"], settings["agents_file"], settings["inbox"], kinds,
                         entries, project_path, settings.get("fleet_name"))
    return replace(config, entries=lanes.derived_entries(config)) if work_root is not None and entries else config


def prepare_inbox(inbox: Path, env: Mapping[str, str] | None = None) -> Path:
    """Complete a known agent's inbox before a path-based write; retain separate operator inbox paths."""
    config = load(os.environ if env is None else env, inbox)
    if config.work_root is None:
        if any(parent.name.casefold() == "agents" for parent in inbox.parents):
            raise FleetConfigError(f"unknown agent inbox {inbox}; no fleet configuration")
        return inbox
    for name in config.entries:
        if str(config.inbox_dir(name).resolve()).casefold() == str(inbox.resolve()).casefold():
            return config.ensure_inbox(name)
    boundary = layout.resolve(config.require_work_root(), "agents")
    paths = (inbox.absolute(), inbox.resolve())
    boundaries = (boundary.absolute(), boundary.resolve())
    if any(Path(str(path).casefold()).is_relative_to(Path(str(root).casefold()))
           for path in paths for root in boundaries):
        raise FleetConfigError(f"unknown agent inbox {inbox}; known agents: {', '.join(config.entries)}")
    return inbox

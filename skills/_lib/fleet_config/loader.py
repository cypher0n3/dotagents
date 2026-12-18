"""Finding, layering, and validating fleet-config.yaml (spec: docs/specs/fleet-config.md, Discovery and Precedence).

The project file is the --config flag, then AGENT_FLEET_CONFIG, then the file found in the work root. It merges
key by key over the user-wide file under $XDG_CONFIG_HOME, which merges over the built-in defaults.
"""

from __future__ import annotations

import importlib
import json
from collections.abc import Mapping
from dataclasses import dataclass, field
from pathlib import Path

from . import layout
from .layout import FleetConfigError

yaml_lite = importlib.import_module("yaml_lite")
config_paths = importlib.import_module("config_paths")
schema_lite = importlib.import_module("schema_lite")
SCHEMA_PATH = Path(__file__).resolve().parents[2] / "agent-fleet" / "references" / "fleet-config.schema.json"

CONFIG_NAME = "fleet-config.yaml"
LEGACY_NAME = "agent-kinds.yaml"
# The two places a work root holds its configuration; agent_files is literal, not the configured root.
PLACES = (".", "agent_files")
DEFAULTS = {"root": "agent_files", "agents_file": "{root}/{Name}/AGENTS.md", "inbox": "{root}/_inbox/{name}/"}
KEY_NAMES = {"root": "root", "agents_file": "layout.agents_file", "inbox": "layout.inbox"}


@dataclass(frozen=True)
class FleetConfig:
    """The effective fleet configuration for one work root."""

    work_root: Path | None
    root: str = DEFAULTS["root"]
    agents_file: str = DEFAULTS["agents_file"]
    inbox: str = DEFAULTS["inbox"]
    kinds: dict = field(default_factory=dict)
    warnings: tuple[str, ...] = ()
    entries: dict = field(default_factory=dict)
    project_path: Path | None = None

    def require_work_root(self) -> Path:
        """Return the work root, or raise FleetConfigError when none was found."""
        if self.work_root is None:
            raise FleetConfigError("no work root")
        return self.work_root

    def root_dir(self) -> Path:
        """Return the agent root under the work root, matching an existing directory in any case."""
        return layout.resolve(self.require_work_root(), self.root)

    def agents_file_path(self, name: str) -> Path:
        """Return the resolved AGENTS.md path of an agent."""
        return layout.resolve(self.require_work_root(), layout.expand(self.agents_file, self.root, name))

    def home(self, name: str) -> Path:
        """Return the agent's home: the directory part of its resolved agents file."""
        return self.agents_file_path(name).parent

    def inbox_dir(self, name: str) -> Path:
        """Return the resolved inbox directory of an agent."""
        return layout.resolve(self.require_work_root(), layout.expand(self.inbox, self.root, name))

    def canonical_name(self, name: str) -> str:
        """Return the agent name as its home is found on disk, or name itself when the home does not exist."""
        found = self.infer_agent(self.home(name))
        return found if found is not None and found.casefold() == name.casefold() else name

    def infer_agent(self, cwd: Path) -> str | None:
        """Return the agent whose home holds cwd, or None."""
        return layout.infer_name(self.require_work_root(), cwd, self.agents_file, self.root)

    def agents(self) -> list[tuple[str, Path]]:
        """Return (name, home) for every agent the layout finds."""
        return layout.discover(self.require_work_root(), self.agents_file, self.root)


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


def check_document(path: Path, data: dict) -> None:
    """Raise FleetConfigError when a fleet-config document breaks the schema or the case rule."""
    if not isinstance(data, dict):
        raise FleetConfigError(f"{path} must hold a YAML mapping")
    _check_schema(path, data)
    entries = data.get("agents") or {}
    if not isinstance(entries, dict):
        raise FleetConfigError(f"{path}: agents must be a mapping")
    _case_clash(path, entries)


def _layer(path: Path, legacy: bool, project: bool = False) -> dict:
    """Return the settings one file sets as flat keys root, agents_file, inbox, kinds, and entries."""
    data = _read_mapping(path)
    if legacy:
        return {"kinds": _mapping(path, "agent_kinds", data.get("agent_kinds")), "entries": {}, "project": False}
    _check_schema(path, data)
    if not project and "agents" in data:
        raise FleetConfigError(f"{path}: agents is not allowed in the user-wide file")
    section = _mapping(path, "layout", data.get("layout"))
    settings = {**section, **({"root": data["root"]} if "root" in data else {})}
    entries = data.get("agents") or {}
    _case_clash(path, entries)
    return {**settings, "kinds": _mapping(path, "kinds", data.get("kinds")), "entries": entries, "project": project}


def _first(directory: Path, name: str) -> Path | None:
    """Return the file name in the first of PLACES under directory that holds it, or None."""
    return next((directory / place / name for place in PLACES if (directory / place / name).is_file()), None)


def _project_in(directory: Path, legacy: bool) -> tuple[Path, bool] | None:
    """Return the configuration file a work root holds and whether it is the legacy file, or None."""
    current = _first(directory, CONFIG_NAME)
    old = _first(directory, LEGACY_NAME) if legacy else None
    if current is not None and old is not None:
        raise FleetConfigError(f"both {current} and {old} exist; move the agent_kinds map into kinds of "
                               f"{CONFIG_NAME} and delete {LEGACY_NAME}")
    if current is not None:
        return current.resolve(), False
    return (old.resolve(), True) if old is not None else None


def _walk(cwd: Path, legacy: bool, root: str) -> tuple[Path | None, tuple[Path, bool] | None]:
    """Return the work root found walking up from cwd, and the configuration file it holds."""
    directories = (cwd, *cwd.parents)
    for directory in directories:
        # A file inside agent_files/ belongs to the directory above, which finds it at its agent_files place.
        found = None if directory.name == PLACES[1] else _project_in(directory, legacy)
        if found is not None:
            return directory.resolve(), found
    return next(((directory.resolve(), None) for directory in directories if (directory / root).is_dir()),
                (None, None))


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
    return path.resolve()


def _named_work_root(path: Path, root: str) -> Path:
    """Return W for a named file at <W>/fleet-config.yaml or <W>/<root>/fleet-config.yaml."""
    parts = [part.casefold() for part in Path(root).parts]
    parent = path.parent
    if len(parent.parts) > len(parts) and [part.casefold() for part in parent.parts[-len(parts):]] == parts:
        return parent.parents[len(parts) - 1]
    return parent


def _user_layer(env: Mapping[str, str]) -> tuple[Path, dict] | None:
    """Return the user-wide file and its layer, or None when that file is absent.

    The file is ~/.config/agent-fleet/fleet-config.yaml (docs/specs/config-paths.md).
    """
    if not (env.get("XDG_CONFIG_HOME", "").strip() or env.get("HOME", "").strip()):
        return None
    user = config_paths.folder(env) / CONFIG_NAME
    return (user, _layer(user, False)) if user.is_file() else None


def _locate(env: Mapping[str, str], cwd: Path, work_root: Path | None, layers: list[tuple[Path, dict]], *,
            flag: str | None, legacy: bool) -> tuple[Path | None, tuple[Path, bool] | None, bool, Path | None]:
    """Return the work root, its file, whether AGENT_WORK_ROOT named it, and an explicit configuration file."""
    named = _named_file(flag, env)
    root = layers[0][1].get("root", DEFAULTS["root"]) if layers else DEFAULTS["root"]
    from_env = work_root is None and bool(env.get("AGENT_WORK_ROOT"))
    if work_root is not None or from_env:
        work_root = Path(work_root or env["AGENT_WORK_ROOT"]).expanduser().resolve()
        found = _project_in(work_root, legacy)
    else:
        work_root, found = _walk(cwd, legacy, root)
    if named is not None:
        found = (named, False)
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


def _legacy_warning(found: tuple[Path, bool] | None) -> tuple[str, ...]:
    """Return the deprecation warning for a legacy kinds file, or none."""
    if found is None or not found[1]:
        return ()
    return (f"deprecated: {found[0]} is the legacy {LEGACY_NAME}; move its agent_kinds map into kinds of "
            f"{CONFIG_NAME}",)


def load(env: Mapping[str, str], cwd: Path, flag: str | None = None, work_root: Path | None = None,
         legacy: bool = True) -> FleetConfig:
    """Return the effective fleet configuration; raise FleetConfigError on a missing named file or bad value.

    work_root, when given, is a known work root such as a lead's work_area; otherwise AGENT_WORK_ROOT, else the walk.
    legacy=False ignores the legacy kinds file, for readers that do not use kinds.
    """
    user = _user_layer(env)
    layers = [user] if user is not None else []
    work_root, found, from_env, named = _locate(env, cwd, work_root, layers, flag=flag, legacy=legacy)
    if found is not None:
        layers.append((found[0], _layer(found[0], found[1], project=not found[1])))
    settings, sources, kinds, entries, project_path = _apply_layers(layers)
    _validate(settings, sources)
    if work_root is None and named is not None:
        work_root = _named_work_root(named, settings["root"])
    if from_env and not (work_root / settings["root"]).is_dir():
        raise FleetConfigError(f"AGENT_WORK_ROOT={env['AGENT_WORK_ROOT']} holds no {settings['root']}/ directory")
    return FleetConfig(work_root, settings["root"], settings["agents_file"], settings["inbox"], kinds,
                       _legacy_warning(found), entries, project_path)

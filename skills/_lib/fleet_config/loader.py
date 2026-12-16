"""Finding, layering, and validating fleet-config.yaml (spec: docs/specs/fleet-config.md, Discovery and Precedence).

The project file is the --config flag, then AGENT_FLEET_CONFIG, then the file found in the work root. It merges
key by key over the user-wide file under $XDG_CONFIG_HOME, which merges over the built-in defaults.
"""

from __future__ import annotations

import importlib
from collections.abc import Mapping
from dataclasses import dataclass, field
from pathlib import Path

from . import layout
from .layout import FleetConfigError

yaml_lite = importlib.import_module("yaml_lite")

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

    def require_work_root(self) -> Path:
        """Return the work root, or raise FleetConfigError when none was found."""
        if self.work_root is None:
            raise FleetConfigError("no work root")
        return self.work_root

    def root_dir(self) -> Path:
        """Return the agent root directory under the work root."""
        return self.require_work_root() / self.root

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


def _unknown(path: Path, prefix: str, data: dict, known: set[str]) -> None:
    """Refuse the first key of data outside known, named with prefix as written in the file."""
    unknown = sorted(set(data) - known)
    if unknown:
        raise FleetConfigError(f"{path}: unknown key {prefix}{unknown[0]}")


def _layer(path: Path, legacy: bool) -> dict:
    """Return the settings one file sets as flat keys root, agents_file, inbox, and kinds."""
    data = _read_mapping(path)
    if legacy:
        return {"kinds": _mapping(path, "agent_kinds", data.get("agent_kinds"))}
    _unknown(path, "", data, {"root", "layout", "kinds"})
    section = _mapping(path, "layout", data.get("layout"))
    _unknown(path, "layout.", section, {"agents_file", "inbox"})
    settings = {**section, **({"root": data["root"]} if "root" in data else {})}
    for key, value in settings.items():
        if not isinstance(value, str) or not value:
            raise FleetConfigError(f"{path}: {KEY_NAMES[key]} must be a non-empty string")
    return {**settings, "kinds": _mapping(path, "kinds", data.get("kinds"))}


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


def load(env: Mapping[str, str], cwd: Path, flag: str | None = None, work_root: Path | None = None,
         legacy: bool = True) -> FleetConfig:
    """Return the effective fleet configuration; raise FleetConfigError on a missing named file or bad value.

    work_root, when given, is a known work root such as a lead's work_area; otherwise AGENT_WORK_ROOT, else the walk.
    legacy=False ignores the legacy kinds file, for readers that do not use kinds.
    """
    xdg = env.get("XDG_CONFIG_HOME") or (str(Path(env["HOME"]) / ".config") if env.get("HOME") else "")
    user = Path(xdg) / "agent-fleet" / CONFIG_NAME if xdg else None
    layers = [(user, _layer(user, False))] if user is not None and user.is_file() else []
    named = _named_file(flag, env)
    from_env = work_root is None and bool(env.get("AGENT_WORK_ROOT"))
    if work_root is not None or from_env:
        work_root = Path(work_root or env["AGENT_WORK_ROOT"]).expanduser().resolve()
        found = _project_in(work_root, legacy)
    else:
        work_root, found = _walk(cwd, legacy, layers[0][1].get("root", DEFAULTS["root"]) if layers
                                 else DEFAULTS["root"])
    found = (named, False) if named is not None else found
    if found is not None:
        layers.append((found[0], _layer(*found)))
    settings, sources, kinds = dict(DEFAULTS), dict.fromkeys(DEFAULTS, "built-in defaults"), {}
    for path, layer in layers:
        kinds.update(layer.pop("kinds"))
        settings.update(layer)
        sources.update(dict.fromkeys(layer, str(path)))
    _validate(settings, sources)
    if work_root is None and named is not None:
        work_root = _named_work_root(named, settings["root"])
    if from_env and not (work_root / settings["root"]).is_dir():
        raise FleetConfigError(f"AGENT_WORK_ROOT={env['AGENT_WORK_ROOT']} holds no {settings['root']}/ directory")
    warnings = (f"deprecated: {found[0]} is the legacy {LEGACY_NAME}; move its agent_kinds map into kinds of "
                f"{CONFIG_NAME}",) if found is not None and found[1] else ()
    return FleetConfig(work_root, settings["root"], settings["agents_file"], settings["inbox"], kinds, warnings)

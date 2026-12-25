"""Agent entries, the backend registry, and the backend section of review wakes (No-Idle Protocol).

Lane limits inform; agent allocations are enforced at seat start (R-FLEET-054, R-FLEET-194).
Whether an agent is local comes from its entry, not from the policy (R-FLEET-052, R-FLEET-137).
"""

from __future__ import annotations

import http.client
import json
import math
import os
import re
import time
from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass, field
from pathlib import Path
from urllib.parse import urlsplit

from fleet_config import unique_named

from . import backend_allocation, config_paths, fleet_config, schema_lite
from .errors import FleetError
from .paths import REFERENCES, new_place, note_moved
from .yamlio import load_mapping, plain_mapping

REGISTRY_SCHEMA_SOURCE = REFERENCES / "backend-registry-schema.yaml"
REGISTRY_FILE = "backends.yaml"
DEFAULT_TIMEOUT_SECONDS = 3
WAKE_HEADING = ("Backends: do not dispatch past a limit. Count your subagents. "
                "With no spare thread, leave ready work queued; that is not idleness.")
MAX_NOTES_LENGTH = 500
COMPONENT = "fleet-monitor"
UNREADABLE = "backend registry unreadable"
MAX_BODY_BYTES = 1024 * 1024
CHUNK_BYTES = 65536
# Failures a load read may raise that stand for load unknown rather than a stopped tick.
READ_FAILURES = (OSError, ValueError, KeyError, TypeError, AttributeError, http.client.HTTPException)
SAMPLE = re.compile(r"([A-Za-z_:][A-Za-z0-9_:]*)(\{[^}]*\})?\s+(\S+)")

# A fetcher takes a URL and a timeout in seconds and returns the body of a success response, or raises OSError.
Fetch = Callable[[str, float], bytes]


@dataclass(frozen=True)
class SeatView:
    """What matching needs from one seat: its herdr name, kind, state, and model when it can be read."""

    name: str
    kind: str
    state: str
    model: str | None = None


def registry_schema() -> dict:
    """Return the backend registry JSON Schema from the skill reference."""
    return plain_mapping(load_mapping(REGISTRY_SCHEMA_SOURCE))


def _backend_errors(index: int, backend: dict) -> list[str]:
    """Return the backend rules the schema cannot state."""
    where = f"$.backends[{index}]"
    errors: list[str] = []
    kind = backend.get("type")
    if kind == "local":
        if "endpoint" not in backend:
            errors.append(f"{where}.endpoint: required for local backends")
        else:
            errors.extend(f"{where}.endpoint: {problem}" for problem in endpoint_problems(backend["endpoint"]))
        if not backend.get("models"):
            errors.append(f"{where}.models: at least one model is required for local backends")
        if "kinds" in backend:
            errors.append(f"{where}.kinds: not allowed for local backends")
        load = backend.get("load") or {}
        if load.get("kind") == "prometheus" and not load.get("metric"):
            errors.append(f"{where}.load: kind prometheus requires metric")
    elif kind == "cloud":
        for forbidden in ("endpoint", "models", "load"):
            if forbidden in backend:
                errors.append(f"{where}.{forbidden}: not allowed for cloud backends")
    notes = backend.get("notes")
    if isinstance(notes, str) and len(notes) > MAX_NOTES_LENGTH:
        errors.append(f"{where}.notes: must be at most {MAX_NOTES_LENGTH} characters")
    holders = [limit["holder"] for limit in backend.get("lane_limits") or []]
    if len(set(holders)) != len(holders):
        errors.append(f"{where}.lane_limits: holders must be unique")
    return errors


def endpoint_problems(endpoint: str) -> list[str]:
    """Return why an endpoint is not an http or https URL with a host and a valid port."""
    try:
        parts = urlsplit(endpoint)
        port = parts.port
    except ValueError as error:
        return [f"{endpoint!r} is not a valid URL: {error}"]
    if parts.scheme not in ("http", "https") or not parts.hostname:
        return [f"{endpoint!r} must be an http or https URL with a host"]
    if port is not None and port < 1:
        return [f"{endpoint!r} has port 0"]
    return []


def registry_errors(registry: object) -> list[str]:
    """Return every way registry content, untrusted input, breaks the schema or its extra rules."""
    errors = [str(error) for error in schema_lite.iter_errors(registry, registry_schema())]
    if errors or not isinstance(registry, dict):
        return errors
    backends = registry["backends"]
    names = [backend["name"] for backend in backends]
    if len(set(names)) != len(names):
        errors.append("$.backends: names must be unique")
    for index, backend in enumerate(backends):
        errors.extend(_backend_errors(index, backend))
    return errors


# The configured registry paths whose old-path note this process has written.
_NOTED_POLICY_PATHS: set[str] = set()


def default_registry_path(env: Mapping[str, str], home: Path | None = None) -> Path:
    """Return the host-shared backend registry, ~/.config/agent-fleet/backends.yaml (docs/specs/config-paths.md)."""
    return config_paths.folder(env, home) / REGISTRY_FILE


def registry_path(policy: dict, env: Mapping[str, str], home: Path | None = None) -> Path:
    """Return backends.registry with ~ expanded, else the host-shared backends.yaml.

    A configured path inside an old fleet folder is read where the file is now, without moving anything.
    Once the file is at its new place, a note names
    the path to put in the policy instead, once per process (docs/specs/config-paths.md).
    """
    configured = (policy.get("backends") or {}).get("registry")
    if not configured:
        return default_registry_path(env, home)
    path = Path(os.path.expanduser(configured))
    moved = new_place(path, env, home)
    read = path if moved is None else config_paths.locate(path, moved)
    if read != path and read.exists():
        _note_policy_path(configured, path, read)
    return read


def _note_policy_path(configured: str, path: Path, read: Path) -> None:
    """Name, once per process, the path to put in the policy in place of an old one whose file is now elsewhere."""
    if configured not in _NOTED_POLICY_PATHS and note_moved(
            f"policy key backends.registry names {path}, an old path; set it to {read}") is not False:
        _NOTED_POLICY_PATHS.add(configured)


def load_registry(path: Path) -> list[dict]:
    """Return the validated registry's backends, or raise FleetError naming the path."""
    registry = plain_mapping(load_mapping(path))
    errors = registry_errors(registry)
    if errors:
        raise FleetError(f"invalid backend registry {path}: " + "; ".join(errors))
    return registry["backends"]


def work_area_entries(env: Mapping[str, str], work_area: str) -> tuple[dict, str | None]:
    """Return one work area's agents map, or ({}, error) when its project file is missing or invalid.

    A valid file with an empty map is ({}, None). A missing file's error starts with 'no fleet-config.yaml'.
    """
    root = Path(work_area)
    try:
        config = fleet_config.load(env, root, work_root=root)
    except fleet_config.FleetConfigError as error:
        return {}, str(error)
    return config_entries(config, work_area)


def config_entries(config: fleet_config.FleetConfig, work_area: str) -> tuple[dict, str | None]:
    """Return a loaded configuration's agents map under work_area_entries' rule for a missing project file."""
    if config.project_path is None:
        return {}, f"no {fleet_config.CONFIG_NAME} for {work_area}"
    return dict(config.entries), None


def entry_backend(entry: object) -> str | None:
    """Return the backend name on an agent entry (local or cloud), or None when absent."""
    if not isinstance(entry, dict):
        return None
    backend = entry.get("backend")
    if isinstance(backend, list):
        return backend[0] if len(backend) == 1 else None
    return str(backend) if backend else None


def local_backend(entry: object, registry: Iterable[dict] | None) -> str | None:
    """Return the backend that makes this entry local, or None when it counts as cloud (R-FLEET-052).

    This is the only function that decides local or cloud: an entry counts as local only when
    its `backend` names a readable `local` entry in the registry.
    """
    backend = entry_backend(entry)
    if backend is None or registry is None:
        return None
    for item in registry:
        if isinstance(item, dict) and item.get("name") == backend:
            return backend if item.get("type") == "local" else None
    return None


def agent_entry(env: Mapping[str, str], policy: dict, name: str) -> dict | None:
    """Return the named agent's entry, or None when no readable project file contains the name.

    The first captain whose file contains the name, compared case-insensitively, decides.
    A missing or invalid file is skipped.
    """
    for captain in policy["captains"]:
        entries, error = work_area_entries(env, captain["work_area"])
        if error:
            continue
        key = unique_named(entries, name, error=FleetError)
        if key is not None and isinstance(entries[key], dict):
            return entries[key]
    return None


def agent_backend(env: Mapping[str, str], policy: dict, name: str,
                  registry: Iterable[dict] | None = None) -> str | None:
    """Return the local backend on the named agent's entry, or None when it counts as cloud (R-FLEET-052)."""
    return local_backend(agent_entry(env, policy, name), registry)


def entry_backend_problems(policy: dict, registry: Iterable[dict], path: Path, env: Mapping[str, str]) -> list[str]:
    """Return invalid entry files and entries whose backend the registry does not hold (R-FLEET-137).

    A missing project file has no entries to report.
    """
    registry = list(registry)
    problems: list[str] = []
    for captain in policy["captains"]:
        problems.extend(_captain_backend_problems(captain, registry, path, env))
    return problems


def _captain_backend_problems(captain: dict, registry: list[dict], path: Path, env: Mapping[str, str]) -> list[str]:
    """Return one captain's invalid-file or unknown-backend problems."""
    entries, error = work_area_entries(env, captain["work_area"])
    if error:
        return [] if error.startswith(f"no {fleet_config.CONFIG_NAME}") else [error]
    known = {item["name"] for item in registry}
    problems = []
    for name, entry in entries.items():
        try:
            wanted = backend_allocation.candidates(entry, registry)
        except FleetError as problem:
            problems.append(f"{name}: {problem}")
            continue
        for backend in wanted:
            if backend not in known:
                problems.append(f"{name} names backend {backend} not in {path}")
    return problems


def _read_body(response: http.client.HTTPResponse, connection: http.client.HTTPConnection, deadline: float) -> bytes:
    """Read at most MAX_BODY_BYTES before the deadline; a larger or slower body raises OSError."""
    body = b""
    while True:
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            raise TimeoutError("load read passed its deadline")
        if connection.sock is not None:
            connection.sock.settimeout(remaining)
        chunk = response.read(CHUNK_BYTES)
        if not chunk:
            return body
        body += chunk
        if len(body) > MAX_BODY_BYTES:
            raise OSError(f"response body over {MAX_BODY_BYTES} bytes")


def fetch_url(url: str, timeout: float) -> bytes:
    """GET an http or https URL with no credentials within one whole-request deadline and return the body.

    Anything but a 2xx, a body over MAX_BODY_BYTES, or passing the deadline raises OSError.
    DNS resolution is not covered by the deadline: http.client resolves the host name with a blocking
    getaddrinfo call that no socket timeout bounds.
    """
    deadline = time.monotonic() + timeout
    parts = urlsplit(url)
    connections = {"http": http.client.HTTPConnection, "https": http.client.HTTPSConnection}
    if parts.scheme not in connections or not parts.hostname:
        raise OSError(f"unsupported URL scheme {parts.scheme!r}")
    target = parts.path or "/"
    if parts.query:
        target += f"?{parts.query}"
    connection = connections[parts.scheme](parts.hostname, parts.port, timeout=timeout)
    try:
        connection.request("GET", target)
        response = connection.getresponse()
        if not 200 <= response.status < 300:
            raise OSError(f"HTTP {response.status}")
        return _read_body(response, connection, deadline)
    except http.client.HTTPException as error:
        raise OSError(str(error)) from error
    finally:
        connection.close()


def parse_prometheus(text: str, metric: str) -> float | None:
    """Return the value of the first sample named metric in a Prometheus text exposition, or None."""
    for line in text.splitlines():
        match = SAMPLE.match(line.strip())
        if match and match.group(1) == metric:
            try:
                value = float(match.group(3))
            except ValueError:
                return None
            return value if math.isfinite(value) and value >= 0 else None
    return None


def parse_ollama_ps(text: str) -> int | None:
    """Return the number of entries in an Ollama /api/ps models list, or None."""
    try:
        data = json.loads(text)
    except json.JSONDecodeError:
        return None
    models = data.get("models") if isinstance(data, dict) else None
    return len(models) if isinstance(models, list) else None


def read_load(backend: dict, fetch: Fetch, timeout: float) -> float | None:
    """Return the backend's live load, or None for load unknown; no failure stops the wake."""
    load = backend.get("load")
    if not load:
        return None
    try:
        text = fetch(backend["endpoint"].rstrip("/") + load["path"], timeout).decode("utf-8")
    except (OSError, ValueError):
        return None
    if load["kind"] == "prometheus":
        return parse_prometheus(text, load["metric"])
    return parse_ollama_ps(text)


def lane_limit(backend: dict, holders: list[str]) -> int | None:
    """Return the limit of the first holder name that has a lane_limits entry, or None."""
    limits = {limit["holder"]: limit["lanes"] for limit in backend.get("lane_limits") or []}
    return next((limits[holder] for holder in holders if holder in limits), None)


def _number(value: float) -> str:
    """Return a load as an integer when it is whole, else in its shortest form."""
    return str(int(value)) if value == int(value) else f"{value:g}"


def _load_phrase(backend: dict, load: float | None) -> str:
    if (backend.get("load") or {}).get("kind") == "ollama_ps":
        return "load unknown" if load is None else f"load unknown ({_number(load)} models loaded)"
    return "load unknown" if load is None else f"load {_number(load)} of {backend['lanes']}"


def backend_line(backend: dict, load: float | None, seats: list[SeatView], limit: int | None, *,
                 counts_known: bool = True) -> str:
    """Return one backend line; it never names the endpoint or notes (R-FLEET-055, R-FLEET-145)."""
    working = working_count(seats) if counts_known else None
    limit_phrase = "no limit" if limit is None else f"limit {limit}"
    total = backend_allocation.count_live(seats, {seat.name.casefold(): backend["name"] for seat in seats}).get(
        backend["name"], 0) if counts_known else "unknown"
    agents_phrase = f"agents {total} ({'unknown' if working is None else working} working)"
    if local_backend({"backend": backend["name"]}, [backend]) is None:
        line = f"  {backend['name']}: status {backend['status']}, {agents_phrase}, {limit_phrase}"
    else:
        line = (f"  {backend['name']}: status {backend['status']}, {_load_phrase(backend, load)}, "
                f"{agents_phrase}, {limit_phrase}")
    if limit is not None and working is not None and working > limit:
        return f"{line} OVER LIMIT"
    if limit is None or backend["status"] != "available":
        return line
    spare = "unknown" if working is None else max(0, limit - working)
    return f"{line}, spare {spare}"


def working_count(seats: list[SeatView]) -> int | None:
    """Return unknown when a live agent's working state cannot be read."""
    if any(seat.state not in {"working", "idle", "done", "blocked"} for seat in seats):
        return None
    return sum(1 for seat in seats if seat.state == "working")


def unassigned_line(seats: list[SeatView]) -> str:
    """Return the unassigned agents line for agents with no backend."""
    working = working_count(seats)
    total = backend_allocation.count_live(seats, {}).get(None, 0)
    return f"  unassigned: agents {total} ({'unknown' if working is None else working} working)"


@dataclass(frozen=True)
class Reading:
    """What one backend section reads: the policy, the fleet, the registry, the seats, and name-to-backend."""

    policy: dict
    fleet: str
    backends: list[dict]
    seats: list[SeatView]
    assignments: dict[str, str] = field(default_factory=dict)
    assignments_known: bool = True
    unattributed: list[SeatView] = field(default_factory=list)


def _safe_load(backend: dict, fetch: Fetch, timeout: float, report: Callable[[str], None]) -> float | None:
    """Return read_load, or None after reporting any failure it let through, so one backend never stops a tick."""
    if local_backend({"backend": backend["name"]}, [backend]) is None:
        return None
    try:
        return read_load(backend, fetch, timeout)
    except READ_FAILURES as error:
        report(f"backend {backend['name']}: load read failed: {type(error).__name__}")
        return None


def section(reading: Reading, fetch: Fetch, report: Callable[[str], None]) -> list[str]:
    """Return the Backends: section, one line per backend an entry names, in registry order, then unassigned and
    unattributed agents."""
    used = set(reading.assignments.values())
    settings = reading.policy.get("backends") or {}
    holders = list(settings.get("holders") or [reading.fleet])
    timeout = float(settings.get("timeout_seconds", DEFAULT_TIMEOUT_SECONDS))
    lines = []
    for backend in reading.backends:
        if backend["name"] not in used and lane_limit(backend, holders) is None:
            continue
        on_backend = [seat for seat in reading.seats
                      if reading.assignments.get(seat.name.casefold()) == backend["name"]]
        lines.append(backend_line(backend, _safe_load(backend, fetch, timeout, report), on_backend,
                                  lane_limit(backend, holders), counts_known=reading.assignments_known))
    unassigned = [seat for seat in reading.seats if seat.name.casefold() not in reading.assignments]
    if unassigned:
        lines.append(unassigned_line(unassigned))
    if reading.unattributed:
        names = ", ".join(seat.name for seat in reading.unattributed)
        lines.append(f"  unattributed: agents {len(reading.unattributed)} ({names})")
    return [WAKE_HEADING, *lines] if lines else []

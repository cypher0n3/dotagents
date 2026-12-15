"""Agent entries, the backend registry, and the backend section of review wakes (No-Idle Protocol).

Lane limits are visibility only: nothing here leases, locks, or refuses a dispatch by capacity (R-FLEET-054).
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

from . import fleet_config, schema_lite
from .errors import FleetError
from .paths import REFERENCES
from .yamlio import load_mapping, plain_mapping

REGISTRY_SCHEMA_SOURCE = REFERENCES / "backend-registry-schema.yaml"
REGISTRY_FILE = "backends.yaml"
DEFAULT_TIMEOUT_SECONDS = 3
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
    where = f"$.backends[{index}]"
    errors = [] if backend["models"] else [f"{where}.models: at least one model is required"]
    errors.extend(f"{where}.endpoint: {problem}" for problem in endpoint_problems(backend["endpoint"]))
    load = backend.get("load") or {}
    if load.get("kind") == "prometheus" and not load.get("metric"):
        errors.append(f"{where}.load: kind prometheus requires metric")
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


def registry_path(policy: dict, policy_dir: Path) -> Path:
    """Return backends.registry with ~ expanded, else backends.yaml beside the policy."""
    configured = (policy.get("backends") or {}).get("registry")
    return Path(os.path.expanduser(configured)) if configured else policy_dir / REGISTRY_FILE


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
    if config.project_path is None:
        return {}, f"no {fleet_config.CONFIG_NAME} for {work_area}"
    return dict(config.entries), None


def local_backend(entry: object) -> str | None:
    """Return the backend that makes this entry local, or None when it counts as cloud (R-FLEET-052).

    An entry with `backend` set is local.
    """
    if not isinstance(entry, dict):
        return None
    backend = entry.get("backend")
    return str(backend) if backend else None


def agent_entry(env: Mapping[str, str], policy: dict, name: str) -> dict | None:
    """Return the named agent's entry, or None when no readable project file contains the name.

    The first lead whose file contains the name, compared case-insensitively, decides.
    A missing or invalid file is skipped.
    """
    folded = name.casefold()
    for lead in policy.get("leads") or []:
        if not isinstance(lead, dict):
            continue
        entries, error = work_area_entries(env, str(lead.get("work_area", "")))
        if error:
            continue
        match = _matching_entry(entries, folded)
        if match is not None:
            return match
    return None


def agent_backend(env: Mapping[str, str], policy: dict, name: str) -> str | None:
    """Return the backend on the named agent's entry, or None when that agent counts as cloud (R-FLEET-052).

    The first lead whose project file contains the name, compared case-insensitively, decides.
    A missing or invalid file leaves the agent cloud.
    """
    return local_backend(agent_entry(env, policy, name))


def _matching_entry(entries: dict, folded: str) -> dict | None:
    """Return the entry whose name matches, compared case-insensitively."""
    for key, entry in entries.items():
        if str(key).casefold() == folded and isinstance(entry, dict):
            return entry
    return None


def entry_backend_problems(policy: dict, registry: Iterable[dict], path: Path, env: Mapping[str, str]) -> list[str]:
    """Return invalid entry files and entries whose backend the registry does not hold (R-FLEET-137).

    A missing project file has no entries to report.
    """
    known = {item["name"] for item in registry}
    problems: list[str] = []
    for lead in policy.get("leads") or []:
        if not isinstance(lead, dict):
            continue
        problems.extend(_lead_backend_problems(lead, known, path, env))
    return problems


def _lead_backend_problems(lead: dict, known: set[str], path: Path, env: Mapping[str, str]) -> list[str]:
    """Return one lead's invalid-file or unknown-backend problems."""
    entries, error = work_area_entries(env, str(lead.get("work_area", "")))
    if error:
        return [] if error.startswith(f"no {fleet_config.CONFIG_NAME}") else [error]
    problems = []
    for name, entry in entries.items():
        backend = local_backend(entry)
        if backend is not None and backend not in known:
            problems.append(f"{name} names backend {backend} not in {path}")
    return problems


def _read_body(response: http.client.HTTPResponse, sock_owner: http.client.HTTPConnection, deadline: float) -> bytes:
    """Read at most MAX_BODY_BYTES before the deadline; a larger or slower body raises OSError."""
    body = b""
    while True:
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            raise TimeoutError("load read passed its deadline")
        if sock_owner.sock is not None:
            sock_owner.sock.settimeout(remaining)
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
    return str(int(value)) if value == int(value) else f"{value:g}"


def backend_line(backend: dict, load: float | None, seats: list[SeatView], limit: int | None) -> str:
    """Return one backend line; it never names the endpoint (R-FLEET-055)."""
    working = sum(1 for seat in seats if seat.state == "working")
    load_phrase = "load unknown" if load is None else f"load {_number(load)} of {backend['lanes']}"
    limit_phrase = "no limit" if limit is None else f"limit {limit}"
    line = (f"  {backend['name']}: status {backend['status']}, {load_phrase}, "
            f"seats {len(seats)} ({working} working), {limit_phrase}")
    return f"{line} OVER LIMIT" if limit is not None and working > limit else line


@dataclass(frozen=True)
class Reading:
    """What one backend section reads: the policy, the fleet, the registry, the seats, and name-to-backend."""

    policy: dict
    fleet: str
    backends: list[dict]
    seats: list[SeatView]
    assignments: dict[str, str] = field(default_factory=dict)


def _safe_load(backend: dict, fetch: Fetch, timeout: float, report: Callable[[str], None]) -> float | None:
    """Return read_load, or None after reporting any failure it let through, so one backend never stops a tick."""
    try:
        return read_load(backend, fetch, timeout)
    except READ_FAILURES as error:
        report(f"backend {backend['name']}: load read failed: {type(error).__name__}")
        return None


def section(reading: Reading, fetch: Fetch, report: Callable[[str], None]) -> list[str]:
    """Return the Backends: section, one line per backend an entry names, in registry order (R-FLEET-137)."""
    used = set(reading.assignments.values())
    settings = reading.policy.get("backends") or {}
    holders = list(settings.get("holders") or [reading.fleet])
    timeout = float(settings.get("timeout_seconds", DEFAULT_TIMEOUT_SECONDS))
    lines = ["Backends:"]
    for backend in reading.backends:
        if backend["name"] not in used:
            continue
        on_backend = [seat for seat in reading.seats
                      if reading.assignments.get(seat.name.casefold()) == backend["name"]]
        lines.append(backend_line(backend, _safe_load(backend, fetch, timeout, report), on_backend,
                                  lane_limit(backend, holders)))
    return lines

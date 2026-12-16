"""Local seats, the backend registry, and the backend section of review wakes (No-Idle Protocol).

Lane limits are visibility only: nothing here leases, locks, or refuses a dispatch by capacity (R-FLEET-054).
"""

from __future__ import annotations

import fnmatch
import http.client
import json
import math
import os
import re
import time
from collections.abc import Callable, Iterable
from dataclasses import dataclass
from pathlib import Path
from urllib.parse import urlsplit

from . import schema_lite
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
    """Return the backend rules the schema cannot state."""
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


def local_entries(policy: dict) -> list[dict]:
    """Return the policy's seats.local entries, empty when unset."""
    return list((policy.get("seats") or {}).get("local") or [])


def seat_entry_errors(policy: dict) -> list[str]:
    """Return the seats.local entries that name neither name_pattern alone nor both kind and model."""
    errors = []
    for index, entry in enumerate(local_entries(policy)):
        keys = {key for key in ("kind", "model", "name_pattern") if key in entry}
        if keys not in ({"name_pattern"}, {"kind", "model"}):
            errors.append(f"$.seats.local[{index}]: give either name_pattern, or both kind and model")
    return errors


def unknown_backends(policy: dict, backends: Iterable[dict]) -> list[str]:
    """Return the seats.local backend names the registry does not hold."""
    known = {backend["name"] for backend in backends}
    return sorted({entry["backend"] for entry in local_entries(policy)} - known)


def require_known_backends(policy: dict, registry: Iterable[dict], path: Path) -> None:
    """Raise FleetError naming the seats.local backend names the registry read from path does not hold."""
    unknown = unknown_backends(policy, registry)
    if unknown:
        raise FleetError(f"seats.local names backends not in {path}: {', '.join(unknown)}")


def _matches(entry: dict, seat: SeatView) -> bool:
    """Return whether a seats.local entry matches the seat: by name pattern, or by kind and a known model."""
    if "name_pattern" in entry:
        return fnmatch.fnmatchcase(seat.name, entry["name_pattern"])
    return seat.model is not None and entry["kind"] == seat.kind and entry["model"] == seat.model


def seat_backend(entries: list[dict], seat: SeatView) -> str | None:
    """Return the backend of the first entry that matches the seat, or None for a cloud seat (R-FLEET-052)."""
    return next((entry["backend"] for entry in entries if _matches(entry, seat)), None)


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
    """What one backend section reads: the policy, the fleet name, the registry backends, and the fleet's seats."""

    policy: dict
    fleet: str
    backends: list[dict]
    seats: list[SeatView]


def _safe_load(backend: dict, fetch: Fetch, timeout: float, report: Callable[[str], None]) -> float | None:
    """Return read_load, or None after reporting any failure it let through, so one backend never stops a tick."""
    try:
        return read_load(backend, fetch, timeout)
    except READ_FAILURES as error:
        report(f"backend {backend['name']}: load read failed: {type(error).__name__}")
        return None


def section(reading: Reading, fetch: Fetch, report: Callable[[str], None]) -> list[str]:
    """Return the Backends: section, one line per backend a seats.local entry names, in registry order."""
    entries = local_entries(reading.policy)
    used = {entry["backend"] for entry in entries}
    settings = reading.policy.get("backends") or {}
    holders = list(settings.get("holders") or [reading.fleet])
    timeout = float(settings.get("timeout_seconds", DEFAULT_TIMEOUT_SECONDS))
    lines = ["Backends:"]
    for backend in reading.backends:
        if backend["name"] not in used:
            continue
        on_backend = [seat for seat in reading.seats if seat_backend(entries, seat) == backend["name"]]
        lines.append(backend_line(backend, _safe_load(backend, fetch, timeout, report), on_backend,
                                  lane_limit(backend, holders)))
    return lines

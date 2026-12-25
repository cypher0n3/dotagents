"""Backend Capacity: Allocation at Seat Start and Counting Use, shared decisions."""

from __future__ import annotations

from .errors import FleetError


class Refused(FleetError):
    """A start has no available allocation; nothing is started."""

    exit_code = 3


def names(entry: object) -> list[str]:
    """Return the entry's explicit backend preferences."""
    value = entry.get("backend") if isinstance(entry, dict) else None
    return list(value) if isinstance(value, list) else [value] if value else []


def candidates(entry: dict, registry: list[dict]) -> list[str]:
    """Resolve explicit preferences or one unambiguous cloud kind; never guess an account."""
    explicit = names(entry)
    if explicit:
        return explicit
    matches = kind_backends(str(entry.get("kind", "")), registry)
    if len(matches) > 1:
        raise FleetError(f"set backend for kind {entry.get('kind')}; candidates: {', '.join(matches)}")
    return matches


def kind_backends(kind: str, registry: list[dict]) -> list[str]:
    """Return every cloud registry entry whose kinds list this agent kind, ignoring case."""
    return [item["name"] for item in registry if item["type"] == "cloud"
            and kind.casefold() in {listed.casefold() for listed in item.get("kinds", [])}]


def allocation(backend: dict, holders: list[str]) -> int | None:
    """Return agents, defaulting to lanes, for the first matching holder."""
    limits = {item["holder"]: item for item in backend.get("lane_limits", [])}
    limit = next((limits[holder] for holder in holders if holder in limits), None)
    return None if limit is None else limit.get("agents", limit["lanes"])


def count_live(seats, assigned: dict[str, str]) -> dict[str | None, int]:
    """Count every live agent once, idle or working, with None for an unassigned agent."""
    counts: dict[str | None, int] = {}
    for seat in seats:
        name = assigned.get(seat.name.casefold())
        counts[name] = counts.get(name, 0) + 1
    return counts


def choose(entry: dict, registry: list[dict], holders: list[str], live: dict[str | None, int],
           total: dict[str | None, int], *, current: str | None = None, override: bool = False) -> str | None:
    """Choose greatest fleet room, then host room, then preference order, discounting a relaunch."""
    wanted = candidates(entry, registry)
    if not wanted:
        return None
    known = {item["name"]: item for item in registry}
    options = []
    details = []
    for index, name in enumerate(wanted):
        item = known.get(name)
        if item is None:
            raise FleetError(f"backend {name} is not in the registry")
        own = live.get(name, 0)
        used = total.get(name, 0)
        limit = allocation(item, holders)
        allocated = item["lanes"] if limit is None else limit
        discount = int(current == name)
        room = float("inf") if limit is None else allocated - own + discount
        host_room = item["lanes"] - used + discount
        details.append(f"{name}: allocation {allocated}, live {used if limit is None else own}, "
                       f"status {item['status']}")
        if item["status"] == "available" and room > 0:
            options.append((room, host_room, -index, name))
    if options:
        return max(options)[3]
    if override:
        return wanted[0]
    raise Refused("; ".join(details) + "; ask the quartermaster for allocation")


def assignments(entries: dict, registry: list[dict], records: list[dict], fleet: str) -> dict[str, str]:
    """Attribute recorded choices, single explicit backends, and unambiguous cloud kinds."""
    chosen = {row["agent"].casefold(): row["backend"] for row in records if row["fleet"] == fleet}
    for name, entry in entries.items():
        if name.casefold() in chosen:
            continue
        try:
            wanted = candidates(entry, registry)
        except FleetError:
            continue
        if len(wanted) == 1:
            chosen[name.casefold()] = wanted[0]
    return chosen


def checked(entry: dict, registry: list[dict], holders: list[str]) -> bool:
    """Return whether any candidate has an allocation for this fleet."""
    wanted = candidates(entry, registry)
    return any(allocation(item, holders) is not None for item in registry if item["name"] in wanted)

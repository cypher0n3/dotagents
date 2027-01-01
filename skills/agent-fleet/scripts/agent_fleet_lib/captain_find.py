"""Find a captain's seat: by herdr name in its workspace, by its remembered anchor, then by the fallback.

Spec: Escalation Ladder, Captain Lookup Order and Captain Lookup Fallback (R-FLEET-049, R-FLEET-064).
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING

from . import captain_lookup, captain_spaces, fleet_config, noidle
from .errors import FleetError
from .herdr import HerdrUnavailable, Seat, unique_named_seat
from .server_instance import Instance
from .wakefile import one_line

if TYPE_CHECKING:
    from .captain_tick import Context

ANCHOR_KEYS = ("pane_id", "terminal_id", "kind", "cwd")
AMBIGUOUS_SHOWN = 3


def tab_labels(ctx: Context) -> captain_lookup.TabLabels:
    """Return this tick's tab labels, read from herdr only when a lookup first needs them."""
    if ctx.tabs is None:
        ctx.tabs = captain_lookup.TabLabels(ctx.herdr)
    return ctx.tabs


@dataclass(frozen=True)
class CaptainLookup:
    """The captain's seat, or None, with the wake warnings (a found captain) or log warnings (a missing one).

    anchor, when set, is the anchor to remember for the captain; finding a captain never writes it, run_captain does.
    """

    seat: Seat | None
    warnings: list[str]
    anchor: dict | None = None


def workspace_rows(ctx: Context) -> tuple[list[dict], str]:
    """Return this tick's `herdr workspace list` rows and the error when it could not be read, read at most once."""
    if ctx.workspace_rows is None:
        try:
            ctx.workspace_rows = ctx.herdr.workspaces()
        except HerdrUnavailable as error:
            ctx.workspace_rows, ctx.workspace_error = [], str(error)
    return ctx.workspace_rows, ctx.workspace_error


def captain_workspaces(ctx: Context, captain: dict) -> tuple[captain_spaces.Spaces, list[str]]:
    """Return the workspaces the captain runs in, each ID mapped to its label, and a degraded note per miss.

    A label herdr does not list, or a workspace list that cannot be read, adds a note and no workspace.
    """
    rows, error = workspace_rows(ctx) if captain_spaces.listed(captain, "workspace_label") else ([], "")
    return captain_spaces.own(captain, rows, error)


def workspace_reader(ctx: Context) -> captain_spaces.Rows:
    """Return a reader of this tick's workspace list for the views that scope every fleet's captains."""
    def read() -> list[dict]:
        rows, error = workspace_rows(ctx)
        if error:
            raise FleetError(error)
        return rows
    return captain_spaces.Rows(read)


def _owners(ctx: Context) -> captain_spaces.Owners:
    """Return the worker workspace owners of every captain, read once per tick."""
    if ctx.worker_owners is None:
        captains = ctx.policy["captains"]
        rows, error = workspace_rows(ctx) if any(captain_spaces.listed(item, "worker_workspace_label")
                                                 for item in captains) else ([], "")
        ctx.worker_owners = captain_spaces.worker_owners(captains, rows, error)
    return ctx.worker_owners


def worker_workspaces(ctx: Context, captain: dict) -> tuple[captain_spaces.Spaces, list[str]]:
    """Return the workspaces the captain's workers run in, each ID mapped to its label, and the degraded notes.

    A workspace another captain lists too belongs to neither; worker_conflict names it.
    """
    found = _owners(ctx)
    return captain_spaces.mine(found.owners, captain["name"]), found.notes.get(captain["name"], [])


def worker_conflict(ctx: Context, captain: dict) -> str:
    """Return the error naming the captains that list one of this captain's worker workspaces too, else ''."""
    return _owners(ctx).conflicts.get(captain["name"], "")


def workers_unknown(ctx: Context, captain: dict) -> bool:
    """Return whether the captain's worker workspaces cannot be known this tick: an unreadable list or a conflict."""
    return bool(worker_conflict(ctx, captain)) or captain["name"] in _owners(ctx).unreadable


def current_instance(ctx: Context) -> Instance:
    """Return this tick's herdr server instance, read at most once."""
    if ctx.instance is None:
        ctx.instance = ctx.herdr.server_instance()
    return ctx.instance


def seat_anchor(seat: Seat) -> dict:
    """Return the fields that identify a seat's pane across a lost agent name, keyed by ANCHOR_KEYS."""
    return dict(zip(ANCHOR_KEYS, (seat.pane, seat.terminal, seat.kind, seat.cwd)))


def _anchored(ctx: Context, name: str) -> CaptainLookup | None:
    """Return the seat the remembered anchor identifies on this server, noting a changed session, else None."""
    anchor = ctx.anchors.get(name)
    if not anchor:
        return None
    instance = current_instance(ctx)
    if not instance.value:
        return CaptainLookup(None, [f"anchor-unverified: {one_line(instance.note)}"])
    if anchor.get("server_instance") != instance.value:
        return None
    wanted = {key: anchor.get(key) for key in ANCHOR_KEYS}
    seat = next((seat for seat in ctx.seats if seat_anchor(seat) == wanted), None)
    if seat is None:
        return None
    warnings = []
    if seat.name != name:
        remedy = captain_lookup.rename_remedy(seat.pane, name, ctx.rename_ok)
        warnings.append(f"{name} found by its anchor, not exact agent name; {remedy} in this wake")
    if seat.session == anchor.get("session"):
        return CaptainLookup(seat, warnings)
    warnings.append(f"captain-session-changed: {name}: {one_line(str(anchor.get('session')))} -> "
                    f"{one_line(seat.session)}")
    return CaptainLookup(seat, warnings, {**anchor, "session": seat.session})


def _fallback(ctx: Context, captain: dict, seats: list[Seat]) -> CaptainLookup:
    """Match the captain by the fallback sources over the non-worker seats of its workspace."""
    name = captain["name"]
    candidates = [seat for seat in seats if not (ctx.kinds.get(seat.kind) or {}).get("worker_only")]
    found = captain_lookup.match(candidates, name, captain_lookup.CAPTAIN_SOURCES, tab_labels(ctx))
    if len(found.seats) == 1:
        remedy = captain_lookup.rename_remedy(found.seats[0].pane, name, ctx.rename_ok)
        warning = f"{name} matched by {found.source}, not exact agent name; {remedy} in this wake"
        return CaptainLookup(found.seats[0], [warning])
    return CaptainLookup(None, [ambiguous_warning(found)] if found.seats else [])


def refreshed_anchor(ctx: Context, name: str, seat: Seat) -> dict | None:
    """Return the anchor to save after a name match, or None when the saved one is current.

    The server instance is read only when the pane, terminal, kind, or cwd changed, or when the saved anchor has
    none, and after a failed read at most once per outcome window, since that read is slow.
    """
    saved = ctx.anchors.get(name) or {}
    fields = seat_anchor(seat)
    if any(saved.get(key) != value for key, value in fields.items()):
        return _with_instance(ctx, name, {**fields, "session": seat.session})
    retry_due = ctx.now - ctx.instance_tried.get(name, float("-inf")) >= noidle.window(ctx.policy)
    if not saved.get("server_instance") and retry_due:
        return _with_instance(ctx, name, {**fields, "session": seat.session})
    return None if saved.get("session") == seat.session else {**saved, "session": seat.session}


def _with_instance(ctx: Context, name: str, anchor: dict) -> dict:
    """Return the anchor with the server instance; a failed read is timed in daemon memory only (R-FLEET-019)."""
    value = current_instance(ctx).value
    if value:
        ctx.instance_tried.pop(name, None)
    else:
        ctx.instance_tried[name] = ctx.now
    return {"server_instance": value, **anchor}


def refuse_duplicate(seats: list[Seat], spaces: captain_spaces.Spaces, name: str) -> None:
    """Raise a FleetError naming both workspaces when the captain's name sits in two of its workspaces."""
    try:
        fleet_config.refuse_duplicate([{"name": seat.name, "workspace_id": seat.workspace} for seat in seats],
                                      spaces, name)
    except fleet_config.DuplicateSeatError as error:
        raise FleetError(str(error)) from error


def find_captain(ctx: Context, captain: dict) -> CaptainLookup:
    """Find the captain by name, anchor, then fallback (spec: Captain Lookup Order)."""
    name = captain["name"]
    spaces, notes = captain_workspaces(ctx, captain)
    seats = [seat for seat in ctx.seats if seat.workspace in spaces]
    refuse_duplicate(seats, spaces, name)
    exact = unique_named_seat(seats, name)
    if exact is not None:
        return CaptainLookup(exact, notes, refreshed_anchor(ctx, name, exact))
    anchored = _anchored(ctx, name)
    if anchored is not None and anchored.seat is not None:
        return CaptainLookup(anchored.seat, notes + anchored.warnings, anchored.anchor)
    found = _fallback(ctx, captain, seats)
    unverified = anchored.warnings if anchored is not None else []
    return CaptainLookup(found.seat, notes + unverified + found.warnings, found.anchor)


def ambiguous_warning(found: captain_lookup.Match) -> str:
    """Return the ambiguous-captain warning naming how the seats matched and the first few candidate pane IDs."""
    panes = [one_line(seat.pane) for seat in found.seats[:AMBIGUOUS_SHOWN]]
    more = len(found.seats) - AMBIGUOUS_SHOWN
    listed = ", ".join(panes) + (f", and {more} more" if more > 0 else "")
    return f"ambiguous-captain: {len(found.seats)} matches by {found.source}: {listed}"

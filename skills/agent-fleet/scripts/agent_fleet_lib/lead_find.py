"""Find a lead's seat: by herdr name in its workspace, by its remembered anchor, then by the fallback.

Spec: Escalation Ladder, Lead Lookup Order and Lead Lookup Fallback (R-FLEET-049, R-FLEET-064).
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING

from . import lead_lookup, noidle
from .errors import FleetError
from .herdr import HerdrUnavailable, Seat
from .server_instance import Instance
from .wakefile import one_line

if TYPE_CHECKING:
    from .lead_tick import Context

ANCHOR_KEYS = ("pane_id", "terminal_id", "kind", "cwd")
AMBIGUOUS_SHOWN = 3


def tab_labels(ctx: Context) -> lead_lookup.TabLabels:
    """Return this tick's tab labels, read from herdr only when a lookup first needs them."""
    if ctx.tabs is None:
        ctx.tabs = lead_lookup.TabLabels(ctx.herdr)
    return ctx.tabs


@dataclass(frozen=True)
class LeadLookup:
    """The lead's seat, or None, with the wake warnings (a found lead) or log warnings (a missing one).

    anchor, when set, is the anchor to remember for the lead; finding a lead never writes it, run_lead does.
    """

    seat: Seat | None
    warnings: list[str]
    anchor: dict | None = None


def lead_workspace(ctx: Context, lead: dict) -> tuple[str, list[str]]:
    """Return the lead's workspace ID, its workspace_label resolved by herdr, else its workspace_id.

    A label herdr does not list, or a workspace list that cannot be read, gives no workspace and a degraded warning.
    """
    workspace_label = lead.get("workspace_label")
    if not workspace_label:
        return lead["workspace_id"], []
    if ctx.workspaces is None:
        try:
            ctx.workspaces = ctx.herdr.workspace_ids()
        except HerdrUnavailable as error:
            ctx.workspaces, ctx.workspace_error = {}, str(error)
    if ctx.workspace_error:
        return "", [f"degraded: herdr workspace list unreadable: {one_line(ctx.workspace_error)}"]
    workspace = ctx.workspaces.get(workspace_label.casefold(), "")
    return workspace, [] if workspace else [f"degraded: workspace label {workspace_label} not in herdr workspace list"]


def current_instance(ctx: Context) -> Instance:
    """Return this tick's herdr server instance, read at most once."""
    if ctx.instance is None:
        ctx.instance = ctx.herdr.server_instance()
    return ctx.instance


def seat_anchor(seat: Seat) -> dict:
    """Return the fields that identify a seat's pane across a lost agent name, keyed by ANCHOR_KEYS."""
    return dict(zip(ANCHOR_KEYS, (seat.pane, seat.terminal, seat.kind, seat.cwd)))


def _anchored(ctx: Context, name: str) -> LeadLookup | None:
    """Return the seat the remembered anchor identifies on this server, noting a changed session, else None."""
    anchor = ctx.anchors.get(name)
    if not anchor:
        return None
    instance = current_instance(ctx)
    if not instance.value:
        return LeadLookup(None, [f"anchor-unverified: {one_line(instance.note)}"])
    if anchor.get("server_instance") != instance.value:
        return None
    wanted = {key: anchor.get(key) for key in ANCHOR_KEYS}
    seat = next((seat for seat in ctx.seats if seat_anchor(seat) == wanted), None)
    if seat is None:
        return None
    warnings = []
    if seat.name != name:
        remedy = lead_lookup.rename_remedy(seat.pane, name, ctx.rename_ok)
        warnings.append(f"{name} found by its anchor, not exact agent name; {remedy} in this wake")
    if seat.session == anchor.get("session"):
        return LeadLookup(seat, warnings)
    warnings.append(f"lead-session-changed: {name}: {one_line(str(anchor.get('session')))} -> {one_line(seat.session)}")
    return LeadLookup(seat, warnings, {**anchor, "session": seat.session})


def _fallback(ctx: Context, lead: dict, seats: list[Seat]) -> LeadLookup:
    """Match the lead by the fallback sources over the non-worker seats of its workspace."""
    name = lead["name"]
    candidates = [seat for seat in seats if not (ctx.kinds.get(seat.kind) or {}).get("worker_only")]
    found = lead_lookup.match(candidates, name, lead_lookup.LEAD_SOURCES, tab_labels(ctx))
    if len(found.seats) == 1:
        remedy = lead_lookup.rename_remedy(found.seats[0].pane, name, ctx.rename_ok)
        warning = f"{name} matched by {found.source}, not exact agent name; {remedy} in this wake"
        return LeadLookup(found.seats[0], [warning])
    return LeadLookup(None, [ambiguous_warning(found)] if found.seats else [])


def _refreshed_anchor(ctx: Context, name: str, seat: Seat) -> dict | None:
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


def find_lead(ctx: Context, lead: dict) -> LeadLookup:
    """Find the lead's seat: by name in its workspace, by its anchor, by the fallback (spec: Lead Lookup Order)."""
    name = lead["name"]
    workspace, notes = lead_workspace(ctx, lead)
    seats = [seat for seat in ctx.seats if workspace and seat.workspace == workspace]
    matches = [seat for seat in seats if seat.name.casefold() == name.casefold()]
    if len(matches) > 1:
        raise FleetError(f"ambiguous agent names: {', '.join(seat.name for seat in matches)}")
    exact = matches[0] if matches else None
    if exact is not None:
        return LeadLookup(exact, notes, _refreshed_anchor(ctx, name, exact))
    anchored = _anchored(ctx, name)
    if anchored is not None and anchored.seat is not None:
        return LeadLookup(anchored.seat, notes + anchored.warnings, anchored.anchor)
    found = _fallback(ctx, lead, seats)
    unverified = anchored.warnings if anchored is not None else []
    return LeadLookup(found.seat, notes + unverified + found.warnings, found.anchor)


def ambiguous_warning(found: lead_lookup.Match) -> str:
    """Return the ambiguous-lead warning naming how the seats matched and the first few candidate pane IDs."""
    panes = [one_line(seat.pane) for seat in found.seats[:AMBIGUOUS_SHOWN]]
    more = len(found.seats) - AMBIGUOUS_SHOWN
    listed = ", ".join(panes) + (f", and {more} more" if more > 0 else "")
    return f"ambiguous-lead: {len(found.seats)} matches by {found.source}: {listed}"

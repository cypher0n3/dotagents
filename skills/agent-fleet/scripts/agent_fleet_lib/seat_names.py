"""Restore every seat's herdr name from its remembered anchor (spec: Seat Name Restore, R-FLEET-213)."""

from __future__ import annotations

from dataclasses import replace
from typing import TYPE_CHECKING

from . import captain_find
from .errors import FleetError
from .herdr import HerdrUnavailable, Seat
from .wakefile import one_line
from .watchlist import entries_for

if TYPE_CHECKING:
    from .captain_tick import Context

BY_ANCHOR = "anchor"
BY_KIND_AND_CWD = "kind and cwd"
BY_PANE_ID = "kind, cwd, and pane id"
EPISODE = "seat-name:"


def seat_names(ctx: Context, captain: dict) -> list[str]:
    """Return the captain, its watched names, and its work area's configured agents, once each ignoring case."""
    names = {captain["name"].casefold(): captain["name"]}
    for name in [*entries_for(ctx.watch, captain["name"]), *ctx.agent_entries]:
        if not name.startswith("pane:"):
            names.setdefault(name.casefold(), name)
    return list(names.values())


def restore(ctx: Context, captain: dict) -> list[str]:
    """Anchor the listed seats, rename the unnamed panes of missing ones, and return the wake warnings.

    The captain's own anchor is written by its lookup, so only the other seats are anchored here.
    """
    ctx.seats = [replace(seat, name=ctx.renamed.get(seat.pane, seat.name)) for seat in ctx.seats]
    _drop_exited(ctx)
    missing = []
    for name in seat_names(ctx, captain):
        named = [seat for seat in ctx.seats if seat.name.casefold() == name.casefold()]
        if named:
            ctx.noted.discard(EPISODE + name.casefold())
            if len(named) == 1 and name != captain["name"]:
                _remember(ctx, name, named[0])
        elif ctx.anchors.get(name):
            missing.append(name)
    if not missing:
        return []
    if not ctx.rename_ok:
        return [note for name in missing for note in _report(ctx, name, "herdr agent rename is not available")]
    found = {name: _matches(ctx, ctx.anchors[name]) for name in missing}
    claims: dict[str, int] = {}
    for _how, seats in found.values():
        for seat in seats:
            claims[seat.pane] = claims.get(seat.pane, 0) + 1
    warnings = []
    for name, (how, seats) in found.items():
        warnings += _restore_one(ctx, name, how, seats, claims)
        warnings += _session_change(ctx, name, captain["name"], how)
    return warnings


def _drop_exited(ctx: Context) -> None:
    """Drop the anchor of each unlisted name whose pane on this server holds only its shell, as after agent stop."""
    listed = {seat.name.casefold() for seat in ctx.seats if seat.name}
    for name, anchor in list(ctx.anchors.items()):
        if name.casefold() in listed or not anchor.get("server_instance"):
            continue
        if anchor["server_instance"] == captain_find.current_instance(ctx).value and \
                ctx.herdr.at_shell(str(anchor.get("pane_id", ""))):
            del ctx.anchors[name]


def _remember(ctx: Context, name: str, seat: Seat) -> None:
    anchor = captain_find.refreshed_anchor(ctx, name, seat)
    if anchor is not None:
        ctx.anchors[name] = anchor


def _matches(ctx: Context, anchor: dict) -> tuple[str, list[Seat]]:
    """Return how the unnamed seats were matched and the ones the anchor identifies."""
    unnamed = [seat for seat in ctx.seats if not seat.name]
    saved = anchor.get("server_instance")
    if saved and saved == captain_find.current_instance(ctx).value:
        wanted = {key: anchor.get(key) for key in captain_find.ANCHOR_KEYS}
        return BY_ANCHOR, [seat for seat in unnamed if captain_find.seat_anchor(seat) == wanted]
    found = [seat for seat in unnamed if seat.kind == anchor.get("kind") and seat.cwd == anchor.get("cwd")]
    by_id = [seat for seat in found if seat.pane == anchor.get("pane_id")]
    if len(found) > 1 and len(by_id) == 1:
        return BY_PANE_ID, by_id
    return BY_KIND_AND_CWD, found


def _restore_one(ctx: Context, name: str, how: str, seats: list[Seat], claims: dict[str, int]) -> list[str]:
    if not seats:
        return _report(ctx, name, "no unnamed pane matches")
    if len(seats) > 1:
        return _report(ctx, name, f"{len(seats)} unnamed panes match")
    pane = seats[0].pane
    if claims[pane] > 1:
        return _report(ctx, name, f"{one_line(pane)} also matches another seat")
    try:
        ctx.herdr.command(["agent", "rename", pane, name])
    except HerdrUnavailable as error:
        return _report(ctx, name, f"rename of {one_line(pane)} failed: {one_line(str(error))}")
    ctx.renamed[pane] = name
    ctx.seats = [replace(seat, name=name) if seat.pane == pane else seat for seat in ctx.seats]
    return [f"seat-name-restored: {name} on {one_line(pane)} by {how}"]


def _session_change(ctx: Context, name: str, captain: str, how: str) -> list[str]:
    """Return the captain-session-changed warning for a captain restored by its anchor with a new session."""
    seat = next((seat for seat in ctx.seats if ctx.renamed.get(seat.pane) == name), None)
    saved = ctx.anchors[name].get("session")
    if name != captain or how != BY_ANCHOR or seat is None or seat.session == saved:
        return []
    return [f"captain-session-changed: {name}: {one_line(str(saved))} -> {one_line(seat.session)}"]


def _report(ctx: Context, name: str, why: str) -> list[str]:
    """Return the unrestored warning and log it to the event log, once per episode of the missing name."""
    key = EPISODE + name.casefold()
    if key in ctx.noted:
        return []
    ctx.noted.add(key)
    text = f"seat-name-unrestored: {name}: {why}"
    try:
        ctx.event(text)
    except (FleetError, OSError) as error:
        return [text, f"degraded: event log unwritable: {one_line(str(error))}"]
    return [text]

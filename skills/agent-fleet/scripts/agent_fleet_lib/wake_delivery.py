"""Wake content placement, pointer lifecycle, and identity; spec: Safe-Send Integration and Wake Identity."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import replace
from pathlib import Path
from typing import TYPE_CHECKING

from . import content, fleet_config, sender
from .errors import ConfigFatal, FleetError
from .wakefile import SUFFIX, acknowledged, new_id, render, tidy_inbox, write_wake
from .wakelog import Entry

if TYPE_CHECKING:
    from .captain_tick import Context, Wake
    from .herdr import Seat


def ping_path(path: Path, work_area: str | None) -> str:
    """Return the wake file path relative to the captain's work area when it lies inside, else absolute."""
    if work_area is None or not path.is_relative_to(Path(work_area).resolve()):
        return str(path)
    return str(path.relative_to(Path(work_area).resolve()))


def deliver(ctx: Context, captain: dict, record: dict, seat: Seat, wake: Wake) -> tuple[Entry, sender.SendResult]:
    """Send one logical wake and retain uncertain references; the tick owns cooldown and missing-captain backoff."""
    pending = pending_wake(ctx, captain, record, wake.found.reasons)
    wake_id = pending["id"] if pending else new_id(ctx.now)
    target = captain["name"] if seat.name.casefold() == captain["name"].casefold() else seat.pane
    if ctx.gate.sweep(target) == sender.CAPTAIN_MISSING:
        detail = "Target not found"
        result = sender.SendResult(sender.CAPTAIN_MISSING, 13, False, "", detail)
        entry = Entry(time=ctx.time, decision="skip", captain=captain["name"], reasons=wake.found.reasons,
                      skip_reason=f"send-captain-missing: exit 13: {detail}", warnings=wake.body.warnings,
                      focused=seat.focused)
        return entry, result
    _tidy(ctx, captain)
    kind = {**(ctx.kinds.get(seat.kind) or {}), "name": seat.kind}
    text = render(replace(wake.body, wake_id=wake_id), ctx.policy.get("prompt") or {})
    line, path = _payload(captain, wake_id, wake.found.reasons, text, kind, env=ctx.env)
    result = ctx.gate.prompt(target, line, kind)
    entry = Entry(time=ctx.time, decision="wake", captain=captain["name"], reasons=wake.found.reasons,
                  send={"exit": result.code, "kept": result.kept, "tier": result.tier},
                  wake_file=str(path) if path else "", wake_id=wake_id, delivery_form="file" if path else "inline",
                  warnings=wake.body.warnings, alarm=wake.body.alarm, focused=seat.focused)
    if result.outcome == sender.DELIVERED:
        if wake_id in ctx.unresolved_wakes:
            ctx.unresolved_wakes.remove(wake_id)
        _drop_pending(ctx, captain, record)
        wake.retry_id = wake_id if pending else ""
    else:
        _not_delivered(ctx, captain, record, entry, result)
    return entry, result


def _tidy(ctx: Context, captain: dict) -> None:
    """Release acknowledged wakes, then move this captain's older wake files to read/, keeping unresolved ones."""
    acked = acknowledged(ctx.event_log)
    ctx.unresolved_wakes[:] = [item for item in ctx.unresolved_wakes if item not in acked]
    prompting = ctx.policy["prompting"]
    tidy_inbox(Path(captain["inbox"]), ctx.now, prompting["wake_file_ttl_seconds"],
               prompting["wake_file_retention_days"], True, protected=frozenset(ctx.unresolved_wakes))


def _payload(captain: dict, wake_id: str, reasons: list[str], text: str, kind: dict,
             *, env: Mapping[str, str] | None = None) -> tuple[str, Path | None]:
    """Return the line to send and the wake file path: the body inline when it fits, else a pointer to a new file."""
    line = content.inline(text, kind)
    if line is not None:
        return line, None
    inbox = fleet_config.prepare_inbox(Path(captain["inbox"]), env)
    path = (inbox / f"{wake_id}{SUFFIX}").resolve()
    line = content.pointer(sender.wake_ping(ping_path(path, captain.get("work_area")), reasons) +
                           f"; wake={wake_id}", kind)
    write_wake(inbox, wake_id, text, env)
    return line, path


def _not_delivered(ctx: Context, captain: dict, record: dict, entry: Entry, result: sender.SendResult) -> None:
    """Turn the entry into a skip or error, keeping the wake pending when it may yet land; a fatal exit raises."""
    if result.kept:
        try:
            ctx.gate.drop(result.message_id)
        except FleetError as error:
            _keep_pending(ctx, captain, record, entry)
            entry.decision, entry.alarm = "error", ""
            entry.skip_reason = f"pending notification drop failed; retained wake {entry.wake_id}: {error}"
            return
    if result.outcome == sender.AMBIGUOUS or entry.wake_id in ctx.unresolved_wakes:
        _keep_pending(ctx, captain, record, entry)
    else:
        if entry.wake_file:
            Path(entry.wake_file).unlink(missing_ok=True)
        entry.wake_file = ""
    if result.outcome == sender.FATAL:
        raise ConfigFatal(f"herdr_send.py exited {result.code} for captain {captain['name']}: {result.detail}")
    entry.decision, entry.alarm = "skip", ""
    entry.skip_reason = f"send-{result.outcome}: exit {result.code}: {result.detail}"


def pending_wake(ctx: Context, captain: dict, record: dict, reasons: list[str]) -> dict | None:
    """Return the captain's pending wake when its reason set matches; a different reason set supersedes it."""
    pending = ctx.pending_wakes.get(captain["name"])
    if pending and pending.get("reasons", record.get("pending_reasons")) == list(reasons):
        pending.setdefault("delivery_form", "file")
        if pending["delivery_form"] == "file":
            pending.setdefault("wake_file", str(Path(captain["inbox"]) / f"{pending['id']}{SUFFIX}"))
        return pending
    _drop_pending(ctx, captain, record)
    return None


def _keep_pending(ctx: Context, captain: dict, record: dict, entry: Entry) -> None:
    """Retain the id, first attempt, and actual delivery form after uncertain notification."""
    if entry.wake_id not in ctx.unresolved_wakes:
        ctx.unresolved_wakes.append(entry.wake_id)
    first = (ctx.pending_wakes.get(captain["name"]) or {}).get("first_attempt", ctx.time)
    ctx.pending_wakes[captain["name"]] = {
        "id": entry.wake_id, "ambiguous": True, "first_attempt": first, "reasons": list(entry.reasons),
        "delivery_form": entry.delivery_form,
        **({"wake_file": entry.wake_file} if entry.wake_file else {})}
    record["pending_reasons"] = list(entry.reasons)


def _drop_pending(ctx: Context, captain: dict, record: dict) -> None:
    ctx.pending_wakes.pop(captain["name"], None)
    record.pop("pending_reasons", None)

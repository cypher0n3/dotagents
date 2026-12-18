"""Wake reasons for one captain, evaluated from a live snapshot (spec: Fleet Monitor Daemon, wake reasons)."""

from __future__ import annotations

from dataclasses import dataclass, field

from . import board
from .wakefile import PaneOutput

WORKING = "working"
READY = frozenset({"idle", "done"})
HANG_REASONS = ("stall-likely", "blocked")


@dataclass
class Snapshot:
    """What one captain's evaluation reads this tick."""

    now: float
    tasks: list[dict]
    workers_running: int
    captain_state: str
    stalled: list[tuple[str, list[str]]]
    blocked_agents: list[str]
    full: bool = False


@dataclass
class Found:
    """The reasons that fire, with the evidence and board lines that go only into the wake file."""

    reasons: list[str] = field(default_factory=list)
    evidence: list[str | PaneOutput] = field(default_factory=list)
    board_blocked: list[str] = field(default_factory=list)
    duties: bool = False
    running_review: bool = False
    backlog_review: bool = False
    low_work: str = ""

    def substantive(self) -> bool:
        """Return whether a wake reason fires, including an independent hourly wake."""
        return bool(self.reasons)


def _due(clock: dict, key: str, now: float, period: int) -> bool:
    return now - float(clock.get(key, 0)) >= period


def _backlog_due(clock: dict, eligible: bool) -> bool:
    """Return whether a low-work state has an undelivered backlog review.

    The move sets backlog_pending, which only a delivered backlog-review wake clears (stamp_cadence), so a
    transition seen on a tick that could not wake the captain still fires on the next one.
    """
    previous = clock.get("backlog_state", False)
    clock["backlog_state"] = eligible
    if not eligible:
        clock.pop("backlog_pending", None)
        return False
    if not previous:
        clock["backlog_pending"] = True
    return bool(clock.get("backlog_pending"))


def _board_reasons(found: Found, snap: Snapshot, policy: dict, clock: dict) -> None:
    work = policy["work"]
    actionable = board.actionable(snap.tasks, work["statuses"], work["assignee_kinds"])
    pending = [task for task in actionable if board.status(task) == "pending"]
    below = snap.workers_running < policy["gates"]["min_other_agents_working"]
    backlog = _backlog_due(clock, below and not pending and not snap.full)
    backlog = backlog or (below and not pending and snap.full)
    if below and (pending or backlog):
        found.low_work = "work-pending" if pending else "backlog-review"
    if pending and below and snap.captain_state in READY:
        found.reasons.append("work-pending")
    if backlog and snap.captain_state in READY:
        found.reasons.append("backlog-review")
    blocked = board.blocked(snap.tasks)
    if blocked:
        found.board_blocked = [f"- {task.get('id', '?')}: {task.get('title', '')} "
                               f"({task.get('blocked_reason', 'no reason given')})" for task in blocked]


def _fleet_reasons(found: Found, snap: Snapshot, hang_open: bool) -> None:
    if hang_open:
        for agent, evidence in snap.stalled:
            found.reasons.append(f"stall-likely:{agent}")
            found.evidence.append(PaneOutput(agent, list(evidence)))
        found.reasons += [f"blocked:{agent}" for agent in snap.blocked_agents]


def evaluate(snap: Snapshot, policy: dict, clock: dict, hang_open: bool) -> Found:
    """Return the reasons that fire; clock holds this captain's cadence timestamps and is updated in place."""
    found = Found()
    _board_reasons(found, snap, policy, clock)
    _fleet_reasons(found, snap, hang_open)
    if _due(clock, "duty", snap.now, policy["prompting"]["duty_seconds"]):
        found.reasons.append("hourly-duties")
        found.duties = True
        found.running_review = snap.workers_running > 0
        work = policy["work"]
        actionable = board.actionable(snap.tasks, work["statuses"], work["assignee_kinds"])
        found.backlog_review = not any(board.status(task) == "pending" for task in actionable)
        if found.backlog_review:
            found.evidence.append("Board: no ready work")
    return found


def stamp_cadence(clock: dict, found: Found, now: float) -> None:
    """Record a delivered wake's periodic reasons so they wait a full period before firing again."""
    names = {reason.split(":", 1)[0] for reason in found.reasons}
    for reason, key in (("backlog-review", "backlog"), ("hourly-duties", "duty")):
        if reason in names:
            clock[key] = now
    if "backlog-review" in names:
        clock.pop("backlog_pending", None)
    if names & set(HANG_REASONS):
        clock["hang"] = now


def hang_window_open(clock: dict, now: float, minutes: int) -> bool:
    """Return whether a hang-watch wake may go out: at most one per captain per minutes (R-FLEET-034)."""
    return _due(clock, "hang", now, minutes * 60)

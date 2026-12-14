"""Wake reasons for one lead, evaluated from a live snapshot (spec: Fleet Monitor Daemon, wake reasons)."""

from __future__ import annotations

from dataclasses import dataclass, field

from . import board
from .wakefile import PaneOutput

WORKING = "working"
READY = frozenset({"idle", "done"})
HANG_REASONS = ("stall-likely", "blocked")


@dataclass
class Snapshot:
    """What one lead's evaluation reads this tick."""

    now: float
    tasks: list[dict]
    workers_running: int
    lead_state: str
    stalled: list[tuple[str, list[str]]]
    blocked_agents: list[str]


@dataclass
class Found:
    """The reasons that fire, with the evidence and board lines that go only into the wake file."""

    reasons: list[str] = field(default_factory=list)
    evidence: list[str | PaneOutput] = field(default_factory=list)
    board_blocked: list[str] = field(default_factory=list)
    duties: bool = False
    running_review: bool = False

    def substantive(self) -> bool:
        """Return whether any reason other than hourly-duties fires; hourly-duties never fires alone."""
        return any(reason != "hourly-duties" for reason in self.reasons)


def _due(clock: dict, key: str, now: float, period: int) -> bool:
    return now - float(clock.get(key, 0)) >= period


def _backlog_due(clock: dict, actionable: int, now: float, period: int) -> bool:
    """Return whether backlog-review fires: on the move to no actionable work, then every period while empty.

    The move sets backlog_pending, which only a delivered backlog-review wake clears (stamp_cadence), so a
    transition seen on a tick that could not wake the lead still fires on the next one.
    """
    previous = clock.get("actionable_prev")
    clock["actionable_prev"] = actionable
    if actionable:
        clock.pop("backlog_pending", None)
        return False
    if previous is None or previous > 0:
        clock["backlog_pending"] = True
    return bool(clock.get("backlog_pending")) or _due(clock, "backlog", now, period)


def _board_reasons(found: Found, snap: Snapshot, policy: dict, clock: dict) -> None:
    work = policy["work"]
    actionable = board.actionable(snap.tasks, work["statuses"], work["assignee_kinds"])
    pending = [task for task in actionable if board.status(task) == "pending"]
    if pending and snap.workers_running < policy["gates"]["min_other_agents_working"]:
        found.reasons.append("work-pending")
    if _backlog_due(clock, len(actionable), snap.now, policy["prompting"]["backlog_review_seconds"]):
        found.reasons.append("backlog-review")
    blocked = board.blocked(snap.tasks)
    if blocked:
        found.reasons.append("board-blocked")
        found.board_blocked = [f"- {task.get('id', '?')}: {task.get('title', '')} "
                               f"({task.get('blocked_reason', 'no reason given')})" for task in blocked]


def _fleet_reasons(found: Found, snap: Snapshot, policy: dict, clock: dict, hang_open: bool) -> None:
    if hang_open:
        for agent, evidence in snap.stalled:
            found.reasons.append(f"stall-likely:{agent}")
            found.evidence.append(PaneOutput(agent, list(evidence)))
        found.reasons += [f"blocked:{agent}" for agent in snap.blocked_agents]
    running = snap.workers_running
    if (snap.lead_state in READY and 1 <= running < policy["gates"]["running_review_max_agents"]
            and _due(clock, "review", snap.now, policy["prompting"]["review_seconds"])):
        found.reasons.append("running-review")
        found.running_review = True


def evaluate(snap: Snapshot, policy: dict, clock: dict, hang_open: bool) -> Found:
    """Return the reasons that fire; clock holds this lead's cadence timestamps and is updated in place."""
    found = Found()
    _board_reasons(found, snap, policy, clock)
    _fleet_reasons(found, snap, policy, clock, hang_open)
    if found.substantive() and _due(clock, "duty", snap.now, policy["prompting"]["duty_seconds"]):
        found.reasons.append("hourly-duties")
        found.duties = True
    return found


def stamp_cadence(clock: dict, found: Found, now: float) -> None:
    """Record a delivered wake's periodic reasons so they wait a full period before firing again."""
    names = {reason.split(":", 1)[0] for reason in found.reasons}
    for reason, key in (("backlog-review", "backlog"), ("running-review", "review"), ("hourly-duties", "duty")):
        if reason in names:
            clock[key] = now
    if "backlog-review" in names:
        clock.pop("backlog_pending", None)
    if names & set(HANG_REASONS):
        clock["hang"] = now


def hang_window_open(clock: dict, now: float, minutes: int) -> bool:
    """Return whether a hang-watch wake may go out: at most one per lead per minutes (R-FLEET-034)."""
    return _due(clock, "hang", now, minutes * 60)

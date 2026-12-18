"""Wall-clock quiet-hours window shared by notifications, the budget gate, and the quartermaster wake.

Spec: the notify window is in Desktop Notifications, Triggers (docs/specs/fleet-notifications.md#triggers); the
budget and schedule windows are in Agent Fleet, Budget Allowance Policy and Routine Duties
(docs/specs/agent-fleet.md#budget-allowance-policy, docs/specs/agent-fleet.md#routine-duties).
"""

from __future__ import annotations

from datetime import time


def _minutes(clock: str) -> int:
    hours, minutes = clock.split(":")
    return int(hours) * 60 + int(minutes)


def in_quiet_hours(quiet: dict | None, local: time) -> bool:
    """Return whether the local wall-clock time falls in the quiet window, which may wrap past midnight."""
    if not quiet:
        return False
    minutes = local.hour * 60 + local.minute
    start, end = _minutes(quiet["start"]), _minutes(quiet["end"])
    if start <= end:
        return start <= minutes < end
    return minutes >= start or minutes < end

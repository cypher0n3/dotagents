"""Calls to the herdr_send.py gate and the decision-log CLI, always as argv lists without a shell."""

from __future__ import annotations

import json
import subprocess
import sys
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from pathlib import Path

from .bounded import Completed, run_bounded
from .errors import ConfigFatal

ROLE = "leader-wake"
ProcRunner = Callable[[list[str], Mapping[str, str] | None], Completed]

DELIVERED, SKIP, LEAD_MISSING, FATAL = "delivered", "skip", "lead-missing", "fatal"
# A herdr_send.py or decision-log call that runs this long is killed (spec: Leader-Wake Daemon, failure classes).
PROC_TIMEOUT_SECONDS = 120.0
TIMEOUT_EXIT = 124


def proc_runner(argv: list[str], env: Mapping[str, str] | None, timeout: float = PROC_TIMEOUT_SECONDS) -> Completed:
    """Run argv without a shell and return its exit code and output; a timeout is exit 124, a logged skip."""
    try:
        return run_bounded(argv, env, timeout)
    except subprocess.TimeoutExpired:
        return TIMEOUT_EXIT, "", f"{Path(argv[1] if len(argv) > 1 else argv[0]).name} timed out after {timeout:g} s"


@dataclass(frozen=True)
class SendResult:
    """The classified outcome of one prompt to a lead (spec: Leader-Wake Daemon, exit codes)."""

    outcome: str
    code: int
    kept: bool
    message_id: str
    detail: str
    tier: str = ""


def _report(stdout: str) -> dict:
    try:
        report = json.loads(stdout.strip().splitlines()[-1]) if stdout.strip() else {}
    except json.JSONDecodeError:
        return {}
    return report if isinstance(report, dict) else {}


FATAL_CODES = (2, 14, 21)


def classify(code: int, report: dict) -> str:
    """Sort a herdr_send exit into delivered, skip, lead-missing, or fatal.

    Only the exits the spec names are fatal; any code it does not list is a logged skip retried next tick.
    """
    refusal = report.get("last_refusal") or {}
    reason = refusal.get("reason") or ""
    if not code:
        return DELIVERED
    if code in FATAL_CODES or (code == 10 and reason == "no_profile"):
        return FATAL
    return _classify_missing(report, reason, refusal.get("detail") or "") if code == 13 else SKIP


def _classify_missing(report: dict, reason: str, detail: str) -> str:
    """Sort exit 13: a dead target is skipped, a missing lead backs off, anything else is fatal."""
    if report.get("result") == "dead":
        return SKIP
    if reason == "target_missing" or detail.startswith("No agents found"):
        return LEAD_MISSING
    return FATAL


def delivery_flags(kind: dict) -> list[str]:
    """Return the lead kind's delivery tier: tier 1 is a plain prompt, tier 2 adds --tui; never --raw-fallback."""
    delivery = kind.get("delivery") or {}
    return ["--tui", delivery["tui"]] if delivery.get("mode") == "run" else []


class Gate:
    """The herdr_send.py wrapper as the daemon uses it: external caller, role leader-wake."""

    def __init__(self, herdr_send: Path, run: ProcRunner) -> None:
        self.base = [sys.executable, str(herdr_send)]
        self.run = run

    def prompt(self, target: str, text: str, kind: dict) -> SendResult:
        """Send one line with no header (the reserved role and the WAKE prefix name it); never waits.

        A working lead is sent to: the agent queues or steers the message itself (spec: Leader-Wake Daemon).
        """
        argv = [*self.base, "prompt", target, "--text", text, "--from-role", ROLE, "--external-caller",
                "--no-header", "--wait", "0", *delivery_flags(kind)]
        code, stdout, stderr = self.run(argv, None)
        report = _report(stdout)
        refusal = report.get("last_refusal") or {}
        return SendResult(outcome=classify(code, report), code=code, kept=bool(report.get("kept")),
                          message_id=str(report.get("message_id") or ""),
                          detail=str(refusal.get("detail") or stderr.strip()), tier=str(report.get("tier") or ""))

    def drop(self, message_id: str) -> None:
        """Drop one saved message so a stale wake is never delivered later."""
        self._checked([*self.base, "pending", "drop", message_id])

    def sweep(self, target: str) -> None:
        """Drop every saved leader-wake message for the target (Q16)."""
        self._checked([*self.base, "pending", "drop", "--target", target, "--from-role", ROLE])

    def _checked(self, argv: list[str]) -> None:
        code, _, stderr = self.run(argv, None)
        if code in (2, 14, 21):
            raise ConfigFatal(f"herdr_send.py {' '.join(argv[2:4])} exited {code}: {stderr.strip()}")


BOX_EMPTY = "The lead's input box is empty again."
DRAFT_CHANGED = "The draft in the lead's input box changed; a new card tracks the new draft."


class DecisionLog:
    """The decision-log CLI, used only to open and close the stuck-input operator card."""

    def __init__(self, decision_log: Path, run: ProcRunner, env: Mapping[str, str]) -> None:
        self.base = [sys.executable, str(decision_log)]
        self.run = run
        self.env = env

    def _env(self, work_area: str) -> dict[str, str]:
        """Pin the lead's work area so --fleet strict mode finds its log and never the per-user one.

        DECISION_LOG_FILE is dropped, because it would name a file ahead of the work area's fleet log.
        """
        env = {key: value for key, value in self.env.items() if key != "DECISION_LOG_FILE"}
        return {**env, "AGENT_WORK_ROOT": work_area}

    def open_card(self, work_area: str, key: str, lead: str) -> Completed:
        """Open (or report the already open) stuck-input card for this draft."""
        argv = [*self.base, "add", "--fleet",
                f"The {lead} input box has held the same unsubmitted draft for several ticks. Clear or submit it?",
                "--option", "Clear the draft", "--option", "Submit the draft", "--recommend", "A",
                "--reason", "A stale draft blocks every send to the lead, wakes included.",
                "--default", "leader-wake keeps re-checking each tick and closes this card once the box is empty.",
                "--requester", ROLE, "--key", key]
        return self.run(argv, self._env(work_area))

    def close_card(self, work_area: str, key: str, reason: str) -> Completed:
        """Withdraw the stuck-input card with reason: the box is empty again, or the draft changed."""
        argv = [*self.base, "close", "--fleet", "--key", key, "--reason", reason]
        return self.run(argv, self._env(work_area))

    @staticmethod
    def fleet_log(work_area: str) -> Path:
        """Return the fleet decision log that --fleet resolves for this work area."""
        return Path(work_area) / "agent_files" / "lead" / "decisions.yaml"

    def init_log(self, work_area: str) -> Completed:
        """Create the work area's fleet decision log."""
        return self.run([*self.base, "init", "--fleet"], self._env(work_area))

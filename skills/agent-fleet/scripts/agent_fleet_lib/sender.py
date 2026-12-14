"""Calls to the herdr_send.py gate and the decision-log CLI, always as argv lists without a shell."""

from __future__ import annotations

import json
import subprocess
import sys
import tempfile
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from pathlib import Path

from .bounded import Completed, run_bounded
from .errors import ConfigFatal, FleetError
from .workroot import config_for

ROLE = "fleet-monitor"
ProcRunner = Callable[[list[str], Mapping[str, str] | None], Completed]

DELIVERED, SKIP, LEAD_MISSING, FATAL = "delivered", "skip", "lead-missing", "fatal"
# A send that may or may not have landed: a timeout or an exit the spec does not list (spec: Wake Identity).
AMBIGUOUS = "ambiguous"
# A herdr_send.py or decision-log call that runs this long is killed (spec: Fleet Monitor Daemon, failure classes).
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
    """The classified outcome of one prompt to a lead (spec: Fleet Monitor Daemon, exit codes)."""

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
# Every herdr_send.py exit the spec lists; any other exit cannot be classified as delivered or not delivered.
LISTED_CODES = frozenset({0, 2, 10, 11, 12, 13, 14, 20, 21})


def classify(code: int, report: dict) -> str:
    """Sort a herdr_send exit into delivered, skip, lead-missing, fatal, or ambiguous.

    Only the exits the spec names are fatal; a timeout or any code it does not list is ambiguous, retried next tick
    under the same wake id.
    """
    refusal = report.get("last_refusal") or {}
    reason = refusal.get("reason") or ""
    if not code:
        return DELIVERED
    if code == TIMEOUT_EXIT or code not in LISTED_CODES:
        return AMBIGUOUS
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


def wake_ping(path: str, reasons: list[str]) -> str:
    """Return a long wake pointer; the gate adds the standard agent header."""
    return f"WAKE {path}: {', '.join(reasons)}"


def report_ping(path: str) -> str:
    """Return a long report pointer; the gate adds the standard agent header."""
    return f"REPORT: {path}"


class Gate:
    """The herdr_send.py wrapper as the daemon uses it: external caller, role fleet-monitor."""

    def __init__(self, herdr_send: Path, run: ProcRunner) -> None:
        self.base = [sys.executable, str(herdr_send)]
        self.run = run

    def prompt(self, target: str, text: str, kind: dict) -> SendResult:
        """Send the complete body or file pointer with the standard header; never waits.

        A working lead is sent to: the agent queues or steers the message itself (spec: Fleet Monitor Daemon).
        --no-handoff keeps a refused wake out of the background deliverer, since the daemon drops it.
        """
        # --file preserves the already quoted/measured body; --text decodes literal backslash-n.
        with tempfile.TemporaryDirectory(prefix="fleet-monitor-send-") as directory:
            payload = Path(directory) / "message.txt"
            payload.write_text(text, encoding="utf-8")
            argv = [*self.base, "prompt", target, "--file", str(payload), "--from-role", ROLE, "--external-caller",
                    "--wait", "0", "--no-handoff", *delivery_flags(kind)]
            code, stdout, stderr = self.run(argv, None)
        report = _report(stdout)
        refusal = report.get("last_refusal") or {}
        return SendResult(outcome=classify(code, report), code=code, kept=bool(report.get("kept")),
                          message_id=str(report.get("message_id") or ""),
                          detail=str(refusal.get("detail") or stderr.strip()), tier=str(report.get("tier") or ""))

    def drop(self, message_id: str) -> None:
        """Drop one saved message so a stale wake is never delivered later."""
        report = self._checked([*self.base, "pending", "drop", message_id])
        if message_id not in report.get("dropped", []):
            raise FleetError(f"pending drop did not confirm {message_id}; retain its notification file")

    def sweep(self, target: str) -> str | None:
        """Drop every saved fleet-monitor message for the target (Q16).

        A missing target is lead-missing under the same classify rule as a prompt.
        Every other failure still raises.
        """
        argv = [*self.base, "pending", "drop", "--target", target, "--from-role", ROLE]
        code, stdout, stderr = self.run(argv, None)
        if code and classify(code, _report(stdout)) == LEAD_MISSING:
            return LEAD_MISSING
        self._refuse(code, argv, stderr)
        return None

    def _checked(self, argv: list[str]) -> dict:
        code, stdout, stderr = self.run(argv, None)
        self._refuse(code, argv, stderr)
        return _report(stdout)

    def _refuse(self, code: int, argv: list[str], stderr: str) -> None:
        """Raise the same error _checked always raised; a zero exit raises nothing."""
        if code:
            error = ConfigFatal if code in FATAL_CODES else FleetError
            raise error(f"herdr_send.py {' '.join(argv[2:4])} exited {code}: {stderr.strip()}")


BOX_EMPTY = "The lead's input box is empty again."
DRAFT_CHANGED = "The draft in the lead's input box changed; a new card tracks the new draft."


class DecisionLog:
    """The decision-log CLI, used to open and close the stuck-input and no-idle operator cards."""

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
                "--default", "fleet-monitor keeps re-checking each tick and closes this card once the box is empty.",
                "--requester", ROLE, "--key", key]
        return self.run(argv, self._env(work_area))

    def open_no_idle_card(self, work_area: str, key: str, lead: str, reason: str, count: int) -> Completed:
        """Open (or report the already open) no-idle operator card for a lead that keeps missing its outcome."""
        argv = [*self.base, "add", "--fleet",
                f"Lead {lead} has missed {count} no-idle outcome windows after a {reason} wake. Inspect it?",
                "--option", "Inspect the lead", "--option", "Leave it to the daemon", "--recommend", "A",
                "--reason", "A lead that ends its wakes idle leaves the fleet stalled.",
                "--default", "fleet-monitor keeps checking and closes this card once a visible outcome appears.",
                "--requester", ROLE, "--key", key]
        return self.run(argv, self._env(work_area))

    def open_hung_lead_card(self, work_area: str, key: str, lead: str) -> Completed:
        """Open (or report the already open) no-idle card for a lead hung before any delivered wake."""
        argv = [*self.base, "add", "--fleet",
                f"Lead {lead}'s pane has been blocked or unknown for one outcome window before any delivered wake. "
                "Inspect it?",
                "--option", "Inspect the lead", "--option", "Leave it to the daemon", "--recommend", "A",
                "--reason", "No wake reaches a hung lead, so the fleet stalls until it is unblocked.",
                "--default", "fleet-monitor keeps checking and closes this card once a visible outcome appears.",
                "--requester", ROLE, "--key", key]
        return self.run(argv, self._env(work_area))

    def open_lead_missing_card(self, work_area: str, key: str, lead: str, detail: str) -> Completed:
        """Open (or report the already open) operator card for a lead missing by name for one outcome window."""
        argv = [*self.base, "add", "--fleet",
                f"Lead {lead} has been missing for one outcome window: {detail}. Repair its herdr name?",
                "--option", "Rename the lead's pane", "--option", "Update leads[].name", "--recommend", "A",
                "--reason", "No wake reaches a missing lead, so the fleet stalls until it is found.",
                "--default", "fleet-monitor keeps looking each tick and closes this card once it finds the lead.",
                "--requester", ROLE, "--key", key]
        return self.run(argv, self._env(work_area))

    def open_board_card(self, work_area: str, key: str, lead: str, detail: str) -> Completed:
        """Open (or report the already open) operator card for a board that does not parse (R-FLEET-066)."""
        argv = [*self.base, "add", "--fleet",
                f"Lead {lead}'s task board does not parse: {detail}. Repair the board?",
                "--option", "Repair the board", "--option", "Restore the last good copy", "--recommend", "A",
                "--reason", "The daemon is reading the board's last good copy, which misses every later change.",
                "--default", "fleet-monitor keeps using the last good copy and closes this card once the board parses.",
                "--requester", ROLE, "--key", key]
        return self.run(argv, self._env(work_area))

    def open_watchdog_card(self, work_area: str, key: str, fleet: str, reason: str) -> Completed:
        """Open (or report the already open) watchdog card when the policy names no operator inbox."""
        argv = [*self.base, "add", "--fleet", f"Fleet {fleet}: {reason}. Inspect and restart the daemon?",
                "--option", "Inspect and restart the daemon", "--option", "Leave it", "--recommend", "A",
                "--reason", "A silent daemon disables every no-idle check.",
                "--default", "The watchdog keeps checking and closes this card once the daemon recovers.",
                "--requester", "fleet-monitor-watchdog", "--key", key]
        return self.run(argv, self._env(work_area))

    def close_card(self, work_area: str, key: str, reason: str) -> Completed:
        """Withdraw the stuck-input card with reason: the box is empty again, or the draft changed."""
        argv = [*self.base, "close", "--fleet", "--key", key, "--reason", reason]
        return self.run(argv, self._env(work_area))

    def fleet_log(self, work_area: str) -> Path:
        """Return the fleet decision log that --fleet resolves for this work area: {root}/lead/decisions.yaml."""
        return config_for(self._env(work_area), Path(work_area), work_root=Path(work_area)).root_dir() / "lead" / \
            "decisions.yaml"

    def init_log(self, work_area: str) -> Completed:
        """Create the work area's fleet decision log."""
        return self.run([*self.base, "init", "--fleet"], self._env(work_area))

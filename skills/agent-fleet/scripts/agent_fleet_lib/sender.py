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

DELIVERED, SKIP, CAPTAIN_MISSING, FATAL = "delivered", "skip", "captain-missing", "fatal"
# A send that may or may not have landed: a timeout or an exit the spec does not list (spec: Wake Identity).
AMBIGUOUS = "ambiguous"
# A herdr_send.py or decision-log call that runs this long is killed (spec: Fleet Monitor Daemon, failure classes).
PROC_TIMEOUT_SECONDS = 120.0
TIMEOUT_EXIT = 124
FATAL_CODES = (2, 14, 21)
# Every herdr_send.py exit the spec lists; any other exit cannot be classified as delivered or not delivered.
LISTED_CODES = frozenset({0, 2, 10, 11, 12, 13, 14, 20, 21})


def proc_runner(argv: list[str], env: Mapping[str, str] | None, timeout: float = PROC_TIMEOUT_SECONDS) -> Completed:
    """Run argv without a shell and return its exit code and output; a timeout is exit 124, a logged skip."""
    try:
        return run_bounded(argv, env, timeout)
    except subprocess.TimeoutExpired:
        return TIMEOUT_EXIT, "", f"{Path(argv[1] if len(argv) > 1 else argv[0]).name} timed out after {timeout:g} s"


@dataclass(frozen=True)
class SendResult:
    """The classified outcome of one prompt to a captain (spec: Fleet Monitor Daemon, exit codes)."""

    outcome: str
    code: int
    kept: bool
    message_id: str
    detail: str
    tier: str = ""


def _report(stdout: str) -> dict:
    """Return the JSON report on the last line of herdr_send.py output, or {} when there is none."""
    try:
        report = json.loads(stdout.strip().splitlines()[-1]) if stdout.strip() else {}
    except json.JSONDecodeError:
        return {}
    return report if isinstance(report, dict) else {}


def classify(code: int, report: dict) -> str:
    """Sort a herdr_send exit into delivered, skip, captain-missing, fatal, or ambiguous.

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
    """Sort exit 13: a dead target is skipped, a missing captain backs off, anything else is fatal."""
    if report.get("result") == "dead":
        return SKIP
    if reason == "target_missing" or detail.startswith("No agents found"):
        return CAPTAIN_MISSING
    return FATAL


def delivery_flags(kind: dict) -> list[str]:
    """Return the captain kind's delivery tier: tier 1 is a plain prompt, tier 2 adds --tui; never --raw-fallback."""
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

    def __init__(self, herdr_send: Path, run: ProcRunner, fleet: str | None = None) -> None:
        self.base = [sys.executable, str(herdr_send)]
        self.run = run
        self.identity = f"{ROLE}@{fleet}" if fleet else ROLE

    def prompt(self, target: str, text: str, kind: dict) -> SendResult:
        """Send the complete body or file pointer with the standard header; never waits.

        A working captain is sent to: the agent queues or steers the message itself (spec: Fleet Monitor Daemon).
        --no-handoff keeps a refused wake out of the background deliverer, since the daemon drops it.
        """
        # --file preserves the already quoted/measured body; --text decodes literal backslash-n.
        with tempfile.TemporaryDirectory(prefix="fleet-monitor-send-") as directory:
            payload = Path(directory) / "message.txt"
            payload.write_text(text, encoding="utf-8")
            argv = [*self.base, "prompt", target, "--file", str(payload), "--from", self.identity, "--external-caller",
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
        """Drop every saved fleet-monitor message for the target.

        A missing target is captain-missing under the same classify rule as a prompt.
        Every other failure still raises.
        """
        argv = [*self.base, "pending", "drop", "--target", target, "--from", self.identity]
        code, stdout, stderr = self.run(argv, None)
        if code and classify(code, _report(stdout)) == CAPTAIN_MISSING:
            return CAPTAIN_MISSING
        self._refuse(code, argv, stderr)
        return None

    def _checked(self, argv: list[str]) -> dict:
        """Run argv and return its JSON report; a nonzero exit raises."""
        code, stdout, stderr = self.run(argv, None)
        self._refuse(code, argv, stderr)
        return _report(stdout)

    def _refuse(self, code: int, argv: list[str], stderr: str) -> None:
        """Raise for a nonzero exit: ConfigFatal for a fatal code, else FleetError."""
        if code:
            error = ConfigFatal if code in FATAL_CODES else FleetError
            raise error(f"herdr_send.py {' '.join(argv[2:4])} exited {code}: {stderr.strip()}")


BOX_EMPTY = "The captain's input box is empty again."
DRAFT_CHANGED = "The draft in the captain's input box changed; a new card tracks the new draft."


class DecisionLog:
    """The decision-log CLI, used to open and close the daemon's and the watchdog's keyed operator cards."""

    def __init__(self, decision_log: Path, run: ProcRunner, env: Mapping[str, str]) -> None:
        self.base = [sys.executable, str(decision_log)]
        self.run = run
        self.env = env

    def _env(self, work_area: str) -> dict[str, str]:
        """Pin the captain's work area so --fleet strict mode finds its log and never the per-user one.

        DECISION_LOG_FILE is dropped, because it would name a file ahead of the work area's fleet log.
        """
        env = {key: value for key, value in self.env.items() if key != "DECISION_LOG_FILE"}
        return {**env, "AGENT_WORK_ROOT": work_area}

    def _add(self, work_area: str, key: str, *, question: str, options: tuple[str, str], reason: str, default: str,
             requester: str = ROLE) -> Completed:
        """Open (or report the already open) keyed fleet card, recommending the first option."""
        argv = [*self.base, "add", "--fleet", question, "--option", options[0], "--option", options[1],
                "--recommend", "A", "--reason", reason, "--default", default, "--requester", requester, "--key", key]
        return self.run(argv, self._env(work_area))

    def open_card(self, work_area: str, key: str, captain: str) -> Completed:
        """Open the stuck-input card for this draft."""
        return self._add(
            work_area, key,
            question=f"The {captain} input box has held the same unsubmitted draft for several ticks. "
                     "Clear or submit it?",
            options=("Clear the draft", "Submit the draft"),
            reason="A stale draft blocks every send to the captain, wakes included.",
            default="fleet-monitor keeps re-checking each tick and closes this card once the box is empty.")

    def open_no_idle_card(self, work_area: str, key: str, captain: str, reason: str, count: int) -> Completed:
        """Open the no-idle card for a captain that keeps missing its outcome."""
        return self._add(
            work_area, key,
            question=f"Captain {captain} has missed {count} no-idle outcome windows after a {reason} wake. Inspect it?",
            options=("Inspect the captain", "Leave it to the daemon"),
            reason="A captain that ends its wakes idle leaves the fleet stalled.",
            default="fleet-monitor keeps checking and closes this card once a visible outcome appears.")

    def open_hung_captain_card(self, work_area: str, key: str, captain: str) -> Completed:
        """Open the no-idle card for a captain hung before any delivered wake."""
        return self._add(
            work_area, key,
            question=f"Captain {captain}'s pane has been blocked or unknown for one outcome window "
                     "before any delivered "
                     "wake. Inspect it?",
            options=("Inspect the captain", "Leave it to the daemon"),
            reason="No wake reaches a hung captain, so the fleet stalls until it is unblocked.",
            default="fleet-monitor keeps checking and closes this card once a visible outcome appears.")

    def open_captain_missing_card(self, work_area: str, key: str, captain: str, detail: str) -> Completed:
        """Open the card for a captain missing by name for one outcome window."""
        return self._add(
            work_area, key,
            question=f"Captain {captain} has been missing for one outcome window: {detail}. Repair its herdr name?",
            options=("Rename the captain's pane", "Update captains[].name"),
            reason="No wake reaches a missing captain, so the fleet stalls until it is found.",
            default="fleet-monitor keeps looking each tick and closes this card once it finds the captain.")

    def open_board_card(self, work_area: str, key: str, captain: str, detail: str) -> Completed:
        """Open the card for a board that does not parse (R-FLEET-066)."""
        return self._add(
            work_area, key,
            question=f"Captain {captain}'s task board does not parse: {detail}. Repair the board?",
            options=("Repair the board", "Restore the last good copy"),
            reason="The daemon is reading the board's last good copy, which misses every later change.",
            default="fleet-monitor keeps using the last good copy and closes this card once the board parses.")

    def open_watchdog_card(self, work_area: str, key: str, fleet: str, reason: str) -> Completed:
        """Open the watchdog card used when the policy names no operator inbox."""
        return self._add(
            work_area, key,
            question=f"Fleet {fleet}: {reason}. Inspect and restart the daemon?",
            options=("Inspect and restart the daemon", "Leave it"),
            reason="A silent daemon disables every no-idle check.",
            default="The watchdog keeps checking and closes this card once the daemon recovers.",
            requester="fleet-monitor-watchdog")

    def open_note_card(self, work_area: str, key: str, title: str, context: str, requester: str) -> Completed:
        """Open the question card of an agent note: owner operator, the title as its question, the body as context.

        The context goes as --context=VALUE and the title after --, so a body or title that starts with a dash is
        still read as text.
        """
        argv = [*self.base, "add", "--fleet", "--type", "question", "--owner", "operator", f"--context={context}",
                "--requester", requester, "--key", key, "--", title]
        return self.run(argv, self._env(work_area))

    def close_card(self, work_area: str, key: str, reason: str) -> Completed:
        """Withdraw the stuck-input card with reason: the box is empty again, or the draft changed."""
        argv = [*self.base, "close", "--fleet", "--key", key, "--reason", reason]
        return self.run(argv, self._env(work_area))

    def fleet_log(self, work_area: str) -> Path:
        """Return the fleet decision log that --fleet resolves for this work area: {root}/_data/decisions.yaml."""
        config = config_for(self._env(work_area), Path(work_area), work_root=Path(work_area))
        return config.data_dir() / "decisions.yaml"

    def init_log(self, work_area: str) -> Completed:
        """Create the work area's fleet decision log."""
        return self.run([*self.base, "init", "--fleet"], self._env(work_area))

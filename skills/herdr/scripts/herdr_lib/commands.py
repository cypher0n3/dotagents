"""Command implementations for herdr_send.py.

Every command returns (report, exit_code). The report is one structured document that says
what happened, why, and the target's real status when the command returned.
"""

from __future__ import annotations

import hashlib
import os
import re
import sys
import time
from argparse import Namespace
from typing import Any, Callable

from . import cli_tolerance, handoff, long_message, pending
from .backoff import DEFAULT_PROMPT_WAIT, delays
from .checks import (
    check_herdr_env,
    check_lines_empty,
    check_not_blocked,
    check_raw_screen,
    check_raw_state,
    check_state_allowed,
    get_agent_snapshot,
    list_agents,
    load_profiles,
    load_tui_profile,
    read_visible_screen,
    resolve_target,
    verify_state_unchanged,
)
from .errors import SendError
from .exit_codes import (
    EXIT_BLOCKED,
    EXIT_BUSY,
    EXIT_HERDR_ERROR,
    EXIT_INVALID_INPUT,
    EXIT_NOT_IN_HERDR,
    EXIT_SUCCESS,
    EXIT_TARGET_ERROR,
)
from .message import FLEET_MONITOR_NAME, MULTI_LINE_KINDS, fit_line_breaks, format_message, validate_message
from .address import FleetSelection
from .runner import HerdrRunner
from .report import render
from .sender import resolve_sender
from .steer import Steerer, steer_method

Report = dict[str, Any]

# Waiting cannot fix these, so they fail on the first pass.
HARD_EXIT_CODES = {EXIT_TARGET_ERROR, EXIT_NOT_IN_HERDR, EXIT_HERDR_ERROR, EXIT_INVALID_INPUT}
FAIL_FAST_REASONS = {"no_profile"}
# Internal: a send just happened, so check again at once instead of backing off.
RECHECK = "recheck"
# The dead_reason of a message sent into a pane that was blocked right after the send.
UNCONFIRMED = "unconfirmed_blocked"
# The dead_reason of a message that was not sent because an earlier message to the pane is unconfirmed.
EARLIER_UNCONFIRMED = "not_sent_earlier_unconfirmed"
# Refusals that say the profile or detection does not fit the target, not that the target is busy.
# Only these let --raw-fallback (tier 3) send; see references/safe-send.md.
RAW_FALLBACK_REASONS = {"no_profile", "unrecognized_chrome", "target_missing"}
# An exact herdr pane ID, such as w1:p2, as opposed to an agent name.
PANE_ID = re.compile(r"^w[0-9A-Za-z]+:p[0-9A-Za-z]+$")

UNCONFIRMED_NEXT_STEP = (
    "Delivery is unconfirmed: a prompt opened right after the send, so the message may not have arrived, and its "
    "text may have been entered in that prompt (it can be a password or key prompt or a form). It was not resent "
    "and no key was sent after it. Read the pane; answer the prompt only with the user's approval, and resend only "
    "if the message is still needed."
)

EARLIER_NEXT_STEP = (
    "An earlier saved message to this pane is the unconfirmed one (unconfirmed_message_id); your message was not "
    "sent and was moved to dead/, so nothing else goes to the pane. "
)

NEXT_STEPS = {
    "unsafe_submit": "Queued input owns Enter; wait for it to drain. Never press send-now to bypass this check.",
    "typed_text": "Someone has unsubmitted text in the input box; never clear or submit it. Retry later.",
    "blocked": "A dialog is open; answer it only with the user's approval, then retry.",
    "working": "The target is still working and --disable-working is set; retry later or drop the flag.",
    "state_changed": "The target changed state during the checks; retry.",
    "claimed_elsewhere": "Another caller is sending this message now; check pending list for the result.",
    "no_input_frame": "No input box is visible (loading, scrolled, or a dialog); check the pane, then retry.",
    "no_prompt_row": "No prompt row is visible (loading, scrolled, or a dialog); check the pane, then retry.",
    "not_interactive_ready": "herdr says the target is not ready for input; retry later.",
    "unknown_state": "herdr cannot classify the target's state; read the pane before retrying.",
    "missing_field": "herdr returned incomplete agent data; check the herdr version.",
    "no_profile": "No TUI profile matches this target; pass --tui or add a profile.",
    "unrecognized_chrome": "The prompt row is empty but the profile does not know a status line; fix the profile, "
                           "or retry with --tui, then --raw-fallback.",
    "raw_unsafe": "The raw fallback saw a busy or dialog sign on screen; read the pane, then retry later.",
    "target_missing": "No agent has that name or pane ID; check herdr agent list.",
    "target_error": "Check the target name or pane ID with herdr agent list.",
    "not_in_herdr": "Run inside a herdr pane (HERDR_ENV=1).",
    "herdr_error": "herdr failed; check that the herdr server is running, then retry.",
    "invalid_input": "Fix the message text and send again.",
}


class WaitTimeout(cli_tolerance.ToolError):
    """The wait ran out while the target kept refusing."""

    def __init__(self, last: SendError):
        super().__init__(last.message)
        self.last = last


class Waiter:
    """Retry one readiness check with escalating delays until it passes or the deadline passes."""

    def __init__(self, wait: float, interval: float, on_refusal: Callable[[SendError, int], None] | None = None):
        self.start = time.time()
        self.deadline = self.start + max(wait, 0.0)
        self.delays = delays(interval)
        self.attempts = 0
        self.last: SendError | None = None
        self.on_refusal = on_refusal

    def waited(self) -> float:
        """Seconds since the wait started."""
        return round(time.time() - self.start, 1)

    def until_ready(self, attempt: Callable[[], None]) -> None:
        """Run attempt until it passes; raise the hard error or WaitTimeout."""
        while True:
            self.attempts += 1
            try:
                attempt()
                return
            except SendError as e:
                if e.exit_code in HARD_EXIT_CODES or e.reason in FAIL_FAST_REASONS:
                    raise
                if e.reason == RECHECK:
                    continue
                self.last = e
                if self.on_refusal:
                    self.on_refusal(e, self.attempts)
                remaining = self.deadline - time.time()
                if remaining <= 0:
                    raise WaitTimeout(e) from e
                time.sleep(min(next(self.delays), remaining))


class Target:
    """A resolved target and the latest observation of it."""

    def __init__(self, runner: HerdrRunner, args: Namespace, pane_id: str, agent_kind: str, *,
                 fleet: FleetSelection, undetected: str | None = None, name: str = ""):
        self.runner = runner
        # The command's one fleet configuration, shared by target, sender, and inbox resolution.
        self.fleet = fleet
        self.requested = args.target
        # The herdr agent name, which addresses the agent's inbox; the request itself when herdr gave none.
        self.name = name or args.target
        self.pane_id = pane_id
        self.agent_kind = agent_kind
        self.tui_override = args.tui
        self.tui = args.tui or agent_kind
        self.disable_working = args.disable_working
        self.raw_fallback = bool(getattr(args, "raw_fallback", False))
        # Set when resolution itself refused for a raw-fallback reason (agent not detected, no profile).
        self.undetected = undetected
        self.raw_reason: str | None = None
        self.screen_before: list[str] = []
        self.observed: dict[str, Any] = {"input": "unchecked"}

    @property
    def tier(self) -> int:
        """The send tier of the last passed check: 1 agent prompt, 2 --tui pane run, 3 raw fallback."""
        if self.raw_reason:
            return 3
        return 2 if self.tui_override else 1

    def describe(self) -> dict[str, Any]:
        """Return the target block of a report."""
        return {"requested": self.requested, "pane_id": self.pane_id, "tui": self.tui}

    def tier_block(self) -> dict[str, Any]:
        """Return the tier fields of a report."""
        return {"tier": self.tier, "raw_fallback_reason": self.raw_reason}

    def _snapshot(self) -> dict[str, Any]:
        agent = get_agent_snapshot(self.runner, self.pane_id)
        self.observed.update(
            agent_status=agent.get("agent_status"),
            interactive_ready=agent.get("interactive_ready"),
            seq=agent.get("state_change_seq"),
            observed_at=pending.iso(time.time()),
        )
        return agent

    def check_ready(self) -> None:
        """Run every check once; with --raw-fallback, fall back to the raw checks on a profile refusal."""
        self.observed = {"input": "unchecked"}
        self.raw_reason = None
        # The screen the passing check read, so the steer step can tell a new queued row from an old one.
        self.screen_before = []
        if self.undetected:
            self._check_raw(self.undetected)
            return
        try:
            self._check_profile()
        except SendError as e:
            if not self.raw_fallback or e.reason not in RAW_FALLBACK_REASONS:
                raise
            self._check_raw(e.reason)

    def _check_raw(self, reason: str) -> None:
        """Tier 3: no empty-box proof, so refuse on any state or screen sign of a busy target."""
        agent = None if self.undetected == "target_missing" else self._snapshot()
        if agent is not None:
            check_not_blocked(agent, self.runner, self.pane_id)
            check_raw_state(agent)
        try:
            self.screen_before = read_visible_screen(self.runner, self.pane_id, load_profiles().get(self.tui))
            check_raw_screen(self.screen_before, self.tui)
        except SendError as e:
            self.observed["input"] = e.reason
            raise
        if agent is not None:
            verify_state_unchanged(get_agent_snapshot(self.runner, self.pane_id), agent["state_change_seq"])
        self.observed["input"] = "unverified"
        self.raw_reason = reason

    def _check_profile(self) -> None:
        agent = self._snapshot()
        check_not_blocked(agent, self.runner, self.pane_id)
        check_state_allowed(agent, self.disable_working)
        try:
            profile = load_tui_profile(self.agent_kind, self.tui_override)
            self.screen_before = read_visible_screen(self.runner, self.pane_id, profile)
            check_lines_empty(self.screen_before, profile)
        except SendError as e:
            self.observed["input"] = e.reason
            raise
        self.observed["input"] = "empty"
        verify_state_unchanged(get_agent_snapshot(self.runner, self.pane_id), agent["state_change_seq"])

    def refresh(self) -> None:
        """Re-read the agent state after a send, so the report shows status at return."""
        if self.undetected == "target_missing":
            self.observed["input"] = "submitted"
            return
        try:
            self._snapshot()
            self.observed["input"] = "submitted"
        except SendError as e:
            self.observed["refresh_error"] = e.message

    def blocked_after_send(self) -> str | None:
        """Re-read the state once after a send; when a prompt is open, return the visible screen, else None.

        A pane herdr no longer lists has no state to read, and a read failure cannot show a prompt,
        so it is recorded on the report and counts as no prompt.
        """
        if self.undetected == "target_missing":
            return None
        try:
            agent = get_agent_snapshot(self.runner, self.pane_id)
        except SendError as e:
            self.observed["post_send_error"] = e.message
            return None
        # Not _snapshot: observed["agent_status"] stays the status the passing check saw, which steering reads.
        self.observed["post_send_status"] = agent.get("agent_status")
        if agent.get("agent_status") != "blocked":
            return None
        try:
            return "\n".join(read_visible_screen(self.runner, self.pane_id)).strip() or "(screen empty)"
        except SendError:
            return "(screen unavailable)"

    def send_argv(self, text: str, tui: str | None = None) -> list[str]:
        """Return the herdr argv that delivers text: agent prompt for tier 1, else pane run (send-text + Enter).

        A message saved for xorc always uses pane run, since herdr agent prompt refuses xorc.
        """
        if self.tier > 1 or (tui or self.tui) == "xorc":
            return ["pane", "run", self.pane_id, text]
        return ["agent", "prompt", self.pane_id, text]


def read_message_text(args: Namespace) -> str:
    """Read message text from --text, --file, or stdin."""
    if args.text is not None:
        return args.text

    if args.file:
        try:
            return args.file.read_text(encoding="utf-8").strip()
        except OSError as e:
            raise SendError(EXIT_INVALID_INPUT, f"Failed to read file: {e}") from e

    return cli_tolerance.stdin_message().strip()


def refusal_block(error: SendError | None) -> dict[str, Any] | None:
    """Return the last_refusal block of a report."""
    if error is None:
        return None
    return {"code": error.exit_code, "reason": error.reason, "detail": error.message}


def next_step(reason: str | None, message_id: str | None = None) -> str:
    """Say what the caller should do next."""
    step = NEXT_STEPS.get(reason or "", "Read the target pane before retrying.")
    if message_id:
        step += (
            f" Message {message_id} stays saved; the next herdr_send.py prompt to this target delivers it first,"
            f" or remove it with: herdr_send.py pending drop {message_id}"
        )
    return step


def error_report(command: str, error: SendError) -> tuple[Report, int]:
    """Build a report for a failure before any target was resolved."""
    report = {
        "command": command,
        "result": "error",
        "exit_code": error.exit_code,
        "last_refusal": refusal_block(error),
        "next_step": next_step(error.reason),
    }
    return report, error.exit_code


def _own_pane(args: Namespace) -> str | None:
    """The caller's pane, or None for an external caller, which has no pane."""
    if getattr(args, "external_caller", False):
        return None
    return os.environ.get("HERDR_PANE_ID")


def _resolve(runner: HerdrRunner, args: Namespace) -> Target:
    """Resolve args.target; with --raw-fallback, keep a target whose detection or profile refused for tier 3."""
    raw = bool(getattr(args, "raw_fallback", False))
    fleet = FleetSelection()
    try:
        pane_id, name, agent_kind = resolve_target(
            runner, args.target, args.expect_kind, _own_pane(args), dry_run=bool(getattr(args, "dry_run", False)),
            fleet=fleet)
    except SendError as e:
        # Tier 3 may reach a pane herdr no longer detects as an agent, but only by exact pane ID.
        if raw and e.reason == "target_missing" and PANE_ID.match(args.target or ""):
            return Target(runner, args, args.target, "", fleet=fleet, undetected="target_missing")
        raise
    try:
        load_tui_profile(agent_kind, args.tui)
    except SendError as e:
        if raw and e.reason == "no_profile":
            return Target(runner, args, pane_id, agent_kind, fleet=fleet, undetected="no_profile", name=name)
        raise
    return Target(runner, args, pane_id, agent_kind, fleet=fleet, name=name)


def _keeps_line_breaks(target: Target) -> bool:
    """Whether the send path delivers line breaks as one message: tier 1 to a verified kind only."""
    return (target.tui_override is None and not target.raw_fallback and target.undetected is None
            and target.tui in MULTI_LINE_KINDS)


def resolve_for_delivery(runner: HerdrRunner, args: Namespace) -> Target:
    """Resolve a target for the background deliverer, with the options the caller saved."""
    return _resolve(runner, args)


def _base_report(command: str, target: Target, waiter: Waiter) -> Report:
    return {
        "command": command,
        "result": None,
        "exit_code": EXIT_SUCCESS,
        "target": target.describe(),
        "waited_s": waiter.waited(),
        "attempts": waiter.attempts,
        "last_refusal": refusal_block(waiter.last),
        "status_at_return": target.observed,
        **target.tier_block(),
    }


def _apply_failure(report: Report, error: SendError, timed_out: bool, message_id: str | None) -> int:
    if error.exit_code in HARD_EXIT_CODES:
        result = "error"
    else:
        result = "timeout" if timed_out else "refused"
    report.update(
        result=result,
        exit_code=error.exit_code,
        last_refusal=refusal_block(error),
        next_step=next_step(error.reason, message_id),
    )
    return error.exit_code


def _wait_checks(args: Namespace, target: Target) -> tuple[Waiter, SendError | None, bool]:
    """Wait for the target to pass every check, without sending."""
    waiter = Waiter(args.wait or 0.0, args.interval)
    try:
        waiter.until_ready(target.check_ready)
    except WaitTimeout as e:
        return waiter, e.last, bool(args.wait)
    except SendError as e:
        return waiter, e, False
    return waiter, None, False


def _saved_view(pane_id: str) -> dict[str, Any]:
    """Saved and dead messages for a target, read without changing anything."""
    store = pending.PaneStore(pane_id)
    return {
        "pending_for_target": [pending.summarize(r) for r in store.waiting()],
        "dead_for_target": store.all_dead(),
    }


def run_check(args: Namespace, runner: HerdrRunner) -> tuple[Report, int]:
    """Run every check, retrying until ready or the wait runs out; never send or change saved messages."""
    check_herdr_env()
    target = _resolve(runner, args)
    waiter, error, timed_out = _wait_checks(args, target)
    report = _base_report("check", target, waiter)
    report.update(_saved_view(target.pane_id))
    if error is not None:
        return report, _apply_failure(report, error, timed_out, None)
    report.update(result="ready", next_step="The target is ready; nothing was sent.")
    return report, EXIT_SUCCESS


class Delivery:
    """Deliver a target's saved messages oldest first, ending with this caller's own."""

    def __init__(self, target: Target, store: pending.PaneStore, own_id: str, sender: str | None):
        self.target = target
        self.store = store
        self.own_id = own_id
        self.sender = sender
        self.delivered_first: list[str] = []
        self.outcome: dict[str, Any] | None = None

    def _settled_elsewhere(self) -> dict[str, Any] | None:
        """Return the final state of this caller's message if another sender settled it."""
        if any(r["message_id"] == self.own_id for r in self.store.waiting()):
            return None
        sent = self.store.sent(self.own_id)
        if sent is not None:
            return {"result": "sent", "delivered_by": sent.get("delivered_by")}
        dead = self.store.dead(self.own_id)
        if dead is not None and dead.get("dead_reason") == UNCONFIRMED:
            return {"result": "unconfirmed", "dead_reason": UNCONFIRMED, "may_have_been_entered": True,
                    "unconfirmed_message_id": self.own_id}
        if dead is not None:
            return {"result": "dead", "dead_reason": dead.get("dead_reason")}
        return None

    def attempt(self) -> None:
        """Check the target, then send the oldest waiting message; succeed once this caller's is sent."""
        self.outcome = self._settled_elsewhere()
        if self.outcome is not None:
            return
        self.target.check_ready()
        waiting = self.store.waiting()
        if not waiting:
            raise SendError(EXIT_BUSY, "Another caller is sending this message now", "claimed_elsewhere")
        record = self.store.claim(waiting[0]["message_id"], self.sender)
        if record is None:
            raise SendError(EXIT_BUSY, "Another caller claimed the next message first", RECHECK)
        try:
            self.target.runner.send(self.target.send_argv(record["text"], record.get("tui")))
        except SendError:
            # herdr may have typed the text before failing, so a resend could deliver it twice.
            self.store.kill(record["message_id"], "send_failed", ".sending")
            raise
        # One re-read after the one-step send; a prompt now open means the text may not have arrived.
        screen = self.target.blocked_after_send()
        if screen is not None:
            self._settle_unconfirmed(record, screen)
            return
        self.store.mark_sent(record["message_id"], self.sender)
        steer = Steerer(self.target.runner, self.target.pane_id, time.sleep).after_send(
            record["text"], record.get("tui") or self.target.tui, self.target.observed.get("agent_status"),
            self.target.screen_before)
        if record["message_id"] != self.own_id:
            self.delivered_first.append(record["message_id"])
            raise SendError(EXIT_BUSY, "Delivered an older saved message first", RECHECK)
        self.outcome = {"result": "sent", "delivered_by": self.sender, "steer": steer}

    def _settle_unconfirmed(self, record: dict[str, Any], screen: str) -> None:
        """Retire a message sent into a blocked pane: never resent, never sent, no more keys."""
        message_id = record["message_id"]
        self.store.kill(message_id, UNCONFIRMED, ".sending")
        # Nothing else goes to a pane with a prompt open: every waiting message, this caller's own included, dies.
        not_sent = [w["message_id"] for w in self.store.waiting()
                    if self.store.kill(w["message_id"], EARLIER_UNCONFIRMED) is not None]
        reason = EARLIER_UNCONFIRMED if message_id != self.own_id else UNCONFIRMED
        self.outcome = {"result": "unconfirmed", "dead_reason": reason, "screen": screen,
                        "may_have_been_entered": True, "unconfirmed_message_id": message_id,
                        "not_sent": not_sent}

    def note_refusal(self, error: SendError, attempts: int) -> None:
        """Record the latest refusal on the saved message."""
        self.store.update(
            self.own_id,
            attempts=attempts,
            last_refusal=refusal_block(error),
            status_at_refusal=dict(self.target.observed),
        )


def _new_record(target: Target, text: str, wait: float, args: Namespace) -> dict[str, Any]:
    now = time.time()
    expires = now + max(pending.MIN_TTL, wait)
    return {
        "message_id": pending.new_message_id(now),
        "pane_id": target.pane_id,
        "target": target.requested,
        "tui": target.tui,
        "text": text,
        "sender_pane": _own_pane(args),
        "from_name": args.from_name,
        "created": pending.iso(now),
        "expires": pending.iso(expires),
        "expires_ts": expires,
        "attempts": 0,
        "last_refusal": None,
        # The background deliverer resends with the caller's own options.
        "tui_override": args.tui,
        "disable_working": bool(args.disable_working),
        "raw_fallback": bool(getattr(args, "raw_fallback", False)),
    }


def _dry_run(args: Namespace, target: Target, text: str) -> tuple[Report, int]:
    waiter, error, timed_out = _wait_checks(args, target)
    report = _base_report("prompt", target, waiter)
    report.update(dry_run=True, text=text, argv=["herdr", *target.send_argv(text)],
                  steer_method=steer_method(target.tui), **_saved_view(target.pane_id))
    if error is not None:
        return report, _apply_failure(report, error, timed_out, None)
    report.update(result="dry_run", next_step="Dry run: nothing was sent or saved.")
    return report, EXIT_SUCCESS


def run_prompt(args: Namespace, runner: HerdrRunner) -> tuple[Report, int]:
    """Save the message, then deliver this target's saved messages oldest first, retrying until sent."""
    if not args.external_caller:
        check_herdr_env()
    validated = validate_message(read_message_text(args))
    try:
        target = _resolve(runner, args)
    except SendError as e:
        if e.reason == "target_missing" and PANE_ID.match(args.target or ""):
            # herdr listed agents and this pane is not among them, so its saved messages can never go.
            store = pending.PaneStore(args.target)
            for record in store.waiting():
                store.kill(record["message_id"], "target_gone")
        raise
    own_pane = _own_pane(args)
    sender = None if args.no_header else resolve_sender(
        runner, args.from_name, own_pane, external=args.external_caller, target=target.pane_id, fleet=target.fleet)
    if sender is not None:
        args.from_name = sender.full
    validated, long_fields = _place(args, target, validated, own_pane, role=sender.role if sender else None)
    fitted = fit_line_breaks(validated, _keeps_line_breaks(target), sys.stderr)
    text = format_message(fitted, args.from_name, own_pane, bool(args.reply), args.no_header,
                          external=args.external_caller, role=sender.role if sender else None)
    if args.dry_run:
        return _dry_run(args, target, text)

    wait = DEFAULT_PROMPT_WAIT if args.wait is None else args.wait
    store = pending.PaneStore(target.pane_id)
    store.sweep(time.time())
    existing = _hold_prompt(args, target, store, text, fitted=fitted, wait=wait, extra=long_fields)
    delivery = Delivery(target, store, existing["message_id"], own_pane)
    waiter = Waiter(wait, args.interval, delivery.note_refusal)
    error, timed_out = None, False
    try:
        waiter.until_ready(delivery.attempt)
    except WaitTimeout as e:
        error, timed_out = e.last, True
    except SendError as e:
        error = e
    report, code = _prompt_report(
        target=target, waiter=waiter, store=store, delivery=delivery, error=error, timed_out=timed_out
    )
    if timed_out and report["kept"] and not args.no_handoff:
        code = _hand_off(report, store)
    if args.external_caller:
        # herdr_send keeps no send log; the report on stdout is the record (the service's journal keeps it).
        report.update(external_caller=True, from_name=args.from_name)
    return report, code


def _place(args: Namespace, target: Target, text: str, own_pane: str | None, *,
           role: str | None) -> tuple[str, dict[str, Any]]:
    """Return text, or for content over the limit on its delivery path the REPORT pointer to its inbox file, with
    the fields that let a retried prompt find the file again (cli-tolerance.md, Retried Commands)."""
    unified = text.replace("\r\n", "\n").replace("\r", "\n")
    sent = unified if _keeps_line_breaks(target) else cli_tolerance.fold_breaks(unified)
    if not long_message.is_long(sent):
        return text, {}
    # The pointer's header is checked before the file is written, so a refused send leaves no inbox file.
    format_message("REPORT:", args.from_name, own_pane, bool(args.reply), args.no_header,
                   external=args.external_caller, role=role)
    if unified != text:
        cli_tolerance.note_fix(sys.stderr, "read carriage returns in --text as line feeds")
    recipient = long_message.destination(target, own_pane)
    digest = hashlib.sha256(unified.encode("utf-8")).hexdigest()
    fields = {"long_digest": digest, "long_recipient": recipient.identity}
    if not args.dry_run and not _repeat_exempt(args):
        earlier = pending.PaneStore(target.pane_id).recent(digest, args.from_name, time.time(), field="long_digest")
        if earlier is not None and earlier.get("long_pointer") and earlier.get("long_recipient") == recipient.identity:
            return earlier["long_pointer"], {**fields, "long_pointer": earlier["long_pointer"]}
    pointer = long_message.store(recipient, args.from_name, unified, bool(args.dry_run))
    return pointer, {**fields, "long_pointer": pointer}


def _repeat_exempt(args: Namespace) -> bool:
    """Whether a repeat is always saved: the daemon's sends and --again."""
    return (args.external_caller and (args.from_name or "").split("@", 1)[0].casefold() == FLEET_MONITOR_NAME
            or bool(getattr(args, "again", False)))


def _hold_prompt(args: Namespace, target: Target, store: pending.PaneStore, text: str, *, fitted: str,
                 wait: float, extra: dict[str, Any]) -> dict[str, Any]:
    """Save a new prompt, or reuse one delivered within the repeat window. --again always saves."""
    short = len(fitted) < pending.MIN_REPEAT_LENGTH
    existing = None if _repeat_exempt(args) or short else store.recent(text, args.from_name, time.time())
    if existing is None:
        existing = {**_new_record(target, text, wait, args), **extra}
        store.save(existing)
        return existing
    cli_tolerance.note_fix(sys.stderr, "returned the existing message, which already holds this request")
    return existing


def _hand_off(report: Report, store: pending.PaneStore) -> int:
    """Leave a kept message to the pane's background deliverer and report it queued; see safe-send.md."""
    try:
        deliverer = handoff.start_deliverer(store)
    except OSError as e:
        report["handoff_error"] = str(e)
        return report["exit_code"]
    report.update(
        result="queued",
        exit_code=EXIT_SUCCESS,
        deliverer=deliverer,
        log=str(handoff.log_path()),
        next_step=f"Message {report['message_id']} is queued; a background deliverer retries it with every check "
                  "until it lands or expires. See it with: herdr_send.py pending list; a dead one is reported "
                  "to the next prompt to this target.",
    )
    return EXIT_SUCCESS


def _prompt_report(
    *,
    target: Target,
    waiter: Waiter,
    store: pending.PaneStore,
    delivery: Delivery,
    error: SendError | None,
    timed_out: bool,
) -> tuple[Report, int]:
    outcome = delivery.outcome or {}
    if outcome.get("result") == "sent":
        target.refresh()
    report = _base_report("prompt", target, waiter)
    report.update(
        message_id=delivery.own_id,
        delivered_first=delivery.delivered_first,
        delivered_by=outcome.get("delivered_by"),
        steer=outcome.get("steer"),
    )
    kept = any(r["message_id"] == delivery.own_id for r in store.waiting())
    report["kept"] = kept
    if error is not None:
        code = _apply_failure(report, error, timed_out, delivery.own_id if kept else None)
    elif outcome.get("result") == "sent":
        code = EXIT_SUCCESS
        report.update(result="sent", next_step="Delivered.")
    elif outcome.get("result") == "unconfirmed":
        code = EXIT_BLOCKED
        earlier = outcome.get("dead_reason") == EARLIER_UNCONFIRMED
        report.update(result="unconfirmed", exit_code=code, may_have_been_entered=True,
                      blocked_screen=outcome.get("screen"),
                      unconfirmed_message_id=outcome.get("unconfirmed_message_id"), sent=False,
                      not_sent_count=len(outcome.get("not_sent", ())),
                      next_step=(EARLIER_NEXT_STEP if earlier else "") + UNCONFIRMED_NEXT_STEP)
    else:
        code = EXIT_TARGET_ERROR
        report.update(
            result="dead",
            exit_code=code,
            next_step=f"Message was not sent ({outcome.get('dead_reason')}); send it again if it is still needed.",
        )
    report.update(pending_for_target=len(store.waiting()), dead_reported=store.unreported_dead())
    return report, code


def run_run(args: Namespace, runner: HerdrRunner) -> tuple[Report, int]:
    """Send a command line to a shell pane via herdr pane run."""
    check_herdr_env()
    validated = fit_line_breaks(validate_message(read_message_text(args)), False, sys.stderr)
    pane_id = args.pane

    for agent in list_agents(runner):
        if agent.get("pane_id") == pane_id:
            raise SendError(
                EXIT_TARGET_ERROR,
                f"Pane {pane_id} is owned by an agent; use 'prompt' command instead of 'run'",
            )

    argv = ["pane", "run", pane_id, validated]
    report: Report = {"command": "run", "pane_id": pane_id, "exit_code": EXIT_SUCCESS}
    if args.dry_run:
        report.update(result="dry_run", text=validated, argv=["herdr", *argv], next_step="Dry run: nothing was sent.")
        return report, EXIT_SUCCESS

    runner.send(argv)
    report.update(result="sent", next_step="Delivered.")
    return report, EXIT_SUCCESS


def _stores_for(runner: HerdrRunner, target: str | None) -> list[pending.PaneStore]:
    if not target:
        return pending.all_pane_stores()
    if PANE_ID.match(target):
        return [pending.PaneStore(target)]
    # No HERDR_ENV check: resolving a name only needs the herdr CLI, and external callers drop by name.
    pane_id, _, _ = resolve_target(runner, target, None, os.environ.get("HERDR_PANE_ID"))
    return [pending.PaneStore(pane_id)]


def run_pending_list(args: Namespace, runner: HerdrRunner) -> tuple[Report, int]:
    """List saved and dead messages, expiring any that are past their time."""
    panes = []
    for store in _stores_for(runner, args.target_flag or args.target):
        store.sweep(time.time())
        panes.append({
            "pane_id": store.pane_id,
            "waiting": [pending.summarize(r) for r in store.waiting() if _role_matches(r, args.from_name)],
            "dead": [r for r in store.all_dead() if _role_matches(r, args.from_name)],
            "sent": [r for r in store.all_sent() if _role_matches(r, args.from_name)],
        })
    report = {"command": "pending list", "result": "listed", "exit_code": EXIT_SUCCESS, "panes": panes}
    return report, EXIT_SUCCESS


def pending_list_yaml(report: Report, show_all: bool) -> str:
    """Return the pending list report as YAML with each pane's lists capped, then its summary line."""
    counts = {key: sum(len(pane[key]) for pane in report["panes"]) for key in ("waiting", "dead", "sent")}
    panes = [{**pane, **{key: cli_tolerance.output.cap(pane[key], show_all) for key in counts}}
             for pane in report["panes"]]
    line = cli_tolerance.output.summary(", ".join(f"{count} {key}" for key, count in counts.items()))
    return f"{render({**report, 'panes': panes}, True)}\n{line}\n"


def _role_matches(record: dict[str, Any], from_name: str | None) -> bool:
    """True when no role filter is set or the record was saved with that role (old records have none)."""
    return from_name is None or pending.sender_matches(record.get("from_name"), from_name)


def run_pending_drop(args: Namespace, runner: HerdrRunner) -> tuple[Report, int]:
    """Drop saved messages by ID, or every waiting message for one target with --all or --from."""
    bulk = args.all or args.from_name is not None
    if bulk and not args.target:
        raise SendError(EXIT_INVALID_INPUT, "--all or --from needs --target")
    if not bulk and not args.message_ids:
        raise SendError(EXIT_INVALID_INPUT, "Name message IDs to drop, or pass --target with --all or --from")
    dropped, missing = [], list(args.message_ids)
    for store in _stores_for(runner, args.target):
        for record in store.waiting():
            message_id = record["message_id"]
            selected = message_id in missing or (bulk and _role_matches(record, args.from_name))
            # kill claims by rename, so a message another caller is sending now is skipped, not dropped.
            if selected and store.kill(message_id, "dropped") is not None:
                dropped.append(message_id)
                if message_id in missing:
                    missing.remove(message_id)
    code = EXIT_TARGET_ERROR if missing else EXIT_SUCCESS
    report = {
        "command": "pending drop",
        "result": "error" if missing else "dropped",
        "exit_code": code,
        "dropped": dropped,
        "not_found": missing,
        "next_step": (
            "Some IDs were not waiting; see herdr_send.py pending list." if missing
            else "Dropped messages are in dead/ and will never be sent."
        ),
    }
    return report, code

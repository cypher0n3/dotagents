"""The notice agent_mail.py send gives a recipient after it writes an inbox item (spec: docs/specs/agent-mail.md).

The notice goes through the herdr safe-send gate (herdr_lib, the code behind herdr_send.py prompt). A notice that
cannot be sent never undoes the delivery; the caller reports the reason.
"""

from __future__ import annotations

from collections.abc import Callable
from pathlib import Path

from . import fleet_config, herdr_cli_parser, herdr_commands, herdr_errors, herdr_runner

# Reasons a notice is not sent, besides a refusal the gate itself reports.
REASON_NO_NOTIFY = "no-notify"
REASON_ENVOY = "envoy"
# Sends the text to the named agent; returns (sent, reason). Injected in tests, so no pane is needed.
Notifier = Callable[[str, str, str, bool], tuple[bool, str]]


def skip_reason(config: fleet_config.FleetConfig, recipient: str, *, no_notify: bool, notify_envoy: bool) -> str | None:
    """Return why no notice is sent, or None: --no-notify, or an envoy recipient the sender did not ask to notify."""
    if no_notify:
        return REASON_NO_NOTIFY
    if fleet_config.role_of(config, recipient) == "envoy" and not notify_envoy:
        return REASON_ENVOY
    return None


SUBJECT_LIMIT = 200


def notice_text(sender: str, subject: str | None, path: Path) -> str:
    """Return the one-paragraph notice: who sent the item, its subject, and where it is."""
    shown = subject or "(no subject)"
    if len(shown) > SUBJECT_LIMIT:
        shown = shown[:SUBJECT_LIMIT - 3] + "..."
    return f"New inbox item from {sender}: {shown}. Read it at {path}"


def send_through_gate(recipient: str, sender: str, text: str, external: bool) -> tuple[bool, str]:
    """Send text to recipient through the safe-send gate once, queueing it for later when the input is busy."""
    argv = ["prompt", recipient, "--text", text, "--no-header", "--wait", "0"]
    if external:
        argv += ["--external-caller", "--from", sender]
    try:
        args = herdr_cli_parser.setup_arg_parser().parse_args(argv)
        report, code = herdr_commands.run_prompt(args, herdr_runner.HerdrRunner())
    except (herdr_errors.SendError, OSError, SystemExit, ValueError) as error:
        return False, str(error) or "the safe-send gate refused"
    if not code and report.get("result") == "sent":
        return True, ""
    detail = str(report.get("result") or "not sent")
    return False, f"{detail}; kept for later delivery" if report.get("kept") else detail


def result(send: Notifier, recipient: str, sender: str, text: str, external: bool) -> dict:
    """Return the output fields: notified true, or notified false with its reason."""
    sent, reason = send(recipient, sender, text, external)
    return {"notified": True} if sent else {"notified": False, "notify_reason": reason}

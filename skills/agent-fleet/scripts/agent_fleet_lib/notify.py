"""Desktop notifications of operator cards and alerts: one notifier for the daemon and the watchdog.

Spec: Desktop Notifications (R-FLEET-063). Every command is an argv list run without a shell, killed after
TIMEOUT_SECONDS, and untrusted text only ever reaches it as a separate argument, never inside a script.
"""

from __future__ import annotations

import base64
import html
import os
import platform
import shutil
import subprocess
from datetime import datetime, time
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from pathlib import Path

from . import degraded as degraded_mod
from . import wallclock
from .bounded import Completed, run_bounded
from .degraded import DegradedStates
from .errors import FleetError
from .wakefile import one_line

TIMEOUT_SECONDS = 5
TITLE_CAP = 200
BODY_CAP = 400
COMPONENT = "notifier"
UNAVAILABLE = "unavailable"
OSRELEASE = Path("/proc/sys/kernel/osrelease")
APPLESCRIPT = ("on run argv", "display notification (item 2 of argv) with title (item 1 of argv)", "end run")
TOAST_SCRIPT = (
    "& {param($t, $b)\n"
    "$d = {param($x) [Text.Encoding]::UTF8.GetString([Convert]::FromBase64String($x))}\n"
    "[void][Windows.UI.Notifications.ToastNotificationManager, Windows.UI.Notifications,"
    " ContentType = WindowsRuntime]\n"
    "$m = [Windows.UI.Notifications.ToastNotificationManager]\n"
    "$x = $m::GetTemplateContent([Windows.UI.Notifications.ToastTemplateType]::ToastText02)\n"
    "$n = $x.GetElementsByTagName('text')\n"
    "[void]$n.Item(0).AppendChild($x.CreateTextNode((& $d $t)))\n"
    "[void]$n.Item(1).AppendChild($x.CreateTextNode((& $d $b)))\n"
    "$app = '{1AC14E77-02E7-4E5D-B744-2EB1AE5198B7}\\WindowsPowerShell\\v1.0\\powershell.exe'\n"
    "$m::CreateToastNotifier($app).Show([Windows.UI.Notifications.ToastNotification]::new($x))}")


@dataclass
class Host:
    """The platform edges the notifier reads and runs, injected so tests use fakes."""

    system: str
    env: Mapping[str, str]
    which: Callable[[str], str | None]
    exists: Callable[[str], bool]
    osrelease: str
    run: Callable[[list[str]], Completed]
    local_time: Callable[[float], time]


def _local_time(now: float) -> time:
    return datetime.fromtimestamp(now).time()


def _osrelease() -> str:
    try:
        return OSRELEASE.read_text(encoding="utf-8")
    except OSError:
        return ""


def real_host(env: Mapping[str, str]) -> Host:
    """Return the running machine as a Host."""
    return Host(system=platform.system(), env=env, which=shutil.which, exists=os.path.exists,
                osrelease=_osrelease(), run=lambda argv: run_bounded(argv, None, TIMEOUT_SECONDS),
                local_time=_local_time)


@dataclass
class Backend:
    """A resolved notifier command: its name and how it turns a title and body into argv."""

    name: str
    argv: Callable[[str, str], list[str]]


def session_bus(env: Mapping[str, str], exists: Callable[[str], bool]) -> bool:
    """Return whether the session bus socket named by DBUS_SESSION_BUS_ADDRESS (unix:path=...) exists."""
    address = env.get("DBUS_SESSION_BUS_ADDRESS", "")
    path = address.removeprefix("unix:path=").split(",", 1)[0]
    return address.startswith("unix:path=") and bool(path) and exists(path)


def is_wsl(host: Host) -> bool:
    """Return whether the host is Linux under WSL."""
    return bool(host.env.get("WSL_DISTRO_NAME")) or "microsoft" in host.osrelease.lower()


def notify_send_argv(urgency: str) -> Callable[[str, str], list[str]]:
    """Return the notify-send argv builder; &, <, and > are escaped, since desktops such as KDE Plasma render body
    markup (Desktop Notifications, Notifier Module)."""
    return lambda title, body: ["notify-send", *(["--urgency", urgency] if urgency else []), "--",
                                html.escape(title, quote=False), html.escape(body, quote=False)]


def osascript_argv(title: str, body: str) -> list[str]:
    """Return the osascript argv; title and body are run arguments, never script text."""
    script = [part for line in APPLESCRIPT for part in ("-e", line)]
    return ["osascript", *script, title, body]


def _b64(text: str) -> str:
    return base64.b64encode(text.encode("utf-8")).decode("ascii")


def toast_argv(title: str, body: str) -> list[str]:
    """Return the WSL PowerShell toast argv; title and body travel base64-encoded as arguments."""
    return ["powershell.exe", "-NoProfile", "-NonInteractive", "-Command", TOAST_SCRIPT, _b64(title), _b64(body)]


def resolve(host: Host, urgency: str = "") -> tuple[Backend | None, str]:
    """Return the platform's notifier, or None and why there is none."""
    if host.system == "Darwin":
        if host.which("osascript"):
            return Backend("osascript", osascript_argv), ""
        return None, "osascript not found"
    if host.system != "Linux":
        return None, f"no desktop notifier on {host.system or 'this platform'}"
    if host.which("notify-send") and session_bus(host.env, host.exists):
        return Backend("notify-send", notify_send_argv(urgency)), ""
    if is_wsl(host):
        if host.which("powershell.exe"):
            return Backend("powershell-toast", toast_argv), ""
        return None, "WSL interop disabled or powershell.exe not found"
    if not host.which("notify-send"):
        return None, "notify-send not found"
    return None, "no session bus reachable (DBUS_SESSION_BUS_ADDRESS socket missing)"


def settings(policy: dict) -> dict:
    """Return the policy's notify mapping with its defaults."""
    section = policy["notify"]
    return {"desktop": section["desktop"], "urgency": section.get("urgency", ""),
            "quiet_hours": section.get("quiet_hours")}


@dataclass(frozen=True)
class Notice:
    """What one notification says: a short summary of what happened, what is wrong, and what the operator can do."""

    summary: str
    detail: str
    action: str
    excerpt: str = ""


def message(fleet: str, notice: Notice, where: str, key: str) -> tuple[str, str]:
    """Return the capped one-line title and body: the title names the fleet and what happened, and the body says
    what is wrong, what the operator can do, and where the card is (Desktop Notifications, Notifications Carry
    Detail)."""
    title = f"{one_line(fleet)}: {one_line(notice.summary)}"
    suffix = f". {one_line(notice.action)}. Card {one_line(key)} in {one_line(where)}."
    detail = one_line(notice.detail)[:max(0, BODY_CAP - len(suffix))]
    shown = _pane_excerpt(one_line(notice.excerpt), BODY_CAP - len(detail) - len(suffix))
    return title[:TITLE_CAP], (detail + shown + suffix)[:BODY_CAP]


def _pane_excerpt(text: str, room: int) -> str:
    """Fit optional pane output after reserving the required notification text."""
    prefix = '; last output "'
    available = room - len(prefix) - 1
    if not text or available <= 0:
        return ""
    if len(text) > available:
        text = text[:available - 1] + "…"
    return prefix + text + '"'


class Notifier:
    """Sends one notification per card or alert and records the result as a NOTIFY event-log line."""

    def __init__(self, policy: dict, host: Host, event: Callable[[str], None], degraded: DegradedStates) -> None:
        self.settings = settings(policy)
        self.host = host
        self.event = event
        self.degraded = degraded

    def mode(self) -> dict:
        """Return the resolved mode for status: desktop, resolved, backend, and reason."""
        desktop = self.settings["desktop"]
        if desktop == "off":
            return {"desktop": "off", "resolved": "off", "backend": None, "reason": "notify.desktop is off"}
        backend, reason = resolve(self.host, self.settings["urgency"])
        if backend:
            return {"desktop": desktop, "resolved": "on", "backend": backend.name, "reason": ""}
        return {"desktop": desktop, "resolved": "off" if desktop == "auto" else "on", "backend": None,
                "reason": reason}

    def notify(self, key: str, title: str, body: str, now: float, urgent: bool = False, *, urgency: str = "",
               body_cap: int = BODY_CAP) -> str:
        """Send one notification; never raise. Return the outcome: sent, failed: ..., or skipped: ...

        urgency, when given, replaces notify.urgency for this call, and body_cap replaces the body cap, so an agent
        note is shown whole (Desktop Notifications, Note Content).
        """
        outcome = self._outcome(title, body[:body_cap], now, urgent, urgency or self.settings["urgency"])
        try:
            self.event(f"NOTIFY {one_line(key)} {outcome}")
        except FleetError:
            pass
        return outcome

    def quiet(self, now: float) -> bool:
        """Return whether now falls in the policy's notify.quiet_hours."""
        return wallclock.in_quiet_hours(self.settings["quiet_hours"], self.host.local_time(now))

    def _outcome(self, title: str, body: str, now: float, urgent: bool, urgency: str) -> str:
        """Send unless off, in quiet hours, or without a notifier; record degraded or recovered state."""
        desktop = self.settings["desktop"]
        if desktop == "off":
            return "skipped: off"
        if not urgent and self.quiet(now):
            return "skipped: quiet-hours"
        backend, reason = resolve(self.host, urgency)
        if backend is None:
            if desktop == "auto":
                return f"skipped: {reason}"
            self._degrade(UNAVAILABLE, reason)
            return f"failed: {reason}"
        detail = self._run(backend.argv(title[:TITLE_CAP], body))
        if detail:
            self._degrade(backend.name, detail)
            return f"failed: {detail}"
        self._recover(backend.name)
        return "sent"

    def _run(self, argv: list[str]) -> str:
        """Run the command and return '' on success, else a one-line failure detail."""
        try:
            code, _, err = self.host.run(argv)
        except subprocess.TimeoutExpired:
            return f"{argv[0]} timed out after {TIMEOUT_SECONDS}s"
        except OSError as error:
            return f"{argv[0]}: {error.strerror or error}"
        if code:
            return one_line(f"{argv[0]} exited {code}: {err.strip()}")[:BODY_CAP]
        return ""

    def _degrade(self, what: str, detail: str) -> None:
        """Enter a notifier degraded state; an unwritable event log never stops a notification."""
        try:
            self.degraded.enter(COMPONENT, what, detail)
        except FleetError:
            pass

    def _recover(self, what: str) -> None:
        """Leave the backend's and the unavailable degraded states; an unwritable event log is ignored."""
        try:
            for name in (what, UNAVAILABLE):
                self.degraded.leave(COMPONENT, name)
        except FleetError:
            pass


def active_degraded(log_path: Path) -> list[str]:
    """Return the notifier's active degraded states from the event log, for status."""
    prefix = f"{COMPONENT}: "
    return [key for key in degraded_mod.active_states(log_path) if key.startswith(prefix)]

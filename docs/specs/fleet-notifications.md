# Desktop Notifications

## Overview

This specification defines the desktop notifications the fleet daemon and the outside watchdog send, the notifier module, the notify policy, and how a failed notification is recorded.
It moved out of [Agent Fleet Coordination](agent-fleet.md#desktop-notifications) to keep that document within the line limit.
The requirements stay in [Agent Fleet Coordination Requirements](agent-fleet-requirements.md).

Traces To: R-FLEET-063

## Triggers

Changed: the daemon and the outside watchdog send one desktop notification whenever they raise any operator card or alert, once per episode and never per tick, so a new type of card or alert is covered by default.
The current types, as examples, are:

- the escalation ladder's operator rung for a lead;
- a hung or missing lead episode, including `ambiguous-lead`;
- a `stuck-input` card;
- the coordinator ladder's operator alert;
- the outside watchdog's stale-heartbeat, daemon-down, and herdr-unreachable alerts.

The end of a missing-lead episode and the end of a watchdog episode each send one `recovered` notification.
The card stays the record of truth, and a notification only points to it.

Changed: the notifier's result is recorded for each card or alert as an event-log line, where `<key>` is the key of the card or alert, `NOTIFY <key> sent`, `NOTIFY <key> failed: <detail>`, or `NOTIFY <key> skipped: <reason>`, because the decision log has no command to annotate an existing card.
A failed notification is never treated as delivered, and a skipped one is not either.
`notify.quiet_hours` (mapping, optional, with `start` and `end` as local `HH:MM` strings) suppresses notifications, recorded as `skipped: quiet-hours`, except those for the daemon-down and herdr-unreachable alerts.

## Notifier Module

One notifier module in the agent-fleet library, used by the daemon and the watchdog, builds and runs the platform command:

- Linux, on KDE Plasma, GNOME, or Omarchy's Hyprland with mako, which all implement the freedesktop notification specification over the session D-Bus: `notify-send`, with `--urgency` from `notify.urgency` when set.
- macOS: `osascript` with a fixed script read by `on run argv`, and the title and body passed as separate arguments and never interpolated into the script.
- Windows under WSL, detected by `WSL_DISTRO_NAME` or `microsoft` in `/proc/sys/kernel/osrelease`, when no freedesktop server is reachable: a toast through WSL interop, `powershell.exe -NoProfile -NonInteractive -Command <fixed script>`, where the fixed script uses the built-in `Windows.UI.Notifications` toast API and decodes the title and body from UTF-8 base64 arguments, so untrusted text is never interpolated into PowerShell.
- Native Windows without WSL is out of scope, and so is a desktop with no freedesktop notification server outside WSL: no desktop notification, and `auto` quietly resolves to off.
  Under WSL, disabled interop or a missing `powershell.exe` also resolves `auto` to off, with the reason in the status output.

Every platform command runs as an argv list without a shell and is killed after a short timeout of 5 seconds.
The title names the fleet, and the body names the lead and the card's one-line reason and says where the card is, for example the fleet's decision log and the card's key.
Every value passes through the same `one_line` sanitizer as the wake and is capped at 200 characters for the title and 400 for the body.

## Policy and Environment

The policy gains `notify`, an optional mapping, with these keys:

- `desktop`: string, one of `auto`, `on`, or `off`, default `auto`.
  `off` sends nothing.
  `on` sends and treats a missing or failing notifier as a degraded state.
  `auto` sends when a notifier command exists and the session is reachable from the service, and otherwise resolves to off, with the reason shown in `fleet-monitor status`.
- `urgency`: string, optional, one of `low`, `normal`, or `critical`, used only by `notify-send`; absent means the notifier's default.

A systemd user service has no session bus by default, so the unit templates for the daemon and the watchdog set `Environment=DBUS_SESSION_BUS_ADDRESS=unix:path=%t/bus`, which is where the user manager's bus socket lives, and the daemon treats the session as reachable only when that socket exists.
A macOS launchd agent runs in the user's GUI session, so it needs no bus setup.

## Failure

Notifications are best-effort.
A missing or failing notifier never blocks or delays the card, and the card is written first.
The first failure in an episode writes one `DEGRADED notifier: <what>; <detail>` line to the event log through the event log writer, and the episode's end or the next success writes `RECOVERED notifier: <what>`, with no line per attempt (R-FLEET-041).
`fleet-monitor status` shows the resolved mode, `auto` resolving to off with its reason, and any active notifier degraded state.

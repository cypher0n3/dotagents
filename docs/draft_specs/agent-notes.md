# Agent Notes to the Operator

## Overview

This draft lets a fleet lead or coordinator send the operator a desktop note through the fleet notifier, and makes every fleet notification carry real detail instead of only pointing to a card.
Nothing in it is implemented.
It extends [Desktop Notifications](../specs/fleet-notifications.md), which stays authoritative for the notifier module, platforms, quiet hours, and failure handling.

## Sending a Note

A new command, `fleet_notify.py note`, sends one note:

```text
fleet_notify.py note --fleet <fleet> --level urgent|fyi --title <text> --body <text> [--link <url-or-path>]
```

The note can also come from a file or from standard input:

```text
fleet_notify.py note --input note.yaml
fleet_notify.py note --input note.json
cat <<'EOF' | fleet_notify.py note
fleet: alpha
level: urgent
title: "alpha: push blocked by failing CI"
body: |
  CI fails on test_budget after the rebase. I need you to approve
  dropping the old clock-fix commit before I can push.
link: /home/me/.local/share/fleet/alpha/ci.log
EOF
```

The file or stream is one YAML mapping with the keys `fleet`, `level`, `title`, `body`, and `link`, the same names as the flags.
JSON is accepted as YAML, so a `.json` file needs no other option.
`--input` and piped input follow [Command Input From YAML](cli-input.md), the shared rule for every tool.
A flag given together with a file overrides that key, following the usual order of flag, then environment, then file.
An unknown key, a value that is not a string, a file that does not parse, or input that is not a mapping is refused with a usage error that names the problem, and nothing is written.
Multi-line bodies are allowed in the file, and the notifier shows them as they are, still within `body_max`.

The command writes the card first, then sends the notification, then reports the result.
The card goes to the fleet's decision log and holds the full title, body, link, level, sender, and the notification result.
The card is the record, and a failed or skipped notification never removes it.

## Who May Send

Only the fleet's lead and its coordinator may send a note.
A coder seat may send only while the daemon reports its lead missing or hung, and the note then names the lead's state.
Any other caller is refused with a usage error, and no card is written.
The sender is identified the same way as `herdr_send.py --from-role` and the agent tool's caller check.

## Levels

There are two levels:

- `urgent`: critical urgency, so the notification stays on screen until the operator dismisses it.
  By default it is sent during quiet hours.
  By default each sender may send at most one urgent note every 15 minutes.
- `fyi`: normal urgency, so the notification closes on its own after the desktop's usual time.
  By default it is held during quiet hours and sent when they end.
  By default the fleet may send at most one FYI note per hour, across all senders.

A note over its limit is still written as a card but is not shown.
The next note that is shown adds a line that says how many notes were held since the last one, for example `+3 more since 14:05; see the decision log`.
On macOS, an `urgent` note stays on screen only when the alert style for Script Editor is set to Alerts in System Settings.

## Note Content

A note carries real detail, so the operator can act on it without opening the card:

- `--title`: what happened, at most 60 characters by default, for example `alpha: push blocked by failing CI`.
- `--body`: what is wrong and what the sender needs from the operator, at most 300 characters by default.
- `--link`: optional.
  A local path is turned into an absolute `file://` URL, so the operator can click it.
  Anything else must be an `https://` URL.

An empty or over-long title or body, or a link that is neither an existing local path nor an `https://` URL, is refused with a usage error and the limit that was broken.
The tool never truncates a note.
The title and link pass through the notifier's existing `one_line` sanitizer, and the body keeps its line breaks but has every other control character removed.

## Configuration

Every limit and behavior above is set in the fleet policy, under `notify.notes`, and each key is optional with the default shown:

```yaml
notify:
  notes:
    title_max: 60            # characters
    body_max: 300            # characters
    urgent:
      per_sender_seconds: 900   # one urgent note per sender per interval; 0 turns the limit off
      quiet_hours: send         # send or hold
    fyi:
      per_fleet_seconds: 3600   # one FYI note per fleet per interval; 0 turns the limit off
      quiet_hours: hold         # hold, send, or drop
```

Intervals are in seconds, like the policy's other `_seconds` keys.
`fleet-monitor-policy set` validates these keys like any other policy key, and an unknown key or a value out of range is refused.
Who may send and the two level names are fixed, because they are rules, not tuning.

## Result for the Sender

The command prints a YAML result with the card key, the level, and the notification outcome, and it exits with:

- `0`: the note was shown.
- `4`: the card was written but the note was not shown, with the reason, for example `no session bus`, `notify-send not found`, `desktop off`, `quiet hours`, or `rate limit`.
- `1`: usage error; nothing was written.

The sender always learns whether the operator saw the note.
A note that was not shown is never reported as delivered, and the tool takes no other action; the sender, already a lead or coordinator, decides what to do next.

## Existing Notifications Carry Detail

The daemon and watchdog notifications move to the same title, body, and link format.
Each one states what is wrong and what the operator can do, not only where the card is.
For example, a hung lead becomes `alpha: lead not responding` with the body `alpha-lead has not responded for 20 min; last output "running tests". Check its pane, or run agent relaunch alpha-lead.` They keep their current triggers, episode handling, quiet-hours exceptions, and the policy's `notify.urgency`.

## Recording

Each note writes `NOTIFY <key> sent`, `NOTIFY <key> failed: <detail>`, or `NOTIFY <key> skipped: <reason>` to the event log, as card notifications already do.
`fleet-monitor status` counts the notes sent and held in the last 24 hours.

## Out of Scope

- Agents outside a fleet: they have no decision log, and a shared notifier for them, which the private-fork sync could also use, is a later proposal.
- Any channel other than the desktop, such as a phone push or email.

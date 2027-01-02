# Agent Note Requirements

## Overview

These requirements let a fleet captain, quartermaster, or admiral send the operator a desktop note through the fleet notifier, and make every fleet notification carry real detail instead of only pointing to a card.
The [Agent Notes](fleet-notifications.md#agent-notes) section of the Desktop Notifications specification describes how each requirement is met.

## Requirements

Each requirement below carries the next free `R-FLEET` number, continuing the [Configuration Folder Requirements](config-paths-requirements.md).

### R-FLEET-162: Note Command Writes the Card First

A command, `fleet_notify.py note`, SHALL send one note to the operator.
It SHALL write the note's card to the fleet's decision log first, then send the notification, then report the result.
The card SHALL hold the full title, body, link, level, and sender.
A failed or skipped notification SHALL NOT remove the card.
The notification result SHALL be recorded in the note's `NOTIFY` event-log line and not in the card, since the card is written before the notification is sent.

Rationale: The card is the record, so the operator can find every note even when the desktop never showed it.

### R-FLEET-163: Note Input

The command SHALL take the note from the switches `--fleet`, `--level`, `--title`, `--body`, and `--link`, or from one YAML or JSON mapping with the keys `fleet`, `level`, `title`, `body`, and `link`, given by `--input` or on standard input under the [Command Input Requirements](cli-input-requirements.md).
A flag given together with a document SHALL override that key, in the order of R-FLEET-152.
An unknown key, a document that does not parse, or input that is not a mapping SHALL be refused with a usage error that names the problem, and nothing SHALL be written.
A body given in a document MAY span several lines, within the body limit.
A value of another type SHALL be read as its text, and piped plain text SHALL be the body.

### R-FLEET-164: Who May Send a Note

Only the fleet's captain, quartermaster, and admiral SHALL send a note.
A coder seat SHALL send one only while the daemon reports its captain missing or hung, and the note SHALL then name the captain's state.
Any other caller SHALL be refused with a usage error, and no card SHALL be written.
The sender SHALL be the live herdr seat whose pane is the caller's `HERDR_PANE_ID`, and an open `captain-missing` or `no-idle` card for the coder's captain SHALL count as the daemon reporting that captain missing or hung.

Rationale: The operator's attention is scarce, so only the agents that answer for a fleet speak for it, and a coder speaks only when they cannot.

### R-FLEET-165: Note Levels

A note SHALL have one of two levels, `urgent` or `fyi`, and the level names SHALL be fixed.
An `urgent` note SHALL be sent with critical urgency, so it stays on screen until the operator dismisses it; by default it SHALL be sent during quiet hours, and each sender SHALL send at most one every 15 minutes.
An `fyi` note SHALL be sent with normal urgency, so it closes on its own; by default it SHALL be held during quiet hours and sent when they end, and the fleet SHALL send at most one per hour across all senders.
The daemon SHALL send the notes held for quiet hours at its first tick after they end, each still subject to its rate limit.
A rate limit SHALL be measured from when this host showed the earlier note, never from a time the sender wrote.

### R-FLEET-166: Held Notes Are Recorded and Counted

A note over its rate limit SHALL still be written as a card and SHALL NOT be shown.
The next note that is shown SHALL add a line that says how many notes were held since the last one shown.

### R-FLEET-167: Note Content

A note's title SHALL say what happened, at most 60 characters by default, and its body SHALL say what is wrong and what the sender needs from the operator, at most 300 characters by default.
An optional link of at most 1000 characters SHALL be an existing local path, turned into an absolute `file://` URL, or an `https://` URL, and SHALL be shown on the last line of the notification's body.
An empty or over-long title or body, or any other link, SHALL be refused with a usage error that names the limit that was broken; an `http://` link SHALL add that `https://` is accepted, and the scheme SHALL be read in any case.
The tool SHALL NOT truncate a note, and the notifier SHALL NOT cut the longest note the limits allow.
The title and link SHALL be sanitized to one line, and the body SHALL keep its line breaks and lose every other control character.

### R-FLEET-168: Note Configuration

Every note limit and behavior SHALL be set in the fleet policy under `notify.notes`, with each key optional and defaulting to the values of R-FLEET-165 and R-FLEET-167.
`fleet-monitor-policy set` SHALL refuse an unknown key or a value out of range.
Who may send, and the level names, SHALL NOT be configurable.

Rationale: Limits are tuning, but who may send is a rule.

### R-FLEET-169: The Sender Learns the Outcome

The command SHALL print a YAML result with the card key, the level, and the notification outcome.
It SHALL exit `0` when the note was shown, and `4` when the card was written but the note was not shown, with the reason.
It SHALL exit `1` when one of its own checks refuses the note, and `2` when the parser refuses the command line or a document has a problem.
A note that was not shown SHALL NOT be reported as delivered, and the tool SHALL take no other action.

### R-FLEET-170: Fleet Notifications Carry Detail

Every daemon and watchdog notification SHALL use the note's title, body, and link format, and SHALL state what is wrong and what the operator can do, not only where the card is.
Each SHALL keep its triggers, episode handling, quiet-hours exceptions, and the policy's `notify.urgency`.
A hung captain's notification SHALL carry the last lines of its pane's output when herdr returns them within about one second, and SHALL leave them out otherwise.
That excerpt SHALL be short enough to keep the action and the card's place in the notification, SHALL mask anything that looks like a secret, and SHALL be turned off by the policy's `notify.hung_excerpt`.
Text sent to a notifier that renders markup SHALL have its markup characters escaped.

Rationale: A notification that only points to a card makes the operator open the card before knowing whether it matters.

### R-FLEET-171: Note Recording

Each note SHALL write its `NOTIFY` event-log line as card notifications do, and `fleet-monitor status` SHALL count the notes sent and held in the last 24 hours.
A count or rate limit whose window reaches past the start of the current event log SHALL read the newest rotated backup too, and a damaged note card SHALL be skipped and SHALL NOT stop a send or a daemon tick.

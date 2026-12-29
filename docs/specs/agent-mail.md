# Agent Mail

## Overview

`skills/agent-fleet/scripts/agent_mail.py` sends, lists, reads, and deletes the message files in an agent's inbox, against the [Agent Mail Requirements](agent-mail-requirements.md).
Its library is `agent_fleet_lib/mail.py`, which holds the send path and the inbox files, and `agent_fleet_lib/mail_cli.py`, which holds the command line.
It builds on [Fleet Configuration and Agent File Layout](fleet-config.md) and the [Tolerant CLI](cli-tolerance.md).
[Agent Mail Usage](../../skills/agent-fleet/references/agent-mail-usage.md) shows agents how to use it.

## Inbox Layout

Traces To: R-MAIL-003, R-MAIL-004

The paths come from the shared fleet configuration reader, as [Resolving Paths](fleet-config.md#resolving-paths) says; the tool has no path code of its own.
With the default layout:

```text
agents/<name>/_inbox/
agents/+<lane>/<name>/_inbox/
```

Each inbox holds:

- message files and wake files, unread, at the top;
- `read/`, for files already read or deleted;
- `.gitignore`, holding the single line `*`, so mail is never committed.

The tool creates missing paths through the shared reader's [Missing Inboxes](fleet-config.md#missing-inboxes) rule, which resolves and checks every path first, refusing an escape from the agent root, including through a symlink.
It finds the agent's existing home by name and then creates, in this order, whatever is missing: `_inbox/`, `read/`, and `.gitignore`, and prints `Note: created <path>` for each; it never creates the agent's home, and refuses a known agent with no home or two, naming the candidates.
Existing files, including an existing `.gitignore`, are left unchanged; an existing inbox missing `read/` or `.gitignore` gets them added, with a Note each.
This applies to `send`, to `list`, and to `read` and `delete` for any agent in the map.

## Naming Agents

Traces To: R-MAIL-002, R-MAIL-004

- A given name is matched without regard to case to the `agents` map keys.
  Exactly one match is used, in the key's spelling, and a Note is printed when the given spelling differs, as [Case Folding](cli-tolerance.md#case-folding) does for other values.
  Two keys cannot match, because the configuration refuses keys that differ only in case.
- A name with no match is refused, and nothing is created.
  When it equals a lane name, case aside, the error says a lane is not an address and lists the lane's agents.
- A lane name and an agent name cannot be equal; the configuration check already refuses that.

## Sender Identity

Traces To: R-MAIL-002, R-MAIL-005

The sender is written `name@fleet`: the sender's `agents` map key, in its key spelling, and the fleet's name.
`send` takes the name, in order, from:

1. `--from NAME` or `--from NAME@FLEET`.
2. The agent folder the current directory is in, when it is one.
3. The herdr name of the caller's pane (`HERDR_PANE_ID`), matched to a map key without regard to case.

The fleet is the one `--from NAME@FLEET` gives, else the top-level `fleet` key of the fleet configuration, else `FLEET_MONITOR_FLEET`, else the label of the caller's herdr workspace, lowercased.
When none gives a fleet, the sender is written as the bare name, with a Note.
When none of the three gives a name, or the pane name matches no key, or herdr cannot name the pane, `send` is a usage error that asks for `--from`.
Each fallback used is reported with `note_default`.

`fleet-monitor` and every name starting with `operator` are reserved, compared without regard to case: no agent may send as either.
The one exception is the daemon, which passes `--from fleet-monitor` when it writes through this tool; the tool accepts `fleet-monitor` only from a caller outside a herdr pane, that is with neither `HERDR_PANE_ID` set nor `HERDR_ENV=1`, as `herdr_send.py` accepts it only with `--external-caller`.

## Message Files

Traces To: R-MAIL-005, R-MAIL-007

A message file is `<timestamp>-<sender>.md` in the recipient's inbox:

- `<timestamp>` is the send time in UTC as `YYYYMMDDTHHMMSSZ`.
- `<sender>` is the sender's name in its key spelling, without the fleet; a name that is not letters, digits, `.`, `_`, or `-` is refused.
- On a name clash, a numeric suffix (`-2`, `-3`, and so on) is added, so no file is overwritten.
- The file is written atomically: to a hidden temporary file in the inbox, synced, then given its name by a hard link, which fails rather than replace a file.
  A file is never changed after that.

The file starts with front matter, each value a quoted string, then the text:

```yaml
---
from: "FleetCaptain@myfleet"
to: "builder-1"
sent: "2026-12-18T09:30:00Z"
subject: "Review needed"
---
```

`subject` is left out when none is given.
The message id is the file name without `.md`, and it is what `read` and `delete` take.
An id is matched without regard to case, and a unique leading part of it is enough; an ambiguous part is an error that lists the matches.
An id equal to one item's id is used even when it also starts other ids, and an unread item wins over a read item with the same id.
A full file name given as the id, with `.md` or `-wake.md`, is read as the id, with a Note.

## Commands

Traces To: R-MAIL-001, R-MAIL-006, R-MAIL-008, R-MAIL-010, R-MAIL-011

- `send AGENT --text TEXT` or `send AGENT --file PATH` writes the message and prints its `id` and `path`.
  `--subject TEXT` is optional.
  It then sends the recipient a notice through the safe-send gate naming the sender, the subject, and the path, and prints `notified: true`, or `notified: false` with `notify_reason`; a notice that cannot be sent never fails or undoes the delivery, and a busy recipient's notice is kept for later delivery.
  `--no-notify` sends no notice; an envoy recipient gets none unless `--notify-envoy` is given, and the two switches together are a usage error; a dry run sends nothing.
  `--text` follows [Escaped Line Breaks](cli-tolerance.md#escaped-line-breaks); `--file` copies the file's text.
  Exactly one of the two is required, and empty text is refused.
- `list [AGENT]` prints the unread items of the inbox, oldest first.
  Without `AGENT` it uses the agent whose folder the current directory is in, reported with `note_default`.
  `--all`, or its synonym `--full`, adds the items in `read/` and lists every item with no cap, as [Agent-Friendly Output](cli-tolerance.md#agent-friendly-output) says.
- `read ID` prints the message, then moves it to `read/`.
  `--keep` prints it and leaves it unread.
- `drain [AGENT]` prints the unread items, oldest first as `list` orders them, each with its full content, and moves each to `read/` only after it has been printed and flushed, so a failure part way leaves the rest unread.
  It drains at most `--limit N` items, else the fleet configuration's `mail.drain_limit`, else 10; a limit below 1 is refused.
  When more unread items remain, it prints `Note: <count> more unread messages; run drain again` after the drained ones.
  Without `AGENT` it uses the agent whose folder the current directory is in, reported with `note_default`.
- `delete ID` moves the item to `read/`; an item already in `read/` is left there and reported `already read`.
  `--force` removes it instead, and the skill instructions require the user's explicit approval first.
- `--dry-run` on `send`, `read`, `delete`, `drain`, and on the creation of missing paths prints what would happen, with `Note: would create <path>` and no change.
  `list` never changes anything except by the creation of Inbox Layout, which `--dry-run` also only reports.

`read` and `delete` search the inbox named by `--agent AGENT`, else the current agent's, and `read/` as well, so a read item can be read again or removed with `--force`.
Anyone may read or delete another agent's mail, as anyone may list it; the files are plain files in a shared work tree.
Moves are renames within the inbox; a name already in `read/` gets the numeric suffix.
An id found nowhere is an error that exits `1`.

`read` prints a mapping of the item's `list` fields, with `state` and `path` as they are after the move, and `text`, the message without its front matter or the wake file whole.
`drain` prints a YAML list, one entry per item written as it is drained, each holding the `read` mapping; an inbox with nothing unread prints `[]`, and a dry run prints the items unmoved.
`delete` prints `id`, `path`, and `result`: `moved`, `removed`, `already read`, or on a dry run `would move` or `would remove`.

## Listing Format

Traces To: R-MAIL-008, R-MAIL-009

`list` prints a YAML mapping whose `items` key holds a list, one mapping per item, then its summary line, which parses as one more key, `Summary`.
Each item has `id`, `kind`, `from`, `sent`, `subject` (when present), `state` (`unread` or `read`), and `path`.
`kind` is `message` for a message file and `wake` for a daemon wake file.
Hidden files, `.gitignore` among them, and folders are not items.

- Wake files are the `<wake id>-wake.md` files that the daemon writes, as [Safe-Send Integration](agent-fleet.md#safe-send-integration) says, kept as they are, with their own name and body.
- A wake file has no front matter, so the tool lists it with `from: fleet-monitor`, `sent` from the file's modification time, and the wake id as `id`.
  A file ending `-wake.md` that has front matter is a message.
- `read` and `delete` treat a wake file like a message: print and move to `read/`, or move, or remove with `--force`.
- The daemon's own tidy of expired wake files keeps working as it does now.
  The tool never renames or rewrites a wake file, except by the moves of `read` and `delete`.

## Long Messages From `herdr_send.py`

Traces To: R-MAIL-007

When `herdr_send.py prompt` has content over the 2000-character limit of [Safe-Send Integration](agent-fleet.md#safe-send-integration), measured on its delivery path after line breaks are folded where that path folds them, it no longer leaves the file to the sender.
It runs the tool's send path in-process, through `herdr_lib/long_message.py`, which imports `agent_fleet_lib.mail` from the agent-fleet skill beside the herdr skill.
The recipient retains the target's resolved `<name>@<fleet>` identity and inbox configuration through placement; an unresolved recipient fleet is refused before writing a message or reusing a local namesake's pointer.
When the recipient's seat is verified in its home in the loaded configuration, that fleet is used whatever workspace the sender's pane is in, so a sender outside the fleet's workspace, such as an envoy, reaches the inbox; otherwise the sender's workspace decides.
The sender is the full `<name>@<fleet>` identity resolved from `--from` or its pane-derived default under [Sender Names](fleet-roles.md#sender-names), and the text keeps its line breaks, a carriage return read as a line feed.
It then sends `REPORT: <path>` with the path the send path returned, in place of the content.
The old `<date>-<sender>-<topic>.md` name carried a topic, which would become the subject; `herdr_send.py` has no topic, so these messages have no subject.
The pointer's header is checked before the file is written, so a send the header rules refuse, such as `--no-header`, leaves no file.
A prompt repeated within the [Retried Commands](cli-tolerance.md#retried-commands) window, with the same content, resolved sender identity, and resolved recipient identity, and without `--again`, reuses the earlier file and its saved message instead of writing and delivering again; the saved message keeps a digest of the content and its pointer for this check.
A long message is refused, with nothing sent or written, when its sender identity cannot be resolved from `--from` or the pane-derived default, when the target's fleet inbox cannot be resolved, when the agent-fleet skill is missing, or when the send path refuses the names.
A dry run reports the would-be path and creates nothing, and no dry run of `herdr_send.py` creates the recipient's inbox.
The daemon's wake files keep their own writer and kind.
Files already in inboxes under the old name are listed as `kind: message`, with `from`, `sent`, and the topic as `subject` read from the name when there is no front matter; the longest map key the name's sender part starts with is the sender, and a date alone is read as midnight UTC.

## Input and Output

Traces To: R-MAIL-009

- The tool is a [Tolerant CLI](cli-tolerance.md) tool, with its section at [`agent_mail.py`](cli-tolerance.md#agent_mailpy).
- `--input FILE` or piped YAML or JSON is a [Command Input](cli-tolerance.md#command-input) document, so one call can send several messages, one `send:` item per message, and the batch is validated first.
- Output is YAML on standard output and notes on standard error.
- The `--help` text carries examples only, as block YAML with quoted strings, and they are the only place examples live.
- Exit `0` on success, `1` on a refused name, a missing id, or a file the tool cannot read or write, and `2` on a usage error.

## Decisions

The owner settled these questions before the tool was built.

- Missing agent folders: no tool creates an agent's home except the commands that create or move an agent and setup's repair; the shared reader finds the home by name and refuses a missing one.
  This reversed the rule that the shared reader creates a missing folder for any tool, after a send created a stray folder for an agent whose real home was in a lane folder; agents name only the agent and the tools route.
- Reading another agent's mail: anyone may, as anyone may list it, rather than only the owner unless `--agent` is given.
- `.gitignore` in an existing inbox: added with a Note, so no inbox is ever committed by accident, rather than only in inboxes the tool creates.
- Old `<date>-<sender>-<topic>.md` files: listed as messages, rather than left out, since nothing is lost.
- The daemon sends as `fleet-monitor`, the one exception to that reserved name.

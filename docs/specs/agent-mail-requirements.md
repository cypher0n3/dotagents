# Agent Mail Requirements

## Overview

These requirements cover `agent_mail.py`, one tool to send, list, read, and delete the message files in an agent's inbox.
[Agent Mail](agent-mail.md) describes how each requirement is met.

## Requirements

These requirements say what agent mail must do.

### R-MAIL-001: One Tool for Inbox Messages

An agent SHALL be able to send a message to another agent's inbox, list an inbox, read a message, and delete a message with one tool, without editing inbox files by hand.

### R-MAIL-002: Agent Names Ignore Case

Every agent name given to the tool, as recipient, sender, or inbox owner, SHALL match an `agents` map key without regard to case.

### R-MAIL-003: Missing Paths Are Created

The tool SHALL create any missing agent folder, inbox, `read/` folder, and `.gitignore` for an agent in the `agents` map, and SHALL print a Note for each created path.

### R-MAIL-004: Only Agents Have Inboxes

The tool SHALL refuse a name that is not an `agents` map key, and SHALL refuse a lane name with a message that lists the lane's peers, creating nothing.

### R-MAIL-005: Messages Say Who and When

Each message SHALL record its sender, its recipient, and the time it was sent, and MAY record a subject.

### R-MAIL-006: Reading Does Not Destroy

Reading or deleting a message SHALL move it to `read/`, and SHALL remove it only when `--force` is given.
The skill instructions SHALL require the user's explicit approval before any `--force` delete.

### R-MAIL-007: One Sending Path

Every tool that leaves a message file in an inbox, long `herdr_send.py` messages included, SHALL write it through the tool's send path.

### R-MAIL-008: Daemon Wake Files Are Visible

The inbox listing SHALL show daemon wake files, marked as such, so a captain sees everything waiting in its inbox.

### R-MAIL-009: Tolerant Input and Readable Output

The tool SHALL take its input as the other fleet tools do, including batches from a YAML or JSON document, and SHALL print YAML that parses as one document.
Its inbox listing SHALL follow the [Agent-Friendly Output Requirements](cli-output-requirements.md).

### R-MAIL-010: Draining an Inbox

The tool SHALL print an inbox's unread items oldest first, each with its full content, up to a limit, and SHALL move each one to `read/` only after it has been printed.
When more unread items remain, it SHALL say how many.
The limit SHALL default to 10 and SHALL be configurable, with a per-call override.

Rationale: an agent reads every waiting message in one call without piping the output through `head` or `tail`, and a failure part way leaves the rest unread.

### R-MAIL-011: Inbox Notice

After writing a message, `send` SHALL tell the recipient through the safe-send gate that it has a new inbox item, unless `--no-notify` is given or the recipient is an envoy and `--notify-envoy` is not given.
A notice that cannot be sent SHALL NOT fail or undo the delivery, and the output SHALL say whether the notice was sent and, when not, why.

Rationale: a message nobody is told about waits until the recipient next drains; an envoy works with the owner and is messaged only to answer its own requests, so it is not prompted by default.

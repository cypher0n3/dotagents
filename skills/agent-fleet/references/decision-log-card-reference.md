# Decision Log Card Reference

## Overview

The operator decision queue is the standalone `decision-log` skill: a CLI over YAML storage, in the same pattern as task-management, with one file holding open and answered sections.
Any project or agent can use it, not only fleets.

The `decision-log` skill and `decision_log.py --help` are the authority for the card schema, status values, and command options.
This document is fleet usage guidance only: it shows the card fields the fleet relies on and how the captain uses them.

A fleet keeps its decision log at `{root}/_data/decisions.yaml`, which is `agents/_data/decisions.yaml` unless `fleet-config.yaml` sets another `root`.
The CLI finds that file on its own from anywhere under the work root, or from `AGENT_WORK_ROOT`; a caller outside the work root sets `AGENT_WORK_ROOT`, passes `--file`, or sets `DECISION_LOG_FILE`.
The fleet-monitor daemon opens its keyed cards, such as `decision_log.py add --fleet ... --key fleet-monitor:<fleet>:<captain>:stuck-input:<hash>`, and closes them with `close --fleet --key <key>`, with `AGENT_WORK_ROOT` set to the captain's work area, so it never falls back to the per-user log.
Fleet agents and the fleet-monitor daemon run in strict mode (`--fleet` or `DECISION_LOG_FLEET=1`), so a missing work root is an error rather than a write to a per-user log.
The fleet log's identifier defaults to the fleet name, and the captain cites a card as `<log-id>:<letter>` and a ruling as `<log-id>:<number>`.

## Commands

The `decision-log` skill documents every command; the fleet relies on these:

- `add`, `list` (`--overdue` lists open cards whose silent default now applies), `show`, `answer`, `archive`, and `close`, where `close --key` lets the fleet-monitor daemon close its own keyed cards.
- `check --fleet <letter>`: exit 0 when the card exists and is open, 3 when it is resolved, and 4 when it does not exist, which is how the captain's blocker ledger confirms a named blocker; only 3 and 4 mark a blocker stale, and exit 1 is an error to report, never "no blocker".

## Card Fields

Each card holds:

- Letter: the short identifier the operator answers by, and the name a blocker cites; letters are never reused.
- Question: what requires a decision, with enough context to answer without reading anything else.
- Options: at least two, each with a letter ID and a brief description.
- Recommendation: the option the captain recommends, with one sentence of reasoning.
- Silent default: what happens if no answer arrives, with an optional deadline after which it applies, stating whether work continues, pauses, or redirects with a stated assumption.
- Status: open, answered, withdrawn, or superseded.
- Requester and blocks: who opened the card, and the board task IDs it blocks.
- Key: set by an automated requester, such as the daemon's stuck-input card, so the card opens once and closes itself.
- Answer: the recorded answer, once resolved, with its ruling number, the operator's words quoted verbatim with where and when they were given, who recorded it, its time, and an optional external record reference.

## Example Cards

These cards are shown as the CLI writes them.

```yaml
- letter: A
  question: 'The external API allows 100 requests per minute, and batch operations peak at 120. How should batch operations stay under the limit?'
  options:
    - id: A
      text: Add request queuing with backoff when the rate limit is hit.
    - id: B
      text: Reduce batch size to stay under the limit.
    - id: C
      text: Request a rate limit increase from the API provider.
  recommendation:
    option: A
    reason: Queuing adapts automatically and handles temporary spikes.
  silent_default:
    text: Work continues with request queuing implemented.
    deadline: '2026-12-12T10:00:00Z'
  status: open
  requester: captain
  blocks:
    - batch-sync
  created: '2026-12-11T10:00:00Z'
- letter: B
  key: fleet-monitor:alpha:captain:stuck-input:3f2a9c
  question: The captain input box has held the same unsubmitted draft for several ticks. Clear or submit it?
  options:
    - id: A
      text: Clear the draft
    - id: B
      text: Submit the draft
  recommendation:
    option: A
    reason: A stale draft blocks every send to the captain, wakes included.
  silent_default:
    text: fleet-monitor keeps re-checking each tick and closes this card once the box is empty.
  status: open
  requester: fleet-monitor
  created: '2026-12-11T11:00:00Z'
```

An answered card, as it appears after `answer` and before or after `archive`:

```yaml
- letter: C
  question: Example of a resolved decision.
  options:
    - id: A
      text: First option.
    - id: B
      text: Second option.
  recommendation:
    option: A
    reason: Example reason.
  silent_default:
    text: Example default.
  status: answered
  created: '2026-11-19T09:00:00Z'
  answer:
    option: A
    note: Implementation completed in commit abc123.
    by: operator
    ruling: 1
    evidence:
      quote: Go with option A, the queue.
      where: captain session
      when: '2026-11-20T14:58:00Z'
    recorded_by:
      pane: p_4
      agent: captain
    at: '2026-11-20T15:00:00Z'
```

## Review Checklist

Before publishing a cut of the open cards:

- [ ] Every card has a unique letter.
- [ ] Every card has a clear question with enough context.
- [ ] Every card lists at least two options.
- [ ] Every card has a recommendation with a reason.
- [ ] Every card has a silent default that does not strand work.
- [ ] Every card marked answered has been verified against the owning unit's RESOLVED sections.
- [ ] No phantom decisions (copies without corresponding open questions in owning units).
- [ ] All resolved cards are archived with dates and answers.

## Staleness Scan Triggers

A landed operator answer triggers a staleness scan:

1. Find all cards blocked on that answer.
2. Record the answer with `answer`, so the card's status becomes answered.
3. Find all todo board items blocked on those decisions, starting from each card's `blocks` list.
4. Re-evaluate their blockers and dispatch if no other blocker remains.
5. Archive the resolved cards.

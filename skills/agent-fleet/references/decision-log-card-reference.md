# Decision Log Card Reference

## Overview

This reference replaces the earlier decision queue template, which described a hand-edited `lead/decision-queue.md` file.
The operator decision queue is now the standalone `decision-log` skill (Q5): a CLI over YAML storage, in the same pattern as task-management, with one file holding open and answered sections.
Any project or agent can use it, not only fleets.

The [Decision Log](../../../docs/specs/decision-log.md) specification is the authority for the card schema, status values, and command options.
This document is fleet usage guidance only: it shows the card fields the fleet relies on and how the lead uses them.

A fleet keeps its decision log at `{root}/lead/decisions.yaml`, which is `agent_files/lead/decisions.yaml` unless `fleet-config.yaml` sets another `root`.
The CLI finds that file on its own from anywhere under the work root, or from `AGENT_WORK_ROOT`; a caller outside the work root sets `AGENT_WORK_ROOT`, passes `--file`, or sets `DECISION_LOG_FILE`.
The leader-wake daemon calls `decision_log.py add --fleet <fleet> --key leader-wake:<fleet>:<lead>:stuck-input:<hash>` and `close --fleet <fleet> --key ...` with `AGENT_WORK_ROOT` set to the lead's work area, so it never falls back to the per-user log.
Fleet agents and the leader-wake daemon run in strict mode (`--fleet` or `DECISION_LOG_FLEET=1`), so a missing work root is an error rather than a write to a per-user log.
The fleet log's identifier defaults to the fleet name, and the lead cites a card as `<log-id>:<letter>` and a ruling as `<log-id>:<number>`.

## Commands

The decision-log CLI commands the fleet uses are:

- `add`: open a new card; the tool assigns its letter.
- `list`: list cards, open by default; `--overdue` lists open cards whose silent default now applies.
- `show`: show one card.
- `answer`: record the operator's answer on a card.
- `close`: withdraw a card, or mark it superseded by another; `close --key` lets the leader-wake daemon close its own `stuck-input` card.
- `archive`: move answered and closed cards out of the open section.
- `check --fleet <letter>`: exit 0 when the card exists and is open, 3 when it is resolved, and 4 when it does not exist, which is how the lead's blocker ledger confirms a named blocker; only 3 and 4 mark a blocker stale, and exit 1 is an error to report, never "no blocker".

## Card Fields

Each card holds:

- Letter: the short identifier the operator answers by, and the name a blocker cites; letters are never reused.
- Question: what requires a decision, with enough context to answer without reading anything else.
- Options: at least two, each with a letter ID and a brief description.
- Recommendation: the option the lead recommends, with one sentence of reasoning.
- Silent default: what happens if no answer arrives, with an optional deadline after which it applies, stating whether work continues, pauses, or redirects with a stated assumption.
- Status: open, answered, withdrawn, or superseded.
- Requester and blocks: who opened the card, and the board task IDs it blocks.
- Key: set by an automated requester, such as the daemon's `stuck-input` card, so the card opens once and closes itself.
- Answer: the recorded answer, once resolved, with its ruling number, the operator's words quoted verbatim with where and when they were given, who recorded it, its time, and an optional external record reference.

## Example Cards

These examples show cards as the CLI writes them.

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
  requester: lead
  blocks:
    - batch-sync
  created: '2026-12-11T10:00:00Z'
- letter: B
  key: stuck-input:alpha:3f2a9c
  question: "The lead's input box has held the same unsubmitted draft for 3 ticks. Clear it or submit it?"
  options:
    - id: A
      text: Clear the draft.
    - id: B
      text: Submit the draft.
  recommendation:
    option: A
    reason: A stale draft blocks every wake delivery.
  silent_default:
    text: The daemon keeps re-checking each tick and closes this card once the input box is empty.
  status: open
  requester: leader-wake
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
      where: lead session
      when: '2026-11-20T14:58:00Z'
    recorded_by:
      pane: p_4
      agent: lead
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

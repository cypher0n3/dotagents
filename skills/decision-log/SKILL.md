---
name: decision-log
description: Keep a YAML log of lettered decisions an operator owes, open questions, and unfixed review findings, with recommendations, silent defaults, numbered rulings, and answer history. Use this skill when work needs an operator decision, an open question, or an unfixed review finding recorded, checked, or answered.
---

# Decision Log

Use this skill to ask an operator for a decision as a lettered card, to record open questions (in grill-me sessions or otherwise) and unfixed review findings, and to record, check, and archive the answers.
Do not use it for work items; use `task-management` for those.

Point the CLI at the file with `--file PATH` or `$DECISION_LOG_FILE`.
Without either, it uses the fleet log `{root}/lead/decisions.yaml` (by default `agent_files/lead/decisions.yaml`) under the work root, and otherwise `$XDG_DATA_HOME/decision-log/decisions.yaml` (default `~/.local/share`).
The work root is `$AGENT_WORK_ROOT`, or the first directory above the working directory holding `fleet-config.yaml` or `agent_files/fleet-config.yaml`, or with none the nearest holding the root directory.
`root` comes from `fleet-config.yaml`: `--config`, then `$AGENT_FLEET_CONFIG`, then the project file, then `${XDG_CONFIG_HOME:-~/.config}/agent-fleet/fleet-config.yaml`, then the default `agent_files`.
In a fleet, always pass `--fleet` or set `DECISION_LOG_FLEET=1`, so a missing work root fails instead of writing to the per-user log.
Every command prints the resolved `file` and the `log` id; cite cards as `<log-id>:<letter>` and rulings as `<log-id>:<number>`.
Change the log only through the CLI; never edit the YAML file directly.
The CLI needs only Python 3 and the shared `skills/_lib` folder beside this skill in the repository.

## When to Record

Record every open question you put to the operator or to another agent, and every review finding not fixed in the same change, in the decision log before you send or report it.
Record each as a question card (`--type question`) with `--context` and with `--owner` set to whoever must answer or act on it.
Promote either one to a decision card when it becomes a decision the operator owes.
Close the card, or answer it with evidence, when it is resolved.

## Opening a Card

Run `python3 scripts/decision_log.py add "QUESTION" --option TEXT --option TEXT --recommend A --reason TEXT --default TEXT`.

- Give the question enough context to answer without reading anything else.
- Give at least two options; they get IDs `A`, `B`, and so on in order.
- State a silent default that never strands work, and add `--deadline 24h` or a timestamp when it applies after a set time.
- Add `--blocks TASK_ID ...` for the work the card blocks and `--requester NAME` for who asks.
- An automated requester passes `--key KEY` so a repeated `add` reports the open card instead of opening another, and later runs `close --key KEY --reason TEXT`.

The tool assigns the card's letter; letters are never reused.

## Questions and Sessions

- Record a session question with `add "QUESTION" --type question --owner operator|AGENT|research --context TEXT --session NAME`, plus `--option`, `--recommend`, and `--reason` when you offer choices; it gets the next ask label, such as `Q3`.
- Add `--parent LETTER` for a sub-question (`Q3a`, shown nested under its parent) and `--follows LETTER` for a follow-up.
- A question has no silent default; run `promote LETTER --default TEXT` (with options and a recommendation if it lacks them) when it becomes a decision the operator owes.
- Run `list --session NAME` for the session in ask order and `list --type question|decision` to filter by type.
- Run `export --session NAME` to print the session as a Markdown "Resolved Questions" section for the docs.

## Checking and Answering

- Before asking again, run `list --status answered --search TEXT` to find a recorded ruling.
- Run `check LETTER` to confirm a cited blocker: exit 0 means open, 3 means resolved (the blocker is stale), and 4 means no such card.
  Exit 1 is an error to report; never read it as "no blocker".
- Run `list` for open cards and `list --overdue` for cards whose silent default now applies.
- Record an answer with `answer LETTER --evidence QUOTE` and `--option ID` and/or `--note TEXT`, plus `--by NAME` and `--record REF` for an external record; the output gives the ruling number.
- `--evidence-where WHERE` and `--evidence-when TIMESTAMP` default to the current herdr pane and the current UTC time; pass them when the operator spoke elsewhere or earlier, with a timestamp such as `2026-12-11T10:00:00Z`.
- Quote the operator's words exactly in `--evidence`, with where and when they were given; you are responsible for the quote, and a ruling without a verbatim quote is not an operator ruling.
- A decision's answer always takes a ruling number; a question's answer takes one only with `--operator`, which states that the evidence quotes the operator.
- To change a recorded answer, run `answer LETTER --revise ...`; the old answer and its evidence stay in the card's `revisions`, which `show` prints.
- Withdraw a card with `close LETTER --reason TEXT`, or replace it with `--superseded-by LETTER`.
- After an answer lands, re-check everything the card blocks, then run `archive` to move resolved cards to the answered section.
- Run `show LETTER`, `show <log-id>:<number>`, or `show --ruling N` for a whole card, and `COMMAND --help` for every option.
- Switches work before or after the command name, a few synonyms such as `--choice` for `--option` and `--why` for `--reason` are accepted, and letters are case-insensitive; a usage error prints a corrected example.

See `assets/decision-log-schema.json` for the file's JSON Schema.

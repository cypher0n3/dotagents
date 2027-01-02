---
name: decision-log
description: Keep a YAML log of lettered decisions an operator owes, open questions, and unfixed review findings, with recommendations, silent defaults, numbered rulings, standing and interim rulings, and answer history. Use this skill when work needs an operator decision, an open question, or an unfixed review finding recorded, checked, or answered.
---

# Decision Log

Use this skill to ask an operator for a decision as a lettered card, to record open questions, grill-me questions included, and unfixed review findings, and to record, check, and archive the answers.
Work items belong in `task-management`.

Point the CLI at the file with `--file PATH` or `$DECISION_LOG_FILE`.
Without either, it uses the fleet log `{root}/_data/decisions.yaml` (by default `agents/_data/decisions.yaml`) under the work root, else `$XDG_DATA_HOME/decision-log/decisions.yaml` (default `~/.local/share`).
Use `$AGENT_WORK_ROOT` as the work root, else the first directory upward holding `agents/`; select configuration from `--config`, `$AGENT_FLEET_CONFIG`, the user-wide file, the tracked `agents/` file, then defaults, with the selected file winning whole.
Use the selected `root`, defaulting to `agents`.
In a fleet, always pass `--fleet` or set `DECISION_LOG_FLEET=1`, so a missing work root fails instead of writing to the per-user log.
Every command prints the resolved `file` and the `log` id; cite cards as `<log-id>:<letter>` and rulings as `<log-id>:<number>`.
Change the log only with `decision_log.py`; never edit its YAML file directly or with any other tool, such as an editor, `sed`, `yq`, or an ad-hoc script.
A literal `\n` in free text such as `--evidence` or `--note` is read as a line break.
The CLI needs only Python 3 and the shared `skills/_lib` folder beside this skill.

## When to Record

Before you send or report it, record every open question you put to the operator or another agent, and every review finding not fixed in the same change.
Use a question card (`--type question`) with `--context` and `--owner` set to whoever must answer or act.
Promote it to a decision card when it becomes a decision the operator owes, and close it, or answer it with evidence, when resolved.

## Opening a Card

Run `python3 scripts/decision_log.py add "QUESTION" --option TEXT --option TEXT --recommend A --reason TEXT --default TEXT`.

- Give the question enough context to answer without reading anything else.
- Give at least two options; they get IDs `A`, `B`, and so on.
- State a silent default that never strands work, and add `--deadline 24h` or a timestamp when it applies after a set time.
- Add `--blocks TASK_ID ...` for the work the card blocks and `--requester NAME` for who asks.
- An automated requester passes `--key KEY` so a repeated `add` reports the open card instead of opening another, and later runs `close --key KEY --reason TEXT`.
  Without a key, an `add` that repeats an open card's type, question, and options returns that card with `created: false`.
- Backdate a card with `--at` only to move an older decision into the log.

The tool assigns the card's letter, and letters are never reused.

## Questions and Sessions

- Record a session question with `add "QUESTION" --type question --owner operator|AGENT|research --context TEXT --session NAME`, plus `--option`, `--recommend`, and `--reason` when you offer choices; it gets the next ask label, such as `Q3`.
- Add `--parent LETTER` for a sub-question (`Q3a`, shown nested under its parent) and `--follows LETTER` for a follow-up.
- A question has no silent default; run `promote LETTER --default TEXT` (with options and a recommendation if it lacks them) when it becomes a decision the operator owes.
- Run `list --session NAME` for the session in ask order and `list --type question|decision` to filter by type.
- Run `export --session NAME` to print the session as a Markdown "Resolved Questions" section for the docs.

## Checking and Answering

- Before asking again, run `list --status answered --search TEXT` for a recorded ruling; ruling cards appear there too.
- Run `check LETTER` to confirm a cited blocker: exit 0 means open, 3 means resolved (the blocker is stale), and 4 means no such card.
  Exit 1 is an error to report; never read it as "no blocker".
- Run `list --status answered --since WHEN` for recent answers, archived cards included; `--since` and `--until` take a timestamp, a UTC date, or a duration ago such as `24h`, combine with other filters, and match each card's `changed_at`.
- Run `list` for open cards and `list --overdue` for cards whose silent default now applies.
- Record an answer with `answer LETTER --evidence QUOTE` and `--option OPTION` and/or `--note TEXT`, plus `--by NAME` and `--record REF` for an external record; the output gives the ruling number.
- `--option` takes a letter or the option text.
- `--evidence-where WHERE` and `--evidence-when TIMESTAMP` default to the current herdr pane and the current UTC time; pass them when the operator spoke elsewhere or earlier, with a timestamp such as `2026-12-11T10:00:00Z`.
- Quote the operator's words exactly in `--evidence`, with where and when they were given; you answer for the quote, and a ruling without a verbatim quote is not an operator ruling.
- A decision's answer always takes a ruling number; a question's answer takes one only with `--operator`, which states that the evidence quotes the operator.
- To change a recorded answer, run `answer LETTER --revise ...`; the old answer and its evidence stay in the card's `revisions`, which `show` prints.
- When the operator adds context to a recorded answer or ruling in a later message, run `answer ID --append TEXT` with the message verbatim; it adds the text and a new evidence entry and keeps the ruling id.
- Withdraw a card with `close LETTER --reason TEXT`, or replace it with `--superseded-by LETTER`.
- After an answer lands, re-check everything the card blocks, then run `archive` to move resolved cards to the answered section.
- Run `show LETTER`, `show <log-id>:<number>`, or `show --ruling N` for a whole card, and `COMMAND --help` for every option.

## Standing and Interim Rulings

- Record a standing operator ruling given outside any card with `add "STATEMENT" --type ruling --evidence QUOTE`, plus `--evidence-where`, `--evidence-when`, `--scope TEXT`, and `--tag TAG` as they apply; it takes the next ruling number and is cited `<log-id>:<number>`.
  Quote the operator exactly; a ruling card without a verbatim quote is refused.
- Replace a ruling or an answered card with `add ... --supersedes LETTER`; the old card moves to `superseded` and keeps its number.
- When you must act before the owner answers, record your own ruling with `interim LETTER --option OPTION --reason TEXT`; the card stays open and still blocks, and the owner's later answer marks it `confirmed` or `overturned`.
- Run `export --rulings` for every ruling in number order as Markdown.

See `assets/decision-log-schema.json` for the file's JSON Schema.

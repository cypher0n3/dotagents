# Fleet Search

## Overview

`fleet_search.py` searches the decision logs, work logs, task boards, and inboxes of a fleet together, and the shared matcher behind it also serves `list --search` of `decision_log.py`, `work_log.py`, and `todos.py`.
It reads the files of the other fleet tools and writes none.
[Fleet Search Usage](../../skills/agent-fleet/references/fleet-search-usage.md) shows agents its use.

Traces To: R-FLEET-244 through R-FLEET-249 in [Fleet Search Requirements](fleet-search-requirements.md)

## The Matcher

Traces To: R-FLEET-244

The package `skills/_lib/text_search` holds the matcher.
`fleet_search.py` and the `list` commands of `decision_log.py`, `work_log.py` (also `export`), and `todos.py` build one from the same switches and call it on the same texts.

- Patterns come from `-e PATTERN` or `--regexp`, repeated, and from the positional pattern of `fleet_search.py`; `list` also takes `--search`, and `--query` where it was a synonym, as an `-e`.
  The matcher joins its patterns into one alternation, so a text matches when any pattern does.
- A pattern is a Python `re` expression, or plain text with `-F`.
  Each pattern is compiled alone first, so an invalid one is named in the error; `list` reports it as an argument error and `fleet_search.py` as a usage error.
- `-i`, `-s`, and `-S` set the case mode; the last one given wins, and `-S`, smart case, is the default.
  Smart case ignores case when no pattern holds a capital letter; an escape such as `\W` or `\B` holds none.
- `-w` requires a non-word character or the text edge on each side of a match, and `-x` requires a match to cover a whole line.
- Without `-U`, each line of a text is searched alone, so a match never spans a line.
  With `-U`, the whole text is searched, `^` and `$` still anchor at each line, and a match covers every line it touches.
- `-v` chooses a text with no match.
  It chooses an item only when none of the item's texts matches, and a chosen item has no matched lines.
- With no pattern, `list` applies no search filter and `fleet_search.py` is a usage error.

## Where a Search Looks

Traces To: R-FLEET-245, R-FLEET-246

The reader takes the places to search from the fleet configuration, as [Fleet Configuration](fleet-config.md) loads it, and never creates a folder or file.

- The current fleet is the one the fleet configuration finds, by `--config`, `$AGENT_FLEET_CONFIG`, `$AGENT_WORK_ROOT`, or the working directory.
  Its decision log is `{root}/_data/decisions.yaml`, its work log is `work_log.root` or `{root}/_data/worklog/`, its board is the `work.todos` of its fleet's policy, else `{root}/_data/todos.yaml`, and its inboxes are those of every configured or discovered agent.
  Its name is `$FLEET_MONITOR_FLEET`, the `fleet` key, or the work root's folder name.
- `--fleet NAME` names a fleet that has a policy on this host, or the current fleet.
  Each work area of the policy's captains is a work root, searched as above under that name, with the caller's `$AGENT_WORK_ROOT`, `$AGENT_FLEET_CONFIG`, and `$FLEET_MONITOR_FLEET` left out.
  A name that is neither is an error that lists the known fleets, and a named fleet whose policy names no captain work area is a problem.
- `--all-fleets` searches the current fleet and every fleet with a policy, each work root once.
  A fleet with no captain work area is left out without a problem.
- Outside a fleet, with no fleet named, the places are `$DECISION_LOG_FILE` or the per-user decision log, `$WORK_LOG_ROOT` or the per-user work log, and `$TODOS_FILE` or `todos.yaml` in the working directory, under the fleet name `user`; there are no inboxes.
- A file that is absent has no items.
  A file that cannot be read or parsed is a problem: the search goes on without it, the output lists the problem first, and the exit code is `1`.

## Items and Their Parts

Traces To: R-FLEET-245, R-FLEET-247

Each item has parts, the texts a pattern is tried on, each in a tier.

- **Source:** `decision`
  - item: a card of either section, by letter
  - title tier: `key`
  - question or description tier: `question`, `context`, option texts
  - body tier: answer note
- **Source:** `worklog`
  - item: an entry, as `YYYY-MM-DD@CODE:N`
  - title tier: `title`
  - question or description tier: none
  - body tier: `body`, append texts
- **Source:** `todos`
  - item: a task or subtask, by id
  - title tier: `id`, `title`
  - question or description tier: `description`, ref ids
  - body tier: none
- **Source:** `mail`
  - item: a message file in an inbox or its `read/`, as `AGENT/ID`
  - title tier: `subject`
  - question or description tier: `from`
  - body tier: the text

An item's date is the latest of its times: for a card its answer or closing time, else `created`; for an entry its `created` and its appends' `at`; for a task its `created`, `completed`, and status history times; for a message its `sent`.
An item with no readable time is undated.
An item is open when it is an open-status card, a task not `done` or `cancelled`, or an unread message.
A work log entry is never open.

## Ranking and Output

Traces To: R-FLEET-247, R-FLEET-248, R-FLEET-249

A hit's rank is, in order: its best tier, the lowest of the tiers of its matching parts; then its score, its match count plus `2` when the item is open, higher first; then its date, newest first with undated items last; then its fleet, source, file, and id, so the order is fixed.
An item chosen by `-v` has no tier or matches, so it ranks after every matching hit.

The output is one YAML mapping.
`problems`, when there are any, comes first, then `fleets`, `sources`, `patterns`, `hits`, and `omitted` when `--limit` cut hits.

- Each hit, or each of the first `--limit` hits, holds `fleet`, `source`, `file`, `id`, `matches`, `matched_in`, `matched_lines`, and `card`, with `parent` for a subtask and `inbox` for a message.
  `card` is the stored item: the decision card, the entry, the task without its subtasks, or the message listing with its `text`.
  A matched line reads `FIELD:N: TEXT`, and a context line, shown with `-C N`, reads `FIELD:N- TEXT`.
- `--limit` has no default.
  When it cuts hits, `omitted` is the number left out, and the summary line says so; without a cut there is no `omitted`.
- `-l` prints `hits` as `source:id` strings in rank order, each led by `FLEET/` when more than one fleet was searched, and `-c` prints `counts`, the number of hits of each searched source.
  Neither is cut by `--limit`; they cannot be combined.
- A summary line ends the output as [Agent-Friendly Output](cli-tolerance.md#agent-friendly-output) orders, and output of more than 200 lines is saved to a file and its path printed, as that section says.

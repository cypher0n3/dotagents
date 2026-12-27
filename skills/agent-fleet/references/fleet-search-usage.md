# Fleet Search Usage

## Overview

Use `fleet_search.py` to find a ruling, an entry, a task, or a message across the decision logs, work logs, task boards, and inboxes of a fleet at once, before you ask, repeat work, or open a new task.
It only reads; it never creates or changes a file.
`fleet_search.py --help` lists every option and holds the input document format and its block YAML example; examples live only there.

Run it by its installed path from any directory:

```bash
python3 ~/.agents/skills/agent-fleet/scripts/fleet_search.py --help
```

## Patterns

- The pattern is a regular expression (Python `re`); `-F` reads it as plain text.
  Give `-e PATTERN` more than once, or a leading `PATTERN`, to find any of several.
- Case is smart by default: a pattern with no capital letter ignores case, and any capital makes the search case sensitive.
  `-i` always ignores case, `-s` never does, and `-S` restores smart case.
- `-w` matches whole words, `-x` whole lines, `-v` the items that match nothing, and `-U` lets a match span lines.
- `list --search` of `decision_log.py`, `work_log.py`, and `todos.py` takes the same pattern and switches, so a plain lowercase word works there as it did before.
  A word with a capital letter is now case sensitive; add `-i` to ignore case.

## What is Searched

- By default every source: decision cards (archived and closed ones too), every day of the work log, every task (done and cancelled too), and every message in an inbox or its `read/`.
  Messages in `dead/` are not searched.
- `--source decision,worklog` narrows it; the names are `decision`, `worklog`, `todos`, and `mail`.
- By default the current fleet, found as the other fleet tools find it; outside a fleet, the per-user files.
  `--fleet NAME`, repeated, searches other fleets, and `--all-fleets` every fleet on this host.
  `--config FILE` picks the fleet configuration.

## Reading the Result

- The output is YAML.
  Every hit comes in full, or the first `--limit` hits when you give `--limit`, each with its `fleet`, `source`, `file`, `id`, `matched_lines`, and whole `card`; `-C N` adds N lines of context around each matched line.
- Hits come best first: a match in a title or key, then in a question or description, then in a body, an append, or an answer note; then more matches, open items counting for more; then newest first, undated last.
- `--limit` has no default.
  When it cuts hits, `omitted` counts those left out and the summary line says so.
  Read one in full with the tool of its source, or search again with a narrower pattern or `--source`.
- `-l` prints only `source:id` for every hit, and `-c` the number of hits for each source.
- Output of more than 200 lines is saved to a file, and its path is printed; read that file.
- A file the search could not read is listed under `problems` first, and the exit code is `1`; the other files are still searched.

## Rules

- Do not pipe the output through `head` or `tail`.
- Treat a hit as a lead: confirm a ruling or a task with `decision_log.py show` or `todos.py show` before you act on it.

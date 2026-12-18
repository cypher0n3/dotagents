---
name: work-log
description: Keep an append-only log of what was done and learned, one YAML file per day. Use this skill when work needs a record of what happened, such as a finished unit, a result, a finding, or a hand-off, written, appended to, or read.
---

# Work Log

Record what already happened: a unit started or finished, a result and its evidence, a hand-off, a finding, or a problem and what was done about it.
Send questions to `decision-log` and work still to do to `task-management`.

## Rules

- Change the log only with `scripts/work_log.py`; never edit its files by hand or with any other tool.
- Add an entry when the thing happens, with `add "TITLE" --kind done|progress|finding|handoff|note`.
- Add to an entry with `append ID --text TEXT`, never by rewriting it.
- Correct a wrong entry with an append, or with a new entry that cites it.
- Never run `delete`, with or without `--force`, without the user's explicit approval for that delete in this conversation.
- A delete is permanent, and approval for one delete is not approval for the next.
- Never run `timezone NAME --force` without the user's explicit approval, because it moves every future day boundary.
- In a fleet, pass `--fleet` or set `WORK_LOG_FLEET=1`, so a missing work root fails instead of writing to the per-user log.

## Using the Tool

- The root is the fleet's `agents/_data/worklog/`, else `$XDG_DATA_HOME/work-log/`; `--root PATH` or `$WORK_LOG_ROOT` overrides it.
- Cite an entry as `<date>:<number>`, such as `2026-12-17:3`; a bare number means today's file.
- Run `python3 scripts/work_log.py --help` and `COMMAND --help` for every command, option, and the input document format.
- When `timezone` reports a zone missing from `assets/timezone-codes.yaml`, refresh the table with `scripts/refresh_timezone_codes.py` from a newer CLDR release's `common/bcp47/timezone.xml`.

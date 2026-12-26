---
name: task-management
description: Manage structured task lists with human and agent assignees, priorities, and dependencies. Use this skill when planning or tracking standalone project tasks, not when updating an execution plan.
---

# Task Management

Use this skill to track project tasks and deliverables with structured YAML task lists.
For Cursor, Claude, or Xorc execution plans, use `update-todos`; to create one, use `detailed-execution-planner`.

For a fleet, use `agents/_data/todos.yaml`; otherwise store the file in `.agents/todos.yaml` or `.claude/todos.yaml` within the repo.
For multi-repo work, use a dedicated meta repo.
Point the CLI at the file with `--file PATH` or set `$TODOS_FILE`.
Commit the file alongside related changes.

Change the task list only with `todos.py`; never edit the YAML file directly or with any other tool, such as an editor, `sed`, `yq`, or an ad-hoc script.
The CLI validates before writing, and a `.lock` file beside the todos file serializes concurrent writers.
A file edited by hand is repaired on the next run with a `Note:` line, after a copy of the original is saved in the temporary directory; content that is ambiguous is an error that names the line.
A literal `\n` in a title or description is read as a line break.

Run `python3 scripts/todos.py --help` for the commands and `COMMAND --help` for each command's options and examples.
In a fleet, take a task only when your captain, the admiral, or the user directs you to; claim it with `start` from your agent folder before working, and a captain releases a dead peer's claim by setting the task back to `pending`.

Mark pool tasks with the tag `pool`; `list unassigned --tag pool` shows the unstarted ones.
Name the repositories a task touches with `--repo NAME ...`, and mark a multi-repo task that must land under one gate with `--lands-together`.
Link a task to issues, epics, chapters, and other units with `--ref`, and query them with `list --ref` and `refs`; see `--help`.
Backdate a task or status change with `--at` only to record past work, oldest change first.
The CLI needs only Python 3 and the shared `skills/_lib` folder beside this skill.

See `assets/todos-example.yaml` for an example and `assets/todos-schema.json` for the JSON Schema specification.

The behavior this tool guarantees is summarized in [Board Rules](references/board-rules.md).

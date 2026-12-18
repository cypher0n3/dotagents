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

Run `python3 scripts/todos.py init --title "Title" --file PATH` to create the file.
Run `python3 scripts/todos.py list [all|human|agent|unassigned] --file PATH` to list open tasks; filter with `--status`, `--priority`, `--tag`, or `--repo`.
Run `python3 scripts/todos.py add "Task title" --file PATH` to add a task; it prints the task's `id`, and repeating the same add returns the existing open task.
Run `python3 scripts/todos.py update TASK_ID --file PATH` with field flags to change a task.
Run `python3 scripts/todos.py done TASK_ID --file PATH` to mark a task done.
Run `python3 scripts/todos.py start TASK_ID --file PATH` to mark a task in progress, `show TASK_ID` for every field and subtask, `move TASK_ID --parent ID` or `--root` to re-parent it, `remove TASK_ID [--recursive]` to delete it, and `clean` to drop done tasks.
Assign a fleet task with `--assignee NAME`, naming an agent or lane; run `start` from your agent folder to claim it under the task lock before working.
Let the lead release a dead peer's claim by setting the task back to `pending`.
Add `--dry-run` to `add`, `update`, `done`, `start`, `remove`, `move`, or `clean` to preview the change without writing it.
Run `python3 scripts/todos.py --help` for all commands and `COMMAND --help` for options.

Mark evergreen pool tasks with the tag `pool`; `list unassigned --tag pool` shows the unstarted ones.
Name the repositories a task touches with `--repo NAME ...`, and mark a multi-repo task that must land under one gate with `--lands-together`.
The CLI needs only Python 3 and the shared `skills/_lib` folder beside this skill.

See `assets/todos-example.yaml` for an example and `assets/todos-schema.json` for the JSON Schema specification.

Switches work before or after the command name, a few synonyms are accepted (`--state` for `--status`, `--path` for `--file`), enumerated values are case-insensitive, and a usage error prints a corrected example.
An argument error the parser catches exits with 2, and one the tool detects itself exits with 1.

The behavior this tool guarantees is specified in [Task Management](../../docs/specs/task-management.md).

For several operations at once, pass `--input FILE` or pipe a YAML or JSON document; `--help` shows the format and an example.

---
name: task-management
description: Manage structured task lists with human and agent assignees, priorities, dependencies. Use for standalone project planning, not execution plan updates.
---

# Task Management

Use this skill to track project tasks and deliverables with structured YAML task lists.
Do not use this for Cursor/Claude/Xorc execution plans; use `update-todos` for those.
For creating execution plans, see `detailed-execution-planner`.

Store the todos file in `.agents/todos.yaml` or `.claude/todos.yaml` within the repo.
For multi-repo work, use a dedicated meta repo.
Point the CLI at the file with `--file PATH` or set `$TODOS_FILE`.
Commit the file alongside related changes.

Change the task list only through the CLI; never edit the YAML file directly.
The CLI validates before writing, preserving file integrity, and a `.lock` file beside the todos file serializes concurrent writers.
Inline lists such as `tags: [a, b]` in a hand-edited file are rewritten in block style on the next change, with a notice.

Run `python3 scripts/todos.py init --title "Title" --file PATH` to create the file.
Run `python3 scripts/todos.py list [all|human|agent|unassigned] --file PATH` to list open tasks; filter with `--status`, `--priority`, `--tag`, or `--repo`.
Run `python3 scripts/todos.py add "Task title" --file PATH` to add a task.
Run `python3 scripts/todos.py update TASK_ID --file PATH` with field flags to change a task.
Run `python3 scripts/todos.py done TASK_ID --file PATH` to mark a task done.
Run `python3 scripts/todos.py --help` for all commands and `COMMAND --help` for options.

Mark evergreen pool tasks with the tag `pool`; `list unassigned --tag pool` shows the unstarted ones.
Name the repositories a task touches with `--repo NAME ...`, and mark a multi-repo task that must land under one gate with `--lands-together`.
The CLI needs only Python 3 and the shared `skills/_lib` folder beside this skill in the repository.

See `assets/todos-example.yaml` for an example and `assets/todos-schema.json` for the JSON Schema specification.

This tool's switches follow the tolerant CLI rules (switches before or after the command, a few synonyms, case-insensitive enumerated values, a corrected example on a usage error) in `docs/specs/cli-tolerance.md`.

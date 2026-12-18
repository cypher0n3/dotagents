# Task Management Requirements

## Overview

This document defines the requirements for the task-management skill: the `todos.py` command-line tool that creates and edits a YAML task list.
The [Task Management](task-management.md) specification describes how these requirements are met.
The agent fleet uses the tool as its task board.
Its requirements for the `tags`, `repos`, and `lands_together` fields, for retried adds, for tolerant arguments, for file repair, and for safe writes stay in the [Agent Fleet Coordination Requirements](agent-fleet-requirements.md), and this document does not repeat them.

## Invocation Requirements

These requirements define the commands, where the tool finds its file, and how it reports the outcome.

### R-TODOS-001: Task File Commands

`todos.py` SHALL provide the commands `init`, `list`, `show`, `add`, `update`, `done`, `start`, `remove`, `move`, `clean`, and `meta`.

### R-TODOS-002: File Path Resolution

Every command SHALL use the file named by `--file`, else the file named by the `TODOS_FILE` environment variable, else `todos.yaml` in the current directory.

### R-TODOS-003: Missing File

Every command except `init` SHALL exit with code 1, print an error to standard error, and create no file when the file does not exist.

### R-TODOS-004: Success Exit Code

A command that did what was asked, or found nothing to do, SHALL exit with code 0.

### R-TODOS-005: Error Exit Code

A command that fails for a reason of its own, including an argument error it detects itself, SHALL exit with code 1 and change nothing.

### R-TODOS-006: Parser Usage Error Exit Code

A command line that the argument parser rejects, such as an unknown switch or a value outside a fixed set of choices, SHALL exit with code 2.

## Init Requirements

These requirements define how a task file is created.

### R-TODOS-007: Init Creates an Empty File

`init` SHALL create a file holding a `meta` section with the optional `--title` and the creation and update times, and an empty task list.

### R-TODOS-008: Init Never Overwrites

`init` SHALL exit with code 1 and leave the file unchanged when the file already exists.

## File Format and Validation Requirements

These requirements define what a valid task file is and when the tool checks it.

### R-TODOS-009: File Structure

A task file SHALL be a YAML mapping with a `todos` list of task mappings and an optional `meta` mapping, as [`todos-schema.json`](../../skills/task-management/assets/todos-schema.json) defines.

### R-TODOS-010: Malformed Structure Refused on Load

Every command except `init` SHALL exit with code 1 and change nothing when the file has no `todos` list, when `todos` or any `subtasks` value is not a list, or when an entry of either list is not a mapping.

Rationale: A hand-edited file can hold a string where a task belongs, and a clear error is better than a crash in a later command.

### R-TODOS-011: Task IDs Are Unique

Every command except `init` SHALL exit with code 1 and change nothing when two tasks in the file, at any depth, share an ID.

### R-TODOS-012: Validation Before Write

A command SHALL exit with code 1 and leave the file unchanged when the content it would write does not conform to the schema, to R-TODOS-010, to R-TODOS-011, or to R-TODOS-081.

### R-TODOS-013: Comments and Layout Kept

A write SHALL keep the comments and the layout that the file already held.

### R-TODOS-080: Schema Checked on Load

Every command except `init` SHALL exit with code 1 and change nothing when the file, once any repairable drift is repaired, does not conform to the schema.

Rationale: A file that every write would refuse should not be read as if it were valid, and drift the repair can fix should never be refused.

### R-TODOS-081: Dependencies Checked on Load

Every command except `init` SHALL exit with code 1, change nothing, and name the task IDs involved when the dependencies form a loop, a task that depends on itself included.
When a dependency names no task in the file, every command except `init` SHALL instead drop it, as [R-TODOS-087](#r-todos-087-a-removed-task-is-no-longer-a-dependency) requires, print a `Note:` line on standard error that names the task and the dropped ID, and keep the drop in the file at its next write.

Rationale: Refusing such a dependency would block the commands that fix it.

### R-TODOS-014: Meta Update Time

Every command that changes the file SHALL set `meta.updated` to the current time, creating the `meta` section when it is missing.

## IDs and Subtasks Requirements

These requirements define how tasks are named, nested, moved, and removed.

### R-TODOS-015: Generated IDs

`add` without `--id` SHALL give the task an ID derived from its title that is unique among all tasks at any depth.

### R-TODOS-016: Custom IDs

`add --id` SHALL give the task the ID it was given.

### R-TODOS-017: Custom ID Must Be Free

`add --id` SHALL exit with code 1 and change nothing when a task already has that ID.

### R-TODOS-018: ID Rename

`update --new-id` SHALL rename the task and change every dependency on the old ID to the new one.

### R-TODOS-085: Rename Needs an ID

`update --new-id` with an empty value SHALL exit with code 1 and change nothing.

### R-TODOS-086: Dependencies Checked Against the Renamed IDs

`update --new-id` SHALL check a dependency added in the same command against the task IDs as they are after the rename.

### R-TODOS-019: Rename Needs a Free ID

`update --new-id` SHALL exit with code 1 and change nothing when another task already has the new ID.

### R-TODOS-020: Unknown Task

`show`, `update`, `done`, `start`, `remove`, and `move` SHALL exit with code 1 and change nothing when no task has the given ID.

### R-TODOS-021: Subtask Creation

`add --parent` SHALL add the task as a subtask of the named task, at any depth.

### R-TODOS-022: Parent Must Exist

`add --parent` SHALL exit with code 1 and change nothing when the named task does not exist.

### R-TODOS-023: Move to a New Parent

`move --parent` SHALL re-parent the task, with its subtasks, under the named task.

### R-TODOS-024: Move to the Top Level

`move --root` SHALL move the task, with its subtasks, to the top level of the list.

### R-TODOS-025: Move Needs One Destination

`move` SHALL exit with code 1 and change nothing unless exactly one of `--parent` and `--root` is given.

### R-TODOS-026: Move Never Creates a Loop

`move` SHALL exit with code 1 and change nothing when the new parent is the task itself or one of its own subtasks, at any depth.

### R-TODOS-027: Move to the Current Place

`move` SHALL exit with code 0 and change nothing when the task is already under the named parent, or already at the top level for `--root`.

### R-TODOS-028: Remove Needs Recursive for Subtasks

`remove` SHALL exit with code 1 and change nothing when the task has subtasks and `--recursive` is not given.

### R-TODOS-029: Recursive Remove

`remove --recursive` SHALL remove the task and all of its subtasks, at any depth.

### R-TODOS-030: Removal Drops Dependencies

`remove` SHALL drop the dependency on every task it removes, subtasks included under `--recursive`, from every remaining task at any depth.

## Dependency and Clean Requirements

These requirements define the dependency check and the `clean` command.

### R-TODOS-087: A Removed Task is No Longer a Dependency

A task removed from the file by any route, `remove`, `remove --recursive`, `clean`, or an edit by hand, SHALL no longer be a dependency of any remaining task at any depth.

Rationale: [R-TODOS-030](#r-todos-030-removal-drops-dependencies) and [R-TODOS-035](#r-todos-035-clean-drops-dependencies) apply this rule to the commands, and [R-TODOS-081](#r-todos-081-dependencies-checked-on-load) to a file edited by hand.

### R-TODOS-031: Dependencies Must Exist

`add` and `update` SHALL exit with code 1 and change nothing when a dependency they add names a task that does not exist.

### R-TODOS-032: No Self-Dependency

`add` and `update` SHALL exit with code 1 and change nothing when a dependency they add names the task itself.

### R-TODOS-082: No Dependency Loop Created

`add` and `update` SHALL exit with code 1 and change nothing when a dependency they add would form a loop.

### R-TODOS-033: Clean Removes Done Tasks

`clean` SHALL remove every task whose status is `done`, at any depth, and leave every other task.

### R-TODOS-034: Clean Keeps a Done Parent With Remaining Subtasks

`clean` SHALL keep a done task that still has a subtask after the done subtasks are removed.

### R-TODOS-083: Clean Reports Every Removed Task

`clean`, with or without `--dry-run`, SHALL count and list every task it removes, a task with no ID included.

### R-TODOS-035: Clean Drops Dependencies

`clean` SHALL drop the dependency on every task it removes from every remaining task at any depth.

## Task Field Requirements

These requirements define how `add`, `update`, `done`, and `start` set fields.
The `tags`, `repos`, and `lands_together` fields are the fleet's, and the [Agent Fleet Coordination Requirements](agent-fleet-requirements.md) own what the fleet needs of them.

### R-TODOS-036: Completion Stamp

A command that sets the status `done` SHALL set `completed` to the current time unless the task already has one.

### R-TODOS-037: Completion Stamp Removed on Reopen

A command that moves a done task to another status SHALL remove its `completed` time.

### R-TODOS-084: Blocked Reason Removed on Unblock

A command that moves a blocked task to another status SHALL remove its `blocked_reason`.

### R-TODOS-038: Done Shortcut

`done` SHALL set the task's status to `done`.

### R-TODOS-039: Start Shortcut

`start` SHALL set the task's status to `in_progress`.

### R-TODOS-040: Blocked Reason Sets Blocked

`add` and `update` with `--blocked-reason` and no `--status` SHALL set the status to `blocked`.

### R-TODOS-041: Blocked Reason Conflicts With Another Status

`add` and `update` SHALL exit with code 1 and change nothing when `--blocked-reason` is given with a `--status` other than `blocked`.

### R-TODOS-042: Due Date Form

`add` and `update` SHALL exit with code 1 and change nothing when `--due` is not a real calendar date in `YYYY-MM-DD` form.

### R-TODOS-043: Agent Assignee Needs an Agent Type

`add` and `update` SHALL exit with code 1 and change nothing when the result would be an agent assignee with no agent type.

### R-TODOS-044: Assignee Fields Match the Kind

`add` and `update` SHALL exit with code 1 and change nothing when `--assignee-name` is given for an agent assignee, or `--agent-type` or `--requires-human-review` for a human assignee.

### R-TODOS-045: Editing the Current Assignee

`update` with an assignee field but no `--assignee-kind` SHALL edit the task's current assignee, and with no current assignee SHALL exit with code 1 and change nothing.

### R-TODOS-046: Clearing the Assignee

`update --clear-assignee` SHALL remove the task's assignee.

### R-TODOS-047: Clearing the Priority

`update --clear-priority` SHALL remove the task's priority.

### R-TODOS-048: Clearing Text Fields

`update` given an empty string for `--description`, `--blocked-reason`, `--due`, or `--created` SHALL remove that field.

### R-TODOS-049: List Field Editing

`add` and `update` SHALL set, add to, remove from, and clear the lists `depends_on`, `tags`, `repos`, and `acceptance_criteria` through their flags.

### R-TODOS-050: No Duplicate List Items

`add` and `update` SHALL NOT store an item twice in one of those lists.

### R-TODOS-051: No Empty Lists

`add` and `update` SHALL NOT leave an empty list in the file.

### R-TODOS-052: File Entry Editing

`add` and `update` SHALL add, remove, and clear a task's file entries, and change an entry's operation, reason, and renamed path, through their flags.

### R-TODOS-053: File Entry Errors

`add` and `update` SHALL exit with code 1 and change nothing for a file operation outside `create`, `read`, `update`, and `delete`, for a path that is already listed, and for a modifier that names a path that is not listed.

### R-TODOS-054: Lands-Together Set

`add` and `update` with `--lands-together` SHALL set `lands_together` to true.

### R-TODOS-055: Lands-Together Cleared

`add` and `update` with `--no-lands-together` SHALL remove `lands_together`.

### R-TODOS-056: No Change Reported

`update` given no field flag SHALL print that no updates were specified and change nothing.

### R-TODOS-057: Absent Status and Priority

A task with no `status` SHALL be treated as `pending`, and a task with no `priority` as `medium`.

## List and Show Requirements

These requirements define what `list`, `show`, and `meta` print.

### R-TODOS-058: Open Tasks by Default

`list` without `--status` SHALL print only tasks whose status is `pending`, `in_progress`, or `blocked`.

### R-TODOS-059: Status Filter

`list --status` SHALL print only tasks with that status, including `done` and `cancelled`.

### R-TODOS-060: Assignee Kind Filter

`list` SHALL print only tasks whose assignee kind matches its `all`, `human`, `agent`, or `unassigned` argument, `all` by default.

### R-TODOS-061: Priority Filter

`list --priority` SHALL print only tasks with that priority.

### R-TODOS-062: Tag Filter

`list --tag` SHALL print only tasks whose `tags` list holds that tag.

### R-TODOS-063: Repo Filter

`list --repo` SHALL print only tasks whose `repos` list holds that repository name.

### R-TODOS-064: Repo Filter Ignores Non-Lists

`list --repo` SHALL NOT match a task whose `repos` value is not a list.

### R-TODOS-065: Filters Combine

`list` SHALL print only tasks that match every filter given.

### R-TODOS-066: List Order

`list` SHALL print tasks from critical priority to low, then oldest created first, then by ID, with tasks that have no creation time last within a priority.

### R-TODOS-067: A Closed Parent Hides its Subtasks

`list` without `--status` SHALL NOT print a subtask of a task that is `done` or `cancelled`.

### R-TODOS-068: Blocked Reason Listed

`list` SHALL print the blocked reason under a task that has one.

### R-TODOS-069: Empty List Message

`list` SHALL print a message naming the filters when no task matches.

### R-TODOS-070: Show

`show` SHALL print every field that the task has set, then its subtasks nested one level deeper, to any depth.

### R-TODOS-071: Meta Show

`meta --show` SHALL print the `meta` section.

### R-TODOS-072: Meta Set

`meta --title` and `meta --created` SHALL set that `meta` field, or remove it for an empty string.

## Dry Run Requirements

These requirements define the preview mode.

### R-TODOS-073: Dry Run Writes Nothing

`add`, `update`, `done`, `start`, `remove`, `move`, and `clean` with `--dry-run` SHALL NOT change the file.

### R-TODOS-074: Dry Run Reports the Change

A dry run that would change the file SHALL print a `Dry run:` line saying what the command would do and, for `clean`, which tasks and dependencies it would remove.

### R-TODOS-075: Dry Run Keeps Errors

A dry run SHALL fail with the same error and exit code as the real command for an unknown task, a missing parent, a refused move, a refused remove, an invalid field value, and a result that fails the validation of R-TODOS-012.

## Concurrency Requirements

These requirements define how concurrent runs of the tool behave.

### R-TODOS-076: Writers Take Turns

Two commands that change the same file at the same time SHALL both take effect, so that neither loses the other's change.

### R-TODOS-077: Lock Timeout

A command that cannot get the file's lock within the wait limit SHALL exit with code 1 and change nothing.

### R-TODOS-078: Readers Do Not Wait

`list` and `show` SHALL NOT wait for a writer.

## Output Requirements

These requirements define what a command prints on success.

### R-TODOS-079: Change Confirmation

A command that changes the file SHALL print a line saying what it did.

## Fleet Lane Requirements

[R-PEER-005 and R-PEER-006](peer-agents-requirements.md#r-peer-005-lane-assignment) define lane assignment and claims, extending agent assignees and the `start` command without changing standalone human task handling.
[Lane Assignment and Claims](task-management.md#lane-assignment-and-claims) defines the shared board, scalar and mapping assignees, visibility, claimant retries, locked refusal, and captain release.

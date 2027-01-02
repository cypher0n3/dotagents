# Task Management Requirements

## Overview

This document defines the requirements for the task-management skill: the `todos.py` command-line tool that creates and edits a YAML task list.
The [Task Management](task-management.md) specification describes how these requirements are met.
The agent fleet uses the tool as its task board.
Its requirements for the `tags`, `repos`, and `lands_together` fields, for retried adds, for tolerant arguments, for file repair, and for safe writes stay in the [Agent Fleet Coordination Requirements](agent-fleet-requirements.md), and this document does not repeat them.

## Invocation Requirements

These requirements define the commands, where the tool finds its file, and how it reports the outcome.

### R-TODOS-001: Task File Commands

`todos.py` SHALL provide the commands `init`, `list`, `show`, `add`, `update`, `done`, `start`, `remove`, `move`, `clean`, `meta`, `refs`, and `config`.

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

A task file SHALL be a YAML mapping with a `todos` list of task mappings, an optional `meta` mapping, and an optional `config` mapping of board settings, as [`todos-schema.json`](../../skills/task-management/assets/todos-schema.json) defines.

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

### R-TODOS-114: IDs Hold at Most Five Words

A generated ID SHALL hold at most the first five whole words of the title, and `add --id` and `update --new-id` SHALL cut a longer ID after its fifth word and report the cut.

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

### R-TODOS-110: Backdated Tasks

`add` SHALL let a user record a task at a past time, and a task recorded this way SHALL carry a mark, shown by `show`, that it was recorded after the fact and when it was recorded.

### R-TODOS-111: Backdated Status Changes

`update`, `done`, and `start` SHALL let a user date a status change at a past time, and SHALL add each change dated this way to an append-only list on the task, shown by `show`, with the same mark.

### R-TODOS-112: Backdated Times Checked

A command given a future time, or a time for a status change earlier than one the task already holds, SHALL exit with code 1 and change nothing.
A day given without a time SHALL mean the start of that day in UTC.
A time given with the status the task already has dates no change, so the command SHALL skip the time, report it, and make its other changes.

### R-TODOS-038: Done Shortcut

`done` SHALL set the task's status to `done`.

### R-TODOS-039: Start Shortcut

`start` SHALL set the task's status to `in_progress`.

### R-TODOS-040: Blocked Reason Sets Blocked

`add` and `update` with `--blocked-reason` and no `--status` SHALL set the status to `blocked`.

### R-TODOS-041: Blocked Reason Conflicts With Another Status

`add` and `update` SHALL exit with code 1 and change nothing when `--blocked-reason` is given with a `--status` other than `blocked`.

### R-TODOS-042: Due Date Form

`add` and `update` SHALL read a `--due` written as a near form of a real calendar date, such as `2027-1-5`, `2027/01/05`, or a date with a time of day, as `YYYY-MM-DD` and report the fix, and SHALL exit with code 1 and change nothing when `--due` is no real calendar date.

### R-TODOS-043: Agent Assignee Needs an Agent Type

`add` and `update` SHALL exit with code 1 and change nothing when the result would be an agent assignee with no agent type.

### R-TODOS-044: Assignee Fields Match the Kind

`add` and `update` SHALL exit with code 1 and change nothing when the flags name both kinds of assignee: `--assignee-name` with an agent type, review flag, or agent kind, or `--agent-type` or `--requires-human-review` with a human kind.

### R-TODOS-045: Editing the Current Assignee

`add` and `update` with an assignee field but no `--assignee-kind` SHALL read the kind from the fields given and report it, and a field that names no kind SHALL edit the task's current assignee.

`add` and `update` SHALL read `--assignee NAME` given with assignee fields as the name or agent type those fields leave out, and report it.

### R-TODOS-046: Clearing the Assignee

`update --clear-assignee` SHALL remove the task's assignee.

### R-TODOS-047: Clearing the Priority

`update --clear-priority` SHALL remove the task's priority.

### R-TODOS-048: Clearing Text Fields

`update` given an empty string for `--description`, `--blocked-reason`, `--due`, or `--created` SHALL remove that field.

### R-TODOS-113: Extending a Description

`update` SHALL add text after the description with `--append-description`, alias `--description-append`, and before it with `--prepend-description`, alias `--description-prepend`, with a blank line between the new text and the existing description.
A task with no description SHALL take the text as its description.
Blank or whitespace-only text SHALL change nothing.
Before the join, the existing description's trailing whitespace and the new text's surrounding whitespace SHALL be trimmed.
Either switch given with `--description` SHALL exit with code 1 and change nothing.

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

## Ref Requirements

These requirements define `refs`, the typed links from a task to the issues, stories, epics, chapters, and other units of work it belongs to, the settings that define their kinds and trackers, and the queries over them.
The `tags` field keeps its meaning, and `refs` does not replace it.

### R-TODOS-088: Refs Field

A task MAY carry `refs`, a list of entries that each hold a `kind` and an `id`, and optionally a `tracker` and a `url`, and every command SHALL exit with code 1 and change nothing when an entry lacks `kind` or `id` or holds any other key.

### R-TODOS-089: Ref Kinds Come From a Closed List

A ref's kind SHALL be one of the built-in kinds the [Task Management](task-management.md#ref-kinds) specification lists, which include `other`, or a kind added by the board's settings or the user's settings file.

### R-TODOS-090: Kind Slips Are Corrected

A kind given to `add`, `update`, `list`, or `refs` that differs only in case from a known kind, or is a clear misspelling of exactly one known kind, SHALL be read as that kind, with a `Note:` line on standard error that names both.
A misspelling equally close to two known kinds SHALL be an error that names both.

### R-TODOS-091: Unknown Kind

A kind that is neither known nor a clear misspelling of a known kind SHALL make the command exit with code 1 and change nothing, with an error that names the board's settings, the user's settings file, and the kind `other`.

### R-TODOS-092: Ref Input Forms

`add` and `update` SHALL take a ref as the short form `KIND:ID` or `KIND@TRACKER:ID` and store it as a mapping, and SHALL also take it as a mapping, with an optional `url`, through [command input](cli-input-requirements.md#r-fleet-151-input-from-a-document).

### R-TODOS-093: Ref Editing

`add --ref` SHALL set a task's refs, and `update` SHALL add refs with `--add-ref`, remove them with `--remove-ref`, and clear them with `--clear-refs`, without storing a ref twice or leaving an empty list.

### R-TODOS-094: Removing a Ref the Task Does Not Hold

`update --remove-ref` SHALL exit with code 1 and change nothing when no ref of the task matches, and when the ref is inherited the error SHALL name the ancestor that holds it.

### R-TODOS-095: Trackers

A ref's `tracker` SHALL name a tracker defined in the board's settings, the user's settings file, or the built-in trackers `github`, `gitlab`, and `jira`.
A tracker name SHALL have its slips corrected as R-TODOS-090 does for kinds, and an unknown tracker SHALL make the command exit with code 1 and change nothing.

### R-TODOS-096: Tracker Links

`show` SHALL print a link for each ref whose own `url` is set, or whose tracker defines a URL template, and SHALL NOT store a derived link in the file.

### R-TODOS-097: Tracker Inference

When a ref given to `add` or `update` has no tracker, the tool SHALL store the one tracker that the board's settings and the user's settings file define for the ID's form, `OWNER/REPO#N` for a GitHub or GitLab tracker and `KEY-N` for a Jira tracker, with a `Note:` line, and SHALL store no tracker when they define none.

### R-TODOS-098: Ambiguous Tracker

When two or more defined trackers fit a ref's ID form, `add` and `update` SHALL exit with code 1 and change nothing, with an error that names the candidates and the `KIND@TRACKER:ID` form.

Rationale: The operator decides which tracker an ID belongs to; the tool asks rather than guesses.

### R-TODOS-099: Board Settings

A task file's optional top-level `config` mapping, separate from `meta`, SHALL hold the board's `ref_kinds`, a list of kind names, and its `trackers`, a mapping of tracker name to its `type` and optional `url` template.

Rationale: Settings stored with the board travel with it, so every teammate's tool accepts the board's kinds.

### R-TODOS-100: User Settings File

The tool SHALL read the user's defaults from `${XDG_CONFIG_HOME:-~/.config}/dotagents/todos-config.yaml`, with the same `ref_kinds` and `trackers` keys, and SHALL ignore a missing file and, with a `Note:` line, a file it cannot read or that does not match those keys.

### R-TODOS-101: Settings Precedence

The known kinds SHALL be the built-in kinds together with those of the user's settings file and of the board, and a tracker named in more than one place SHALL take the board's definition, else the user file's, else the built-in one.

### R-TODOS-102: Config Command

`config` SHALL print the effective kinds and trackers with where each comes from, and SHALL add and remove kinds and trackers in the board's settings, or in the user's settings file with `--user`, so that no one edits either file by hand.
`config` SHALL exit with code 1 and change nothing for an invalid name or tracker type, or for a removal of a kind or tracker that the targeted settings do not hold.

### R-TODOS-103: Refs Are Inherited

A subtask SHALL carry every ref of its ancestors, in addition to its own, wherever the tool reads refs, and the tool SHALL NOT copy an inherited ref into the file, so moving a task changes what it inherits with no other edit.

### R-TODOS-104: Refs Shown

`show` SHALL print the task's own refs and its inherited refs, each inherited ref marked `(from PARENT)` with the ID of the ancestor that holds it.

### R-TODOS-105: Ref Filter

`list --ref` SHALL match a task when one of its own or inherited refs matches: `KIND` any ref of that kind, `KIND:ID` that exact ID, and `KIND:PREFIX*` an ID that starts with `PREFIX`.
`KIND@TRACKER` before the colon SHALL match only refs of that tracker, and a kind with no tracker SHALL match refs of any tracker.

### R-TODOS-106: Ref Filters Combine

`list` given `--ref` more than once SHALL print only tasks that match every one, or with `--any` only tasks that match at least one.

### R-TODOS-107: Search

`list --search PATTERN` SHALL print only tasks whose title, description, or the ID of one of their own or inherited refs matches the pattern, as [R-FLEET-244](fleet-search-requirements.md#r-fleet-244-one-rg-style-matcher) reads patterns.

### R-TODOS-108: Refs Listing

`refs` with no argument SHALL print, as YAML, every ref in use on the board, counting inherited refs, with the number of open tasks and of done tasks that carry it, following [Agent-Friendly Output](cli-output-requirements.md).

### R-TODOS-109: Refs Rollup

`refs SPEC`, with `SPEC` in any form `list --ref` takes, SHALL print, as YAML, every task at any depth that carries a matching ref, own or inherited, and the number of those tasks, of those done, and of those open.

## Fleet Lane Requirements

[R-PEER-005 and R-PEER-006](peer-agents-requirements.md#r-peer-005-lane-assignment) define lane assignment and claims, extending agent assignees and the `start` command without changing standalone human task handling.
[Lane Assignment and Claims](task-management.md#lane-assignment-and-claims) defines the shared board, scalar and mapping assignees, visibility, claimant retries, locked refusal, and captain release.

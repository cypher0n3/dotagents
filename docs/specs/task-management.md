# Task Management

## Status and Scope

Traces To: R-TODOS-001

The standalone task tool is implemented; lane assignment and claims are the approved extension specified below.
The requirements are in [Task Management Requirements](task-management-requirements.md).

This specification describes the task-management skill and its lane extension: the entry point [`todos.py`](../../skills/task-management/scripts/todos.py), the `todos_lib` package beside it, the schema [`todos-schema.json`](../../skills/task-management/assets/todos-schema.json), and the example [`todos-example.yaml`](../../skills/task-management/assets/todos-example.yaml).
The agent-facing instructions are in [`SKILL.md`](../../skills/task-management/SKILL.md).
The tool uses only the standard library and the shared [`skills/_lib`](../../skills/README.md) packages.

The agent fleet uses the tool as its task board, and the fleet specification owns that use; see [Fleet Fields](#fleet-fields).
Three rules are shared with other tools and are cited here, not repeated: [Tolerant CLI](cli-tolerance.md), [Tool-Maintained File Repair](file-repair.md), and [YAML Lite and Schema Lite](yaml-lite.md).

## Modules

Traces To: R-TODOS-001

`todos.py` parses the command line, repairs the file, and dispatches to a handler in `todos_lib`.

- `cli_parser.py` builds the parser, one subcommand each for `init`, `list`, `show`, `add`, `update`, `done`, `start`, `remove`, `move`, `clean`, and `meta`.
- `loading.py` loads the file for a command, and `io_ops.py` holds the checks and writes the file.
- `models.py` holds the allowed values, ID generation, task lookup, the dependency check, and dependency pruning.
- `mutations.py` applies the field flags that `add` and `update` share.
- `basic_commands.py` holds `init`, `add`, and `remove`; `advanced_commands.py` holds `move`, `clean`, and `meta`; `update_command.py` holds `update`, which `done` and `start` also use; `list_show.py` and `display.py` hold `list`, `show`, and their printing.
- `repair.py` holds the file's kind for the shared repair helper.
- `__init__.py` adds `skills/_lib` to the import path and imports `yaml_lite`, `schema_lite`, `locked_file`, `cli_tolerance`, and `file_repair`.

## Command Flow

Traces To: R-TODOS-002, R-TODOS-003, R-TODOS-004, R-TODOS-005, R-TODOS-006

Every run goes through the same steps in this order.

1. `cli_tolerance.parse` rewrites and parses the arguments, as [Tolerant CLI](cli-tolerance.md#todospy) describes for this tool.
   A parser rejection exits with code 2.
2. `check_arguments` reports the errors the parser cannot express, each through the parser's `error` with exit code 1: `move` without exactly one of `--parent` and `--root`, `--blocked-reason` with a `--status` other than `blocked` on `add` or `update`, a `--due` that is not a calendar date on `add` or `update`, and a `--created` outside the accepted timestamp forms on `update` or `meta`.
   A `--created` that parses is rewritten to `YYYY-MM-DDTHH:MM:SSZ`, with a `Note:` line when the text changed; an empty string passes through to clear the field.
3. The path is `--file`, else `$TODOS_FILE`, else `todos.yaml` in the current directory.
4. For every command but `init`, when the file exists, `file_repair.load_repaired` repairs it as [Repair](#repair) describes.
5. `done` and `start` run `update` with only a status, `done` or `in_progress`.
   Every other command runs its own handler.
   Fleet starts also apply [Lane Assignment and Claims](#lane-assignment-and-claims).
6. `list` and `show` run unlocked; every other command runs inside the file lock, as [Locking and Writing](#locking-and-writing) describes.

A handler returns its exit code; [Exit Codes](#exit-codes) lists them.
Every error is one line on standard error that starts `Error:`, except the usage errors of steps 1 and 2, which print the parser's usage line, the message, and a corrected example.
A missing file is `Error: File not found: PATH` from the load in each handler, and no handler creates a file except `init`.

## File Format

Traces To: R-TODOS-009

The file is a YAML mapping read and written through `yaml_lite`.
[`todos-schema.json`](../../skills/task-management/assets/todos-schema.json) is the one definition of the fields, their types, and their allowed values, and it is checked with `schema_lite`; this specification does not list them again.
`claimed_by` is an optional string naming the agent holding a fleet task claim.
The example [`todos-example.yaml`](../../skills/task-management/assets/todos-example.yaml) shows a valid file, and a unit test keeps it valid.

Facts the schema does not carry:

- `status` defaults to `pending` and `priority` to `medium` when absent, wherever the tool reads them.
- The tool writes `created`, `updated`, and `completed` as ISO 8601 UTC with `+00:00`, with microseconds, and `--created` is stored as `YYYY-MM-DDTHH:MM:SSZ`.
- `due` is a date, with no time of day.
- The schema allows a blocked task with no `blocked_reason`, and a `blocked_reason` on a task of any status.
- Keys are written in the schema's order, and comments and layout loaded from the file are kept through a write.

## Loading and Validation

Traces To: R-TODOS-010, R-TODOS-011, R-TODOS-080, R-TODOS-081

Every command except `init` loads through `loading.py`: a read-only command through `load_view`, and a mutating command through `editing`, which holds the file lock while it loads and yields the data the command changes and writes.
Both run these steps.

1. Read the file once through `file_repair.load_held`, so the file is parsed once and the lock is not taken twice.
   `load_view` reads in dry-run mode with the repair notes discarded and takes no lock.
   `editing` reads under the lock it holds, and writes the repair first, as [Repair](#repair) describes, unless the command is a dry run; `update` and its shortcuts read in dry-run mode and persist the repair themselves once their change is valid.
2. Run `validate_todos_structure` with missing dependencies allowed, whose errors print as `Error: MESSAGE`.
   Then `drop_missing_dependencies` in `models.py` collects every dependency, at any depth, that names no task and removes it with `prune_dependencies`; each task changed prints `Note: task 'ID' depends on DEP, which names no task; dropped it`, or `on A, B, which name no task; dropped them` for several.
   The command works on the pruned data, so its write, if it makes one, keeps the drop, and a command that writes nothing leaves the file as it was.
3. Delete every `tags: null`, at any depth, since a null means no tags, as [Board Tag Handling](agent-fleet.md#board-tag-handling) states.
4. Run `check_data`, the check of a write: the schema, then `validate_todos_structure` again.
   A failure prints `Error: Validation failed: REASON; changes not written to preserve file integrity`.

Any failure exits with code 1 and leaves the file unchanged.
`validate_todos_structure` checks these, in order.

- A file that is not a mapping is an error naming the path.
- A missing `todos` key is `Missing 'todos' array in YAML structure`.
- `todos` and every `subtasks` value must be a list, and every entry in each must be a mapping; the error names the list, by `todos` or by `<id>.subtasks`, and shows the offending entry.
- A task ID seen twice, at any depth, is `Duplicate todo ID: ID`.
- The dependency graph, as [Dependencies](#dependencies) describes.

A parse error and a read error each print `Error:` and exit with code 1.

## Locking and Writing

Traces To: R-TODOS-012, R-TODOS-013, R-TODOS-014, R-TODOS-076, R-TODOS-077, R-TODOS-078, R-FLEET-020, R-FLEET-066

Each mutating command handler runs inside `editing`, and `init` inside `lock`, which holds `locked_file.locked(path)`, so the lock covers the load, the change, and the write, and `init`'s existence check too.
The lock, its wait of 30 seconds, and its stale-lock handling are those of [Locked File Writes](yaml-lite.md#locked-file-writes).
A lock that cannot be taken, including by timeout, is `Error: cannot lock PATH: REASON` with exit code 1.
Read-only commands take no lock and read whichever whole file the last rename left.

`write_data` is the one write path, and it runs these steps.

1. Run `check_data`, as step 4 of [Loading and Validation](#loading-and-validation) describes, which raises when it fails.
2. Put the keys in the schema's order with `file_repair.schema_order`.
3. Write with `yaml_lite.dump_checked`, which writes a temporary file, parses it back, keeps the last good copy in the state directory, and renames it over the file, as [yaml-lite](yaml-lite.md#locked-file-writes) and R-FLEET-066 describe.
   A write error is `Error writing file: REASON` with exit code 1.

A handler changes the loaded data in memory and calls `commit` once at the end, which runs `check_data` and prints the handler's `Dry run:` line under `--dry-run` and calls `write_data` otherwise, so an error before that point leaves the file as it was.
Every failure raises a `TodosError`, a `cli_tolerance.ToolError`, which `main` reports once through `cli_tolerance.report_tool_error`; a read failure is printed as `Error loading YAML: REASON` and a write failure as `Error writing file: REASON`.
`touch_meta` sets `meta.updated` to the current UTC time, creating `meta`, immediately before each write that a handler makes.

## Repair

Traces To: R-FLEET-094, R-FLEET-095, R-FLEET-096

The todos file is a kind of the shared repair helper, with its table in `repair.py`: the schema, a check that is `validate_todos_structure` with missing dependencies allowed, a `locate` function, the timestamp keys `created`, `updated`, and `completed`, and the `todos.py` forms of [Repairable Drift](file-repair.md#repairable-drift), with `dump_yaml` as its writer and `locked_file.locked` as its lock.
`locate` finds the `id:` line of the first task ID a check message names, the start of a loop or a quoted ID.
`editing` calls the helper for an explicit mutation except `init`, under the lock it already holds, with the command's `--dry-run` value.
`list`, `show`, and `meta --show` or `meta` without an update only load the in-memory view and never rewrite the source file or take its writer lock.
A repair error is `Error: MESSAGE` with exit code 1, and the command does not run.
The read-only view can contain normalised data; only an explicit mutation persists those repairs.

## IDs

Traces To: R-TODOS-015, R-TODOS-016, R-TODOS-017, R-TODOS-018, R-TODOS-019, R-TODOS-020, R-TODOS-085, R-TODOS-086, R-FLEET-091

A generated ID is built from the title in this order.

1. Lowercase the title and replace each run of characters outside `a-z` and `0-9` with one hyphen.
2. Strip leading and trailing hyphens.
3. Cut to 30 characters; an empty result becomes `task`.
4. While the candidate is in the set of every ID in the file, subtasks included, append `-1`, then `-2`, and so on to the cut text.

`add --id` skips generation and skips the retried-add match, and an ID already in the file is `Error: Task ID 'ID' already exists`.
`add` without `--id` first looks for a task at the same parent, or at the top level without `--parent`, whose title equals the given one after trimming and whose status is not `done` or `cancelled`.
A match returns `id` and `created: false` with a `Note:` line, and writes nothing, as [Retried Commands](cli-tolerance.md#retried-commands) and R-FLEET-091 describe.
Otherwise `add` writes and prints the YAML mapping `id` and `created: true`.

`update --new-id` runs first among the field changes, before any dependency check, so a dependency added in the same command is checked against the renamed IDs.
An empty value is `--new-id must not be empty`.
It refuses an ID that another task has, sets the new ID, and rewrites `depends_on` entries equal to the old ID in every task at any depth.
A new ID equal to the old one is reported as a rename.
An unknown ID for `show`, `update`, `done`, `start`, `remove`, or `move` is `Error: Task 'ID' not found`.

## Subtasks and Moving

Traces To: R-TODOS-021, R-TODOS-022, R-TODOS-023, R-TODOS-024, R-TODOS-025, R-TODOS-026, R-TODOS-027

A task's `subtasks` list holds its subtasks, to any depth.
`add --parent ID` finds the parent by ID anywhere in the tree and appends to its `subtasks`, creating the list; the field flags are applied to the new task first, so a field error is reported before a missing parent.
A missing parent is `Error: Parent task 'ID' not found`.

`move` runs these checks in order.

1. The task is found, else `Error: Task 'ID' not found`.
2. For `--root`: a task already in the top-level list prints `Task 'ID' is already at root level` and exits with code 0.
3. For `--parent`: the new parent is found, else `Error: Parent task 'ID' not found`.
4. A parent that is the task or any task in the task's own subtree is `Error: Cannot move task 'ID' under itself or its subtask 'PARENT'`, exit code 1, with no change.
   This check is made on the full subtree of the moved task, at any depth.
5. A task already in the parent's `subtasks` prints `Task 'ID' is already a subtask of 'PARENT'` and exits with code 0.
6. Under `--dry-run`, the command prints its `Dry run:` line and stops.
7. The task leaves its old list and joins the end of the new one, then every `subtasks` list left empty, at any depth, is deleted, and the file is written.

## Removing and Cleaning

Traces To: R-TODOS-028, R-TODOS-029, R-TODOS-030, R-TODOS-033, R-TODOS-034, R-TODOS-035, R-TODOS-083

`remove` finds the task, and a task with subtasks and no `--recursive` is `Error: Task 'ID' has subtasks. Use --recursive.`.
It removes the task from its list, collects the IDs of the task and of every task beneath it, and prunes those IDs from every remaining `depends_on` list.
`prune_dependencies` walks every task at any depth, drops the listed IDs, and deletes a `depends_on` list that is left empty.
The parent's `subtasks` list is not deleted when it empties through `remove`.

`clean` walks the top-level list, and each subtree, in this order for every task.

1. Clean its subtasks first, keeping those that remain.
2. A task whose status is `done` and that has remaining subtasks is kept, with only those subtasks, and its ID is not removed.
3. A task whose status is `done` and that has none is removed and joins the list of removed tasks, with or without an ID.
4. Any other task is kept with its remaining subtasks; a `subtasks` list left empty is deleted.

When no task was removed, `clean` prints `No completed todos to remove.` and exits with code 0 without writing.
Otherwise it prints `Found N completed todo(s) to remove:`, where `N` counts every removed task, then the sorted IDs, then each removed task with no ID as `(no id) TITLE` in tree order.
It prunes every removed ID from the dependencies of the remaining tasks and prints each pruned task with the IDs dropped.
A dry run prints the same lines, runs the check of a write on the result, then prints `Dry run: would remove N todo(s) (no changes written)`.
A real run writes and ends with `Removed N completed todo(s), M remaining.`, where `M` counts the top-level tasks left.

## Dependencies

Traces To: R-TODOS-031, R-TODOS-032, R-TODOS-018, R-TODOS-030, R-TODOS-035, R-TODOS-081, R-TODOS-082, R-TODOS-087

`depends_on` is a list of task IDs.
`add` and `update` check the IDs they add against the file's IDs before any other field change, apart from a rename: each must exist, and none may be the task itself.
The errors are `Dependency 'ID' not found` and `Task 'ID' cannot depend on itself`.
When a command adds a dependency, `apply_field_updates` then runs the graph check below on the whole tree, so a loop is refused with its own message before anything is written.

`check_dependency_graph` in `models.py` is the graph check, and `validate_todos_structure` runs it on every load and every write.
On load it runs with missing dependencies allowed, since loading drops them as [Loading and Validation](#loading-and-validation) describes.

1. Walk the tree top-down and map each task ID to its string dependencies; unless missing dependencies are allowed, a dependency that is no task's ID is `Dependency 'DEP' of task 'ID' not found`, with `?` for a task with no ID.
2. Walk depth-first from each ID in tree order, following dependencies in list order.
   Meeting the task just left is `Task 'ID' cannot depend on itself`, and meeting another ID on the current path is `Dependency loop: A -> B -> A`, which names the loop from its first ID.

The schema keeps the list free of repeats.
Three operations rewrite dependencies: a rename, `remove`, and `clean`.
Loading drops a dependency on a task removed by hand, as [Loading and Validation](#loading-and-validation) describes, so every route of removal ends the same way.

## Updating Fields

Traces To: R-TODOS-005, R-TODOS-056

`add` builds a task with `id`, `title`, and `created`, then applies the field flags to it through the same `apply_field_updates` that `update` uses, so one set of rules covers both.
`apply_field_updates` runs these steps in order, and a `ValueError` from any step prints `Error: MESSAGE`, exits with code 1, and discards every change made so far, because nothing has been written.

1. Rename, as [IDs](#ids) describes.
2. Check the dependencies being added.
3. Title, status, priority, and the clearable text fields.
4. Assignee.
5. The lands-together marker.
6. The list fields `depends_on`, `tags`, `repos`, and `acceptance_criteria`.
7. File entries.
8. The dependency graph check, when dependencies were added.

Each step returns a description of its changes; `update` joins them for its confirmation line, and an empty result is `No updates specified` with exit code 0.
`add` ignores the descriptions.

### Status

Traces To: R-TODOS-036, R-TODOS-037, R-TODOS-038, R-TODOS-039, R-TODOS-040, R-TODOS-041, R-TODOS-057, R-TODOS-084

A status given with `--status` is one of `pending`, `in_progress`, `blocked`, `done`, and `cancelled`, matched without regard to case.
Without `--status`, `--blocked-reason` sets `blocked`; with a different status it is an argument error, as [Command Flow](#command-flow) lists.
Setting `done` adds `completed` as the current time unless the task has one; setting another status on a task whose status was `done` deletes `completed`.
Setting a status other than `blocked` on a task whose status was `blocked` deletes `blocked_reason`, reported as `blocked_reason removed`; any other status change leaves it as it was.
`done` and `start` use this status rule; fleet starts also claim the task as [Lane Assignment and Claims](#lane-assignment-and-claims) defines.
An absent status counts as `pending` when the old status is read.

### Text and Date Fields

Traces To: R-TODOS-042, R-TODOS-047, R-TODOS-048

`--description`, `--blocked-reason`, `--due`, and `--created` go through `set_or_clear`: a non-empty value sets the field, an empty string deletes it, and an absent flag leaves it.
`add` has no `--created`, and sets `created` itself.
`--title` replaces the title and has no clearing form.
`--due` is checked as a real `YYYY-MM-DD` date before any change.
A literal `\n` in a free-text value becomes a line break, as [Tolerant CLI](cli-tolerance.md#escaped-line-breaks) describes.
`--priority` takes `low`, `medium`, `high`, or `critical`, and `--clear-priority` deletes it; `--priority` wins when both are given.

### Assignee

Traces To: R-TODOS-043, R-TODOS-044, R-TODOS-045, R-TODOS-046, R-PEER-005

Fleet scalar assignees follow [Lane Assignment and Claims](#lane-assignment-and-claims).
For the existing mapping form, `build_assignee` decides the assignee from the flags in this order.

1. With none of `--assignee-kind`, `--assignee-name`, `--agent-type`, and `--requires-human-review`, nothing changes.
2. Without `--assignee-kind`, the current assignee supplies the kind; a task with none is `Task has no assignee; pass --assignee-kind`.
3. A kind equal to the current one edits a copy of the current assignee; a different kind starts a new one.
4. A human assignee takes `--assignee-name`, with an empty string deleting it; `--agent-type` or `--requires-human-review` given as true is `--agent-type and --requires-human-review apply only to agent assignees`.
5. An agent assignee refuses `--assignee-name`, takes `--agent-type`, and needs one, from the flag or the current assignee, else `--agent-type required for agent assignee`.
6. `--requires-human-review` sets the flag true, and `--no-requires-human-review` deletes it.

`--clear-assignee` deletes the assignee and wins over the other assignee flags.
A task with no assignee counts as unassigned in `list`.

### List Fields

Traces To: R-TODOS-049, R-TODOS-050, R-TODOS-051

Each list field has these flags.
`add` takes the plain flag, `--tags` for example, and `update` takes `--add-FLAG`, `--remove-FLAG`, and `--clear-FLAG`.
Tags and repos also accept the singular `--tag` and `--repo` forms.

- `depends_on`: `--depends-on`, with no singular form.
- `tags`: `--tags`.
- `repos`: `--repos`.
- `acceptance_criteria`: `--acceptance-criteria`, with no singular form.

For each field the order is clear, remove, then add, so `--clear-FLAG` with `--add-FLAG` replaces the list.
Add skips an item already present, and the added items keep the order given.
Remove and clear delete the key when the list is left empty.

### File Entries

Traces To: R-TODOS-052, R-TODOS-053

A task's `files` list holds entries with `path` and `op`, and optionally `renamed_to` and `reason`.
`add` takes `--files PATH:OP ...`, and `update` takes `--add-file PATH:OP ...`, `--remove-file PATH ...`, and `--clear-files`.
The `PATH:OP` form splits at the last colon, so a path may hold colons, and `OP` is one of `create`, `read`, `update`, and `delete`.
`--file-op PATH=OP`, `--file-reason PATH=TEXT`, and `--file-renamed-to PATH=NEW` each repeat and each split at the first `=`; an empty value deletes `reason` and `renamed_to`, and an empty `OP` is an invalid operation.
The order is clear, remove, add, then modify; an add of a path already listed is `File entry for 'PATH' already exists`, and a modifier for an unlisted path is `No file entry for 'PATH'`.
An empty `files` list is deleted.
A flag value that is not `PATH:OP` is `Invalid file spec 'SPEC', expected 'path:op'`.

### Fleet Fields

Traces To: R-TODOS-054, R-TODOS-055, R-FLEET-028, R-FLEET-062

The fleet specification owns the meaning of `tags`, `repos`, and `lands_together`; see [Board Tag Handling](agent-fleet.md#board-tag-handling) and [Multi-Repo Fleets](agent-fleet.md#multi-repo-fleets).
This tool only stores them.
`repos` takes non-empty, unique strings by the schema.
`--lands-together` sets `lands_together: true` when it is not already true, and `--no-lands-together` deletes the key, so an absent key means false; the unset form on a task without the key changes nothing.
The schema check of [Loading and Validation](#loading-and-validation), on load and on write, is the tool's side of R-FLEET-062.

## Lane Assignment and Claims

Traces To: R-PEER-005, R-PEER-006, R-TODOS-036, R-TODOS-076

Fleet todos share one board, defaulting to `agents/_data/todos.yaml` under [Fleet Configuration and Agent File Layout](fleet-config.md#unchanged-paths).
An assignee may be a scalar agent name or lane name, for example `assignee: builder1` or `assignee: builders`.
The existing human and agent assignee mappings remain supported; an agent mapping's `agent_type` may likewise name one agent or a lane.
A lane and an agent cannot share a name, as [Lane Validation](fleet-config.md#lane-validation) defines.
Every peer sees lane-assigned tasks at kickoff; an individually assigned task is visible only to that agent.
Standalone task listing and human assignment keep their existing behavior.

A fleet `start` uses the shared reader's cwd identity and the existing file lock:

1. Load the current task while holding the task lock.
2. Confirm the caller is the named agent or a peer of the assigned lane.
3. Refuse an `in_progress` task whose `claimed_by` names another peer, naming that claimant and writing nothing.
4. Set `status: in_progress` and `claimed_by` to the caller's own agent name in the same locked write.
5. Permit the same claimant to start again, including after compaction.

An individually assigned task is claimed the same way; only its assigned agent can start it, so the competing-peer case cannot occur.
The same checks apply when `update --status in_progress` starts the task.
The captain dispatching the lane releases a claim by setting the task to `pending`, which clears `claimed_by` in the same locked write.
Use that rule after a peer dies or is replaced; peers do not steal claims based on pane state.
Dry runs perform the same checks without writing, as [Dry Run](#dry-run) defines.
The task schema and functional tests cover scalar assignees, `claimed_by`, concurrent starts, same-peer retries, and captain release.

## Listing and Showing

Traces To: R-TODOS-057, R-TODOS-058, R-TODOS-059, R-TODOS-060, R-TODOS-061, R-TODOS-062, R-TODOS-063, R-TODOS-064, R-TODOS-065, R-TODOS-066, R-TODOS-067, R-TODOS-068, R-TODOS-069, R-TODOS-070

`list [KIND]` collects tasks with `_collect_tasks`, walking the tree top-down.

A task is in scope when its status equals `--status`, or, without `--status`, when it is `pending`, `in_progress`, or `blocked`.
A task matches when it is in scope and every filter given holds: the kind is `all` or equals the assignee kind, the priority equals `--priority`, `--tag` is an item of its `tags`, and `--repo` is an item of its `repos`.
Subtasks are visited when a status filter is given, whatever their parent's status, or when the parent is in scope, so without `--status` the subtasks of a done or cancelled task are skipped.
A match is printed flat, with no nesting.

The order is priority from critical to low, with an unknown value counted as medium, then `created` from oldest, with a missing or unreadable time last, then ID.
Times are read from the forms `YYYY-MM-DDTHH:MM:SSZ`, ISO 8601 with a numeric offset, `YYYY-MM-DD HH:MM:SS`, and `YYYY-MM-DD`, and a time with no offset is taken as UTC.

The output is a heading line, `Open todos (FILTERS):` or, with `--status`, `Todos (FILTERS):`, where `FILTERS` is `assignee=KIND` followed by each other filter given as `name=value`; then a blank line; then each task as two lines and a blank line.
The first line is a marker, the priority padded to 8 characters in brackets, the status padded to 12, the ID padded to 20, and the assignee in parentheses; the second is the title indented two spaces.
The marker is a warning sign for `blocked`, a check mark for `done`, a cross for `cancelled`, and a circle for the rest.
The assignee shows as `human:NAME`, `human` with no name, `agent:TYPE`, or `unassigned`; a fleet scalar assignee is shown by its name.
A task with a `blocked_reason` has a `BLOCKED:` line under its title.
No match prints `No open todos found (FILTERS)` or `No todos found (FILTERS)` with exit code 0.

`show ID` prints the task in the first-line form, then each field that is set, in this order, each line indented two spaces past the task.
The fields are `Description`, `BLOCKED`, `Depends on`, `Acceptance criteria` as a dashed list, `Tags`, `Repos`, `Lands together: Yes`, `Due`, `Requires human review: Yes`, `Created`, `Completed`, and `Files` as a dashed list of `path (op) -> renamed_to: reason`.
Each subtask follows after a blank line, indented one level deeper than its parent, with the same layout, to any depth.
A task with no `title`, or with a `tags` or `repos` value that is not a list of strings, fails the schema check of [Loading and Validation](#loading-and-validation), so `list` and `show` refuse the file with exit code 1.

## Meta

Traces To: R-TODOS-071, R-TODOS-072

With `--show` it prints `Meta:` and one `KEY: VALUE` line per key, or `No meta section`, and ignores any other flag.
Otherwise `--title` and `--created` go through `set_or_clear`; when either changes the file, `meta` creates `meta` if needed, sets `updated`, writes, and prints `Updated meta: CHANGES`.
With no change it prints `No action specified. Use --show, --title, or --created` and exits with code 0, without writing.
`--created` takes any time that [Timestamps](cli-tolerance.md#timestamps) accepts and stores the canonical form.

## Dry Run

Traces To: R-TODOS-073, R-TODOS-074, R-TODOS-075

`--dry-run` exists on `add`, `update`, `done`, `start`, `remove`, `move`, and `clean`; `init`, `list`, `show`, and `meta` have none.
A dry run loads the repaired data, runs the same checks as the real command, makes the change in memory, and runs `check_data` on the result, but does not call `write_data`.
It therefore fails as the real command does for an unknown task, a missing parent, a refused move, a refused remove, an invalid field value, and a result that fails the check of a write, with that error, exit code 1, and no `Dry run:` line.
Its repair step reports `Note: would repair` and writes nothing, as [Repair Procedure](file-repair.md#repair-procedure) orders.
The lock is still taken.

The `Dry run:` lines are these.

- `add`: `Dry run: would add task 'ID' at root level`, or `as subtask of PARENT`.
- `update`, `done`, `start`: `Dry run: would update task 'ID': CHANGES`.
- `remove`: `Dry run: would remove task 'ID'`, with `and N subtask(s)` when it has any.
- `move`: `Dry run: would move task 'ID' to root level`, or `to be subtask of 'PARENT'`.
- `clean`: the lines of [Removing and Cleaning](#removing-and-cleaning), then its closing `Dry run:` line.

A dry run of an `add` that the retried-add match answers prints the match, not a `Dry run:` line.

## Output

Traces To: R-TODOS-004, R-TODOS-007, R-TODOS-008, R-TODOS-079

Output goes to standard output and errors and `Note:` lines to standard error.
The success lines are these.

- `init`: `Created PATH`, after writing `meta` with the optional title and `created` and `updated` set to the same time, and an empty `todos` list; an existing path is `Error: PATH already exists`, exit code 1, with the check made under the lock.
- `add`: the YAML mapping of [IDs](#ids).
- `update`, `done`, `start`: `Updated task 'ID': CHANGES`, where `CHANGES` are the descriptions of [Updating Fields](#updating-fields) joined by commas, such as `status=done, completed=now`.
- `remove`: `Removed task 'ID'`, with `and N subtask(s)` when it had any.
- `move`: `Moved task 'ID' to root level` or `to subtask of PARENT`.
- `clean`: the lines of [Removing and Cleaning](#removing-and-cleaning).
- `meta`: as [Meta](#meta) describes.

## Exit Codes

Traces To: R-TODOS-003, R-TODOS-004, R-TODOS-005, R-TODOS-006

- 0: the command did what was asked, or found nothing to do, including a no-op `move`, an `update` with no change, a `clean` with nothing to remove, a `meta` with no action, a retried `add`, and an empty `list`.
- 1: every error a handler or `main` reports, including a missing file, a structure error, a validation failure, a lock failure, a repair error, and the argument errors of step 2 of [Command Flow](#command-flow).
- 2: a rejection by the argument parser, as the parser's own `error` reports it.

## Tests

Traces To: R-TODOS-001

Offline unit tests in `.ci_scripts/` check the tool: `test_todos.py`, `test_todos_advanced.py`, `test_todos_coverage.py`, `test_todos_fields.py`, `test_todos_fleet_fields.py`, `test_todos_integrity.py`, and `test_todos_retry.py`.
`smoke_todos.sh`, run by `just smoke-todos`, runs every command and flag end to end against a fresh file, then validates the result against the schema and checks that no empty list is left.

## Known Limits

Traces To: R-TODOS-002, R-TODOS-009

These behaviors are current and not yet changed.

- A task with no `id` is valid by the schema, but every command that names a task finds it by `id`, so no command can name it; only `list`, `clean`, and a command that reads the whole file reach it.
- The default file is `todos.yaml` in the current directory, while [`SKILL.md`](../../skills/task-management/SKILL.md) suggests `.agents/todos.yaml` or `.claude/todos.yaml`, so a command run without `--file` or `$TODOS_FILE` in the repository root does not find a file kept where the skill suggests.
- A `tags: null` is read as no tags and is dropped, without a note, by the next write of any command.

# Board Rules

Derived from docs/specs/task-management.md, which stays the source of truth.

## Task Fields

- `assets/todos-schema.json` defines every field and allowed value.
- `status` is `pending`, `in_progress`, `blocked`, `done`, or `cancelled`, in any case; it defaults to `pending`.
- `priority` is `low`, `medium`, `high`, or `critical`; it defaults to `medium`.
- `due` is a `YYYY-MM-DD` date.
- A task with no assignee is unassigned.
- List fields are `depends_on`, `tags`, `repos`, and `acceptance_criteria`.
  `add` takes `--tags` and the like; `update` takes `--add-FLAG`, `--remove-FLAG`, and `--clear-FLAG`.
  A command clears, then removes, then adds, so `--clear-tags` with `--add-tags` replaces the list.
- File entries use `--files PATH:OP` on `add`, and `--add-file`, `--remove-file`, `--clear-files` on `update`.
  `OP` is `create`, `read`, `update`, or `delete`.

## IDs

- A generated ID is the lowercase title with each run of other characters turned into one hyphen, cut to 30 characters; a clash adds `-1`, `-2`, and so on.
- `add --id ID` skips generation; an ID already in the file is an error.
- Repeating `add` without `--id` for an open task at the same parent with the same title returns that task with `created: false`.
- `update --new-id` renames a task and rewrites every `depends_on` that names it.

## Status Changes

- Setting `done` records `completed`; moving a task out of `done` removes it.
- `--blocked-reason` alone sets `blocked`; with another status it is an argument error.
  Leaving `blocked` removes the reason.

## Subtasks and Moving

- `add --parent ID` adds a subtask at any depth.
- `move TASK_ID --parent ID` or `--root` re-parents a task.
  Moving a task under itself or its own subtask is refused.
- `remove` refuses a task with subtasks unless `--recursive`.
  Removing a task drops its ID from every `depends_on`.
- `clean` removes done tasks, keeping a done task that still has open subtasks.

## Dependencies

- Each `depends_on` ID must exist and not be the task itself.
- A dependency loop is refused and named, for example `A -> B -> A`.
- A dependency on a task removed by hand is dropped on load, with a `Note:` line.

## Listing

- `list` shows `pending`, `in_progress`, and `blocked` tasks by default; `--status` selects another status and also reaches subtasks of closed parents.
- Filters are the kind (`all`, `human`, `agent`, `unassigned`), `--priority`, `--tag`, and `--repo`.
- Order is priority from critical to low, then oldest `created`, then ID.
- `show TASK_ID` prints every set field and the subtasks.

## Fleet Board

- A fleet board defaults to `agents/_data/todos.yaml`.
- An assignee may be an agent name or a lane name, such as `builder1` or `builders`.
  A lane and an agent cannot share a name.
- Every peer sees lane-assigned tasks at kickoff; an individually assigned task is visible only to its agent.
- `start` from your agent folder claims the task: you must be the named agent or a peer of the lane.
  It is refused when another peer holds an `in_progress` claim (`claimed_by`), and the same claimant may start again.
  `update --status in_progress` follows the same checks.
- A captain releases a dead or replaced peer's claim by setting the task to `pending`, which clears `claimed_by`.
  Peers never take claims from each other.
- The CLI only stores `tags`, `repos`, and `--lands-together`; the fleet gives them meaning.

## Writes and Exit Codes

- Every change goes through `todos.py`, under a lock that waits up to 30 seconds.
  A failed check writes nothing.
- A hand-edited file is repaired on the next explicit change, with a `Note:` line; read-only commands show the repaired view without rewriting the file.
- `--dry-run` runs the same checks without writing.
- Exit 0: done or nothing to do, including a no-op `move`, an `update` with no change, a repeated `add`, and an empty `list`.
- Exit 1: any error the tool reports, such as a missing file, validation failure, or lock failure.
- Exit 2: the argument parser rejected the command.

# Board Rules

## Task Fields

- `assets/todos-schema.json` defines every field and allowed value.
- `status` is `pending`, `in_progress`, `blocked`, `done`, or `cancelled`, in any case; it defaults to `pending`.
- `priority` is `low`, `medium`, `high`, or `critical`; it defaults to `medium`.
- `due` is a `YYYY-MM-DD` date.
- A task with no assignee is unassigned.
- List fields are `depends_on`, `tags`, `repos`, and `acceptance_criteria`; an `update` clears, then removes, then adds, so `--clear-tags` with `--add-tags` replaces the list.

## Status Changes

- Setting `done` records `completed`; moving a task out of `done` removes it.
- `--blocked-reason` alone sets `blocked`; with another status it is an argument error.
  Leaving `blocked` removes the reason.
- `--append-description` and `--prepend-description` add text with a blank line between, and cannot be combined with `--description`.

## Dependencies

- Each `depends_on` ID must exist and not be the task itself.
- A dependency loop is refused and named, for example `A -> B -> A`.
- A dependency on a task removed by hand is dropped on load, with a `Note:` line.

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

## Writes

- Every change goes through `todos.py`, under a lock that waits up to 30 seconds.
  A failed check writes nothing.
- A hand-edited file is repaired on the next explicit change, with a `Note:` line; read-only commands show the repaired view without rewriting the file.

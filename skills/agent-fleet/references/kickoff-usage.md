# Kickoff Script Usage

Run the kickoff script at the start of every task and after any compaction, long idle period, or approval dialog, instead of trusting memory.
It prints the agent's current state from live sources as YAML, with one top-level key per section.

## Invocation

From an agent home directory, or any subdirectory of it:

```bash
python3 ~/.agents/skills/agent-fleet/scripts/kickoff.py
```

Identity comes only from the agent folder, standalone or inside a lane.
There is no `--as` option or identity synonym.
Outside every agent folder, kickoff fails and lists the known agents.
Work-root discovery and whole-file configuration selection follow [Discovery and Precedence](fleet-layout-rules.md#discovery-and-precedence).
The default paths below use `agents/`; a peer's home and inbox include `+<lane>/` before its name.

The captain, which gets the `evergreen` block, is the agent named by `--captain-name`; without it, when a fleet is named with `--fleet`, `FLEET_MONITOR_FLEET`, or the `fleet` key of the configuration in use and one of that fleet's captains has this work root as its `work_area`, it is that captain, and otherwise it is `captain`.
With no captain configured, the policy resolves the admiral as acting captain.
The same fleet policy also gives the board path, its `work.todos`, in place of the default `{root}/_data/todos.yaml` (`agents/_data/todos.yaml` in the default layout).

## Output Keys

Rules are block scalars, and "read the file" pointers are path values.

- `kickoff`: your name, the date and time, the work root, and your instruction paths in order.
  Skip missing files and read the rest in that order; the most specific wins.
- `liveness`: `herdr agent list`, the only authoritative source for who is running; never trust cached status files.
  Outside herdr it shows "(not inside herdr - skipped)".
- `todos`: your and your lane's open items from the board, each with the repositories it touches (`repos`) and `lands_together: true` when several must land together.
  An item is yours when its assignee names you or your lane: a human by `name`, an agent by `agent_type`.
  So assign a fleet agent's task with `kind: agent` and `agent_type: <agent name>`, such as `implementer`, not the agent's kind such as `claude`.
  Start a fleet task with `start` before working; a competing peer is refused.
  The captain releases a dead peer's claim by setting the task to `pending`.
- `inbox`: unread briefs in your `_inbox/`; read them with `agent_mail.py drain`.
- `rules`: one block scalar per standing rule: `sources_of_truth`, `submitted_only`, `safe_send_gate`, `persistence`, `commit_style`, `gates`, `todo_hygiene`, and `task_start_ritual`.
  Follow them over memory; no status mirror such as a `fleet.yaml` exists, because a second copy of state is a stale copy.
- `repos`: per declared repository under `repos/<name>/`, a git status summary, collision checks, and branch and worktree counts; run the full check when a summary shows a problem.
- `evergreen`, for the captain only: the mechanical wake procedure (see [Captain Wake Procedure](../SKILL.md#captain-wake-procedure)), a pointer to the pool tasks, and the raw-herdr audit, with each hit's `path:line` and reason under `audit.unexplained` or `audit.documented_exceptions`.
- `skills_checkout`: the skills checkout, the branch it follows, the sync answer recorded at setup, and how many commits it is behind as last fetched; with the `kickoff` answer the captain's kickoff syncs first as the scheduled `skills_sync.py pull --install` does, installing only when the pull moved the checkout, and a sync that is refused or fails shows why under `pull`; `scripts/skills_sync.py --help` lists the pull and scheduling commands.
- `done`: the next step, which is to work the highest-priority open item.

Act on alarms before starting new work: agents blocked or of unknown status, unclear todo items, old unread reports, conflicts or unexpected changes in a repository, and, for the captain, an empty board while the fleet is idle.

## Missing Fleet Decision Log

When the work root has no fleet decision log at `agents/_data/decisions.yaml`, kickoff adds a `decision_log` key before `done` that names the missing file and the command that creates it, run from the work root:

```yaml
decision_log:
  missing: agents/_data/decisions.yaml
  fix: "run from the work root: python3 ~/.agents/skills/decision-log/scripts/decision_log.py init --fleet"
```

## Environment Variables

- `AGENT_WORK_ROOT`: the project work root containing the agent root (default `agents/`); it takes precedence over inference.
- `AGENT_FLEET_CONFIG`: the path of the project `fleet-config.yaml`, overridden by `--config`.
- `HERDR_ENV`: `1` inside herdr.

## Error Handling

The script fails with `Error: <message>` lines, not tracebacks:

- Outside a known agent folder: kickoff fails with a list of known agents; run it from your own folder.
- No work root: neither `AGENT_WORK_ROOT` nor upward discovery found the configured agent root; the error names both.
- `Error: todo board unreadable: <path> does not exist` or `Error: todo board unparsable: <reason>`: the board is missing or invalid.
- `Error: herdr agent list failed: <reason>`: herdr not available or command error.
- `Error: fleet policy unusable, using the defaults: <reason>`: a fleet is named but its policy is missing or invalid; the captain name and board path fall back to their defaults.

A section that cannot be read shows an `error` key; the script prints every other section, then the `Error:` lines, and exits 1.

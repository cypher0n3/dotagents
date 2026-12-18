# Kickoff Script Usage

## Overview

Run the kickoff script at the start of every task and after any compaction, instead of trusting memory.
It prints the agent's current state from live authoritative sources.

Location: `skills/agent-fleet/scripts/kickoff.py`, a thin entry point with its logic in the `agent_fleet_lib/` package, matching the herdr skill's `herdr_send.py` and `herdr_lib/` layout.
There is one installed copy, no per-project copy, and no `PYTHONPATH` setup.

The script uses only the Python standard library.
It prints YAML, produced with `skills/_lib/yaml_lite/`, with one top-level key per section.

## Invocation

From an agent home directory:

```bash
python3 ~/.agents/skills/agent-fleet/scripts/kickoff.py
```

From any directory with explicit name:

```bash
python3 ~/.agents/skills/agent-fleet/scripts/kickoff.py --as <agent-name>
```

The script infers identity from the launch cwd by matching the directory of the configured agents file (by default `agent_files/<name>/`) in reverse, case-insensitively, or uses `--as`, which accepts any case.
It resolves the work root in this order: `AGENT_WORK_ROOT` when set, else the first directory found by walking up from cwd that holds `fleet-config.yaml` or `agent_files/fleet-config.yaml`, else the nearest `agent_files/`, else an error naming both.
The walk-up works from agent homes and from inside `repos/<name>/` checkouts; nested work roots are not supported.
`--config <path>` or `AGENT_FLEET_CONFIG` names the project configuration file, and the user-wide `${XDG_CONFIG_HOME:-~/.config}/agent-fleet/fleet-config.yaml` is the base layer under it.
When the work root holds the legacy `agent-kinds.yaml` instead, kickoff reads it and prints a deprecation warning under a `warnings` key; with both files it exits with an error.
The `agent_files/...` paths in the sample output are the default layout.

The lead, which gets the `evergreen` block, is the agent named by `--lead-name`; without it, when a fleet is named with `--fleet` or `FLEET_MONITOR_FLEET` and one of that fleet's leads has this work root as its `work_area`, it is that lead, and otherwise it is `lead`.
The same fleet policy also gives the board path, its `work.todos`, in place of the default `{root}/_todos/todos.yaml` (`agent_files/_todos/todos.yaml` in the default layout).

## Output Sections

The script prints 7 top-level keys; the lead also gets `evergreen`, configuration warnings add `warnings`, and a missing fleet decision log adds `decision_log`.
Rules are block scalars, and "read the file" pointers are path values.

### Section 1: Identity

The agent's name, the date and time, how identity was inferred (launch cwd or `--as`), the work root, and the agent's own `AGENTS.md`.

Example output:

```yaml
kickoff:
  agent: implementer
  when: 2026-11-26 09:30
  identity_from: cwd
  work_root: /path/to/project
  home_agents_md: agent_files/implementer/AGENTS.md
```

### Section 2: Fleet Liveness

Live liveness from `herdr agent list` is the only authoritative source for who is running.
Never trust cached status files.
The [Example Full Output](#example-full-output) shows the section.

### Sources of Truth

The `rules` key (section 5) also carries a reminder of where each concern lives:

- Liveness / who-is-running: `herdr agent list` (liveness key above)
- Work: mine, queued, blocked: todo board (todos key) including pool tasks marked as evergreen units
- Standing rules: work-area AGENTS.md and your home AGENTS.md
- Dispatch mechanics: `lead/dispatch-protocol.md` under the agent root
- No `fleet.yaml` or other status mirror exists: a second copy of state is a stale copy.

### Section 3: Todo Items

The agent's open items from `agent_files/_todos/todos.yaml`, the work source.
Each item names the repositories it touches (`repos`), and a multi-repo item shows its lands-together marker (`lands_together: true`).
An item is the agent's when its assignee names the agent: a human assignee by its `name`, and an agent assignee by its `agent_type`, which the board schema gives agents in place of a name.
So assign a fleet agent's task with `kind: agent` and `agent_type: <agent name>`, such as `agent_type: implementer`, not the agent's kind such as `claude`.

For the lead, an empty board while the fleet is idle is an alarm: mine the board, including the pool tasks.

### Section 4: Inbox

Unread briefs in `agent_files/_inbox/<name>/`; move drained items to its `read/` subdirectory.

### Section 5: Standing Rules

The `rules` key holds one block scalar per rule that burned the fleet:

- `sources_of_truth`: where each concern lives, as listed above.
- `submitted_only`: every message lands submitted, through the wrapper's submitting send for the target kind.
- `safe_send_gate`: follow [Safe-Send Integration](../../../docs/specs/agent-fleet.md#safe-send-integration).
- `persistence`: durable artifacts land in their final location incrementally, never staged in scratch.
- `commit_style`: imperative one-sentence subject, explicit pathspec (never `git add -A`), no trailers.
- `gates`: run the narrowest gate covering the touched file types before every commit.
- `todo_hygiene`: update the board with the todos.py CLI at pickup and at completion.
- `task_start_ritual`: this script replaces memory; re-read your own `AGENTS.md` if compaction dropped it.

### Section 6: Repo In-Flight

In-flight work per declared repository under `repos/<name>/`, to avoid collisions.
For each repository the script reports a git status summary, collision checks, and branch and worktree hygiene counts, summarized to stay short, with a pointer to run the full check when a summary shows a problem.

### Section 7: Lead-Only Evergreen Block

For the lead agent only, the mechanical wake procedure:

1. Mine the board, markers, blocked items and pool tasks included, FIRST.
2. Dispatch ungated work within backend limits this wake; give the top pool unit to any eligible idle agent.
3. Ledger each remaining item with a specific existing blocker (a decision-log letter, or a named artifact); an unnamable blocker means dispatch now.
   Check a letter with `decision-log check --fleet <letter>`: exit 0 is open, 3 resolved, 4 missing, and 1 an error, and only 3 and 4 mark a blocker stale.
4. Too few agents running (fewer than `gates.min_other_agents_working`, default 1) plus zero dispatch this wake, unless the fleet is full: write `ALARM: under-dispatch` in the ledger.
5. Resource caps, such as model concurrency, get explicit GO-pings, never silent holds.
6. Every operator answer landing triggers a scan for blockers it made stale.
7. No idleness: the [No-Idle Protocol](../../../docs/specs/agent-fleet.md#no-idle-protocol) rule.

The pool is the set of board tasks tagged `pool`, not a file; keep at least `evergreen.min_units` unstarted (default 3).
The block carries a pointer to those tasks, for example the task-management listing filtered by the `pool` tag.
It also carries the raw-herdr audit: greps across agent homes for `herdr agent prompt`, `send-text`, and `herdr pane run` outside the wrapper and the documented launch commands, classified under `audit.unexplained` and `audit.documented_exceptions`, with each hit retaining its `path:line` and reason.

### Missing Fleet Decision Log

When the work root has no fleet decision log at `agent_files/lead/decisions.yaml`, kickoff adds a `decision_log` key before `done` that names the missing file and the command that creates it, run from the work root:

```yaml
decision_log:
  missing: agent_files/lead/decisions.yaml
  fix: "run from the work root: python3 ~/.agents/skills/decision-log/scripts/decision_log.py init --fleet"
```

## When to Run

Run the kickoff script:

- At the start of every new task.
- After any context compaction.
- After a long idle period.
- When returning from approval dialogs.
- When unsure of current state.

Never trust memory for standing rules or current state; the script replaces it with live truth.

## Environment Variables

- `AGENT_WORK_ROOT`: the project work root containing the agent root (default `agent_files/`); it takes precedence over inference.
- `AGENT_FLEET_CONFIG`: the path of the project `fleet-config.yaml`, overridden by `--config`.
- `HERDR_ENV`: `1` inside herdr; without it the liveness section shows "(not inside herdr - skipped)".

## Error Handling

The script fails with `Error: <message>` lines, not tracebacks:

- `kickoff.py: error: the following arguments are required: --as`: not in an agent home and no `--as` flag; this usage error exits 1.
- `Error: no work root: AGENT_WORK_ROOT is not set and no fleet-config.yaml or agent_files/ found above <cwd>`: neither resolution step succeeded; the root directory named is the configured one.
- `Error: todo board unreadable: <path> does not exist` or `Error: todo board unparsable: <reason>`: the board is missing or invalid.
- `Error: herdr agent list failed: <reason>`: herdr not available or command error.
- `Error: fleet policy unusable, using the defaults: <reason>`: a fleet is named but its policy is missing or invalid; the lead name and board path fall back to their defaults.

A section that cannot be read shows an `error` key; the script prints every other section, then the `Error:` lines, and exits 1.

## Integration With Agent Workflow

Typical agent task flow:

1. Wake (from operator, lead, or daemon).
2. Run kickoff script to load state.
3. Read assigned task from todo board (todos key) or inbox (inbox key).
4. Update todo status to `in_progress` via todos.py CLI.
5. Work on task.
6. Run narrow test gate for changed files.
7. Commit with clear message.
8. Prepare the completion report with artifact paths and evidence.
9. Update todo status to `done` via todos.py CLI.
10. Send the report under Safe-Send Integration.

Kickoff is step 2, so the agent never relies on memory.

## Kickoff Output Interpretation

Good state indicators:

- Fleet liveness shows expected agents running.
- Your todo items are clear and actionable.
- Inbox is empty or has only recent reports.
- Repo status is clean or shows only your own in-progress work, in every declared repository.

Alarm indicators:

- Fleet liveness shows agents blocked or unknown status.
- Your todo items are ambiguous or lack context.
- Inbox has old unread reports.
- Repo status shows conflicts or unexpected changes.
- (Lead only) Empty board while fleet is idle.

Act on alarms before starting new work.

## Example Full Output

Tests can parse this output and check that every section key is present.

```yaml
kickoff:
  agent: implementer
  when: 2026-11-26 09:30
  identity_from: cwd
  work_root: /path/to/project
  home_agents_md: agent_files/implementer/AGENTS.md
liveness:
  source: herdr agent list (authoritative, live)
  agents:
    - pane: "w1:p1"
      state: idle
      name: lead
    - pane: "w1:p2"
      state: working
      name: implementer
      you: true
    - pane: "w1:p3"
      state: done
      name: reviewer
todos:
  source: agent_files/_todos/todos.yaml
  open: 1
  mine: 3
  items:
    - status: in_progress
      id: TASK-002
      title: Fix login validation bug
inbox:
  path: agent_files/_inbox/implementer/
  convention: move drained items to agent_files/_inbox/implementer/read/
  unread: []
rules:
  sources_of_truth: |
    Liveness: herdr agent list (liveness key). Work: the todo board (todos key), pool tasks included.
    Standing rules: the work-area AGENTS.md and your home AGENTS.md.
    Dispatch mechanics: lead/dispatch-protocol.md under the agent root.
    No fleet.yaml or other status mirror exists: a second copy of state is a stale copy.
  submitted_only: |
    Every message lands submitted, through the wrapper's submitting send for the target kind.
  safe_send_gate: |
    Follow ~/.agents/docs/specs/agent-fleet.md#safe-send-integration for routing, content placement, headers, delivery outcomes, and documented exceptions.
  persistence: |
    Durable artifacts land in their final location incrementally; never stage them in scratch.
  commit_style: |
    Imperative one-sentence subject, explicit pathspec (never git add -A), no trailers.
  gates: |
    Run the narrowest gate covering the touched file types before every commit.
  todo_hygiene: |
    Update agent_files/_todos/todos.yaml with python3 ~/.agents/skills/task-management/scripts/todos.py at pickup and at completion.
  task_start_ritual: |
    THIS SCRIPT replaces memory. Re-read your own AGENTS.md if compaction dropped it:
    agent_files/implementer/AGENTS.md
repos:
  - name: app
    path: repos/app
    branches: 4
    worktrees: 2
    status:
      - " M src/auth/login.py"
      - " M tests/test_login.py"
    collisions: none
  - name: meta
    path: repos/meta
    branches: 2
    worktrees: 1
    status: clean
    collisions: none
done: work the highest-priority open item; update the board at pickup.
```

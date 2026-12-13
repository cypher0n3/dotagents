# Kickoff Script Usage

## Overview

The kickoff script is run at the START of every task and after any compaction instead of trusting memory.
It prints the agent's current state from live authoritative sources.

Location: `skills/agent-fleet/scripts/kickoff.py`, a thin entry point with its logic in the `agent_fleet_lib/` package (Q4), matching the herdr skill's `herdr_send.py` and `herdr_lib/` layout.
There is one installed copy and no per-project copy, and no `PYTHONPATH` setup is needed.

The script is Python with the standard library only.
It prints YAML (Q11), produced with the in-repository YAML library at `skills/_lib/yaml_lite/` (Q7a), with one top-level key per section.

## Invocation

From an agent home directory:

```bash
python3 ~/.agents/skills/agent-fleet/scripts/kickoff.py
```

From any directory with explicit name:

```bash
python3 ~/.agents/skills/agent-fleet/scripts/kickoff.py --as <agent-name>
```

The script infers identity from launch cwd by matching the directory of the configured agents file (by default `agent_files/<name>/`) in reverse, case-insensitively, or uses the `--as` flag, which accepts any case.
The script resolves the work root in this order (Q14): the `AGENT_WORK_ROOT` environment variable when set, otherwise the first directory found by walking up from cwd that holds `fleet-config.yaml` or `agent_files/fleet-config.yaml`, or with no such file the nearest `agent_files/`, otherwise an error naming both.
`--config <path>` or `AGENT_FLEET_CONFIG` names the project configuration file, and the user-wide `${XDG_CONFIG_HOME:-~/.config}/agent-fleet/fleet-config.yaml` is the base layer under it.
When the work root holds the legacy `agent-kinds.yaml` instead, kickoff reads it and prints a deprecation warning under a `warnings` key; with both files it exits with an error.
The `agent_files/...` paths in the sample output below are the default layout.
The walk-up works from agent homes and from inside `repos/<name>/` checkouts.
Nested work roots are not supported.

The lead, which gets the `evergreen` block, is the agent named by `--lead-name`; without it, when a fleet is named with `--fleet` or `LEADER_WAKE_FLEET` and one of that fleet's leads has this work root as its `work_area`, it is that lead, and otherwise it is `lead`.
The same fleet policy also gives the board path, its `work.todos`, in place of the default `{root}/_todos/todos.yaml` (`agent_files/_todos/todos.yaml` in the default layout).

## Output Sections

The script prints 7 top-level keys (lead agents get an 8th, and a missing fleet decision log adds a `decision_log` key).
Rules are block scalars, and "read the file" pointers are path values.

### Section 1: Identity

The agent's name, the date and time, and how identity was inferred (launch cwd or `--as`).

Example output:

```yaml
kickoff:
  agent: implementer
  when: 2026-11-26 09:30
  identity_from: cwd
  work_root: /path/to/project
```

### Section 2: Fleet Liveness

Live liveness from `herdr agent list`.
This is the ONLY authoritative source for who is running.
Never trust cached status files.

Example output:

```yaml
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
    - pane: "w1:p4"
      state: blocked
      name: tester
```

### Sources of Truth

The `rules` key (section 5) also carries a reminder of where each concern lives:

- Liveness / who-is-running: `herdr agent list` (liveness key above)
- Work: mine, queued, blocked: todo board (todos key) including pool tasks marked as evergreen units
- Standing rules: work-area AGENTS.md and your home AGENTS.md
- Dispatch mechanics: `agent_files/lead/dispatch-protocol.md`

No fleet.yaml status or queue mirrors exist.
A second copy of state is a stale copy.

### Section 3: Todo Items

The agent's open items from `agent_files/_todos/todos.yaml`.
This is THE work source.
Each item names the repositories it touches (`repos`), and a multi-repo item shows its lands-together marker (`lands_together: true`).
An item is the agent's when its assignee names the agent: a human assignee by its `name`, and an agent assignee by its `agent_type`, which the board schema gives agents in place of a name.
So assign a fleet agent's task with `kind: agent` and `agent_type: <agent name>`, such as `agent_type: implementer`, not the agent's kind such as `claude`.

Example output:

```yaml
todos:
  source: agent_files/_todos/todos.yaml
  open: 2
  mine: 5
  items:
    - status: pending
      id: TASK-001
      title: Implement user authentication
    - status: in_progress
      id: TASK-002
      title: Fix login validation bug
```

For the lead, an empty board while fleet is idle is an alarm: mine the board, including the pool tasks.

### Section 4: Inbox

Unread briefs in `agent_files/_inbox/<name>/`.
Convention: move drained items to `read/` subdirectory.

Example output:

```yaml
inbox:
  path: agent_files/_inbox/implementer/
  unread:
    - 2026-11-26-lead-task-003.md
    - 2026-11-26-reviewer-review-complete.md
  convention: move drained items to _inbox/implementer/read/
```

### Section 5: Standing Rules

Summary of rules that burned the fleet:

- SUBMITTED ONLY: every message must land submitted (Enter pressed).
  `herdr agent prompt` does this automatically.
  Unsubmitted text blocks tooling.
- SAFE-SEND GATE: never raw `herdr agent prompt` or `send-text`.
  Use `python3 ~/.agents/skills/herdr/scripts/herdr_send.py prompt <target> --text "<one line>" --from-role <role>`.
  On busy (rc=10), write to `_inbox/<target>/` and retry the ping with `--wait`.
  Reports are FILES, never pane text.
- TODO HYGIENE: update `agent_files/_todos/todos.yaml` via the todos.py CLI at pickup AND completion.
  Stale board causes missed wakes and false alarms.
- PERSISTENCE: `/tmp` is RAM scratch.
  Durable artifacts land in their final location incrementally.
  The file is the source of truth, not context.
- COMMIT STYLE: imperative one-sentence subject, explicit pathspec (never `git add -A`), no trailers.
- GATES: narrowest gate covering touched file types before every commit.
  Full CI only at workstream end.
- TASK-START RITUAL: THIS SCRIPT replaces memory.
  Re-read your own AGENTS.md if compaction dropped it: `agent_files/<name>/AGENTS.md`.

### Section 6: Repo In-Flight

In-flight work per declared repository under `repos/<name>/`, to avoid collisions.
For each repository the script reports a git status summary, collision checks, and branch and worktree hygiene counts.
The output is summarized to keep it short, with a pointer to run the full check in a repository when its summary shows a problem.

Example output:

```yaml
repos:
  - name: app
    path: repos/app
    status:
      - " M src/auth/login.py"
      - " M tests/test_login.py"
      - "A  docs/auth-spec.md"
    collisions: none
    branches: 4
    worktrees: 2
  - name: meta
    path: repos/meta
    status: clean
    collisions: none
    branches: 2
    worktrees: 1
```

### Section 7: Lead-Only Evergreen Block

For the lead agent only, the mechanical wake procedure:

1. Mine the todo board, markers, and evergreen pool tasks FIRST.
2. Dispatch ungated work this wake; fewer than `gates.min_other_agents_working` (default 3) agents running plus zero dispatch = alarm.
3. Ledger each item's specific existing blocker (an operator letter that exists in the decision log, or a named artifact); unnamable blocker = dispatch, not blocked.
   Check a letter with `decision-log check --fleet <letter>`: exit 0 is open, 3 resolved, 4 missing, and 1 an error, and only 3 and 4 mark a blocker stale.
4. Caps (model concurrency) lead to explicit GO-pings, never silent holds.
5. Every owner answer landing leads to re-scan for items whose only blocker was that answer; blockers go stale.

The pool is the set of board tasks tagged `pool`, not a file (Q10); keep at least `evergreen.min_units` unstarted (default 3).
The block carries a pointer to those tasks, for example the task-management listing filtered by the `pool` tag.
It also carries the raw-herdr audit: greps across agent homes for `herdr agent prompt`, `send-text`, and `herdr pane run` outside the wrapper and the documented launch commands, printed as `path:line` hits under an `audit` key; an empty list means pass.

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

Do NOT trust memory for standing rules or current state.
The script replaces memory with live truth.

## Environment Variables

`AGENT_WORK_ROOT`: Project work root containing the agent root (default `agent_files/`).
When set, it takes precedence over inference.
If not set, the script walks up from cwd to find `fleet-config.yaml` or `agent_files/`.

`AGENT_FLEET_CONFIG`: Path of the project `fleet-config.yaml`, overridden by `--config`.
If both fail, the script exits with an error naming both.

`HERDR_ENV`: Set to `1` when inside herdr.
If not set, the liveness section shows "(not inside herdr - skipped)".

## Error Handling

The script fails with `Error: <message>` lines, not tracebacks:

- `Error: cannot infer agent name from cwd; pass --as <name>`: not in an agent home and no `--as` flag.
- `Error: no work root: AGENT_WORK_ROOT is not set and no fleet-config.yaml or agent_files/ found above <cwd>`: neither resolution step succeeded; the root directory named is the configured one.
- `Error: todo board unreadable: <reason>`: todos.yaml missing or invalid.
- `Error: herdr agent list failed`: herdr not available or command error.
- `Error: fleet policy unusable, using the defaults: <reason>`: a fleet is named but its policy is missing or invalid; the lead name and board path fall back to their defaults.

Errors are informational; the script prints what it can and skips what it cannot.

## Integration With Agent Workflow

Typical agent task flow:

1. Wake (from operator, lead, or daemon).
2. Run kickoff script to load state.
3. Read assigned task from todo board (todos key) or inbox (inbox key).
4. Update todo status to `in_progress` via todos.py CLI.
5. Work on task.
6. Run narrow test gate for changed files.
7. Commit with clear message.
8. Write completion report to lead's inbox.
9. Update todo status to `done` via todos.py CLI.
10. Send `REPORT:` ping to lead through safe-send gate.

The kickoff script is step 2: it loads the truth so the agent does not rely on memory.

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
  unread:
    - none
  convention: move drained items to _inbox/implementer/read/
rules:
  sources_of_truth: |
    liveness / who-is-running ... `herdr agent list` (liveness key above)
    work: mine, queued, blocked . todo board (todos key) incl. pool tasks
    standing rules ............. work-area AGENTS.md + your home AGENTS.md
    dispatch mechanics ......... agent_files/lead/dispatch-protocol.md
    (fleet.yaml status/queue mirrors are RETIRED: a second copy of state is a
     stale copy - herdr answers live state, the board answers work, nothing else.)
  submitted_only: |
    Every message to lead/peer must land submitted (herdr agent prompt, or
    send-keys enter after a paste). Unsubmitted text silently blocks leader-wake.
  safe_send_gate: |
    Never raw `herdr agent prompt/send-text/send-keys` to a pane you don't own.
    Use python3 ~/.agents/skills/herdr/scripts/herdr_send.py prompt <pane> --text "<one line>" --from-role <role>;
    rc=10 (owner typing) -> write to _inbox/<target>/ + retry the ping with
    --wait. Reports are FILES, never pane text.
  todo_hygiene: |
    Update agent_files/_todos/todos.yaml via the todos.py CLI at pickup AND
    completion (stale board = missed wakes / false alarms).
  persistence: |
    /tmp is RAM scratch. Durable artifacts land in their final location
    incrementally; the file is the source of truth, not your context.
  commit_style: |
    Imperative one-sentence subject, explicit pathspec (never git add -A), no trailers.
  gates: |
    Narrowest gate covering touched file types before every commit;
    full CI only at workstream end.
  task_start_ritual: |
    THIS SCRIPT replaces memory. Re-read your own AGENTS.md if compaction
    dropped it: agent_files/implementer/AGENTS.md
repos:
  - name: app
    path: repos/app
    status:
      - " M src/auth/login.py"
      - " M tests/test_login.py"
    collisions: none
    branches: 4
    worktrees: 2
  - name: meta
    path: repos/meta
    status: clean
    collisions: none
    branches: 2
    worktrees: 1
done: work the highest-priority open item; update the board at pickup.
```

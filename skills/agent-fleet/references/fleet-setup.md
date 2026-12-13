# Fleet Setup Guide

## Overview

This guide walks through setting up an agent fleet work area from scratch, including directory structure, configuration files, and agent launch.

## Prerequisites

- Herdr installed and running
- Python 3.12+ with venv support
- `skills/herdr`, `skills/task-management`, and `skills/agent-fleet` available
- One or more git repositories for the project, each checked out as a sibling worktree under `repos/<name>/`
- A single host: a fleet cannot span hosts, since herdr names and pane IDs are per server

## Step 1: Create Work Area

Choose a work root directory and create the fleet structure:

```bash
export FLEET_ROOT=/path/to/your/project
mkdir -p "$FLEET_ROOT"/{repos,agent_files/{lead,_todos,_inbox,_bin}}
```

The layout is:

- `repos/<name>/`: declared repository checkouts, each a sibling worktree and never nested inside another checkout (add one per repository)
- `agent_files/`: fleet coordination area
- `agent_files/lead/`: lead agent home and dispatch protocol
- `agent_files/_todos/`: shared task board
- `agent_files/_inbox/`: inbox directories per agent
- `agent_files/_bin/`: optional shared scripts
- `agent_files/fleet-config.yaml` (or `fleet-config.yaml` in the work root): optional fleet configuration, described below

The decision log is kept by the `decision-log` skill at `agent_files/lead/decisions.yaml`, as the [Decision Log](../../../docs/specs/decision-log.md#storage) specification defines.
The work root resolves from `AGENT_WORK_ROOT` when set, otherwise from the first directory above the working directory that holds `fleet-config.yaml` or `agent_files/fleet-config.yaml`, or with no such file from the nearest `agent_files/`, which also works from inside a `repos/<name>/` checkout.

The paths above are the built-in defaults.
`fleet-config.yaml` changes them:

```yaml
root: agent_files
layout:
  agents_file: "agents/{Name}/AGENTS.md"
  inbox: "agent_files/_inbox/{name}/"
kinds: {}
```

- `root`: the agent root, relative to the work root (default `agent_files`).
- `layout.agents_file`: where an agent's `AGENTS.md` lives, relative to the work root (default `{root}/{Name}/AGENTS.md`); the agent home is its directory.
- `layout.inbox`: an agent's inbox, relative to the work root (default `{root}/_inbox/{name}/`); `read/` stays a fixed subfolder.
- `kinds`: the agent-kinds map, merged key by key over `references/agent-kinds.yaml`.
- Placeholders are `{Name}` (the name as written, case-sensitive), `{name}` (lowercase), and `{root}`; any other placeholder is a configuration error.
- Folder lookups match case-insensitively, and two folders that differ only in case are a hard error naming both.
- `--config <path>` and `AGENT_FLEET_CONFIG` name the file directly, and `${XDG_CONFIG_HOME:-~/.config}/agent-fleet/fleet-config.yaml` is a user-wide base layer that the project file merges over key by key.
- The task board path is not part of the layout; it defaults to `{root}/_todos/todos.yaml`, and the policy's `work.todos` overrides it.
- A legacy `agent-kinds.yaml` still works with a deprecation warning; move its map into `kinds`, because a work root holding both files is an error.

The `mkdir` commands in this guide use the default layout, so adjust them to a configured one.

When the project has a meta repository, declare it as one of the checkouts; it records cross-repo landings with pinned SHAs.
A coordinator role above project leads owns shared resources and cross-host messaging; see `skills/agent-fleet/references/coordinator-interfaces.md` for its durable state formats and tool interfaces.

## Step 2: Seed Fleet-Wide `AGENTS.md`

Create `$FLEET_ROOT/AGENTS.md` with fleet-wide rules:

```markdown
# Fleet-Wide Agent Rules

## Communication

Every message to another agent goes through the safe-send gate.
Never use raw `herdr agent prompt` or `send-text`.

Reports are files in `agent_files/_inbox/<target>/`, followed by a one-line `REPORT:` ping.

## Task Board Hygiene

Update `agent_files/_todos/todos.yaml` at task pickup and completion.
Stale board causes missed wakes and false alarms.

## Persistence

Durable artifacts land in their final location incrementally.
Scratch directories are banned.
The file is the source of truth, not context.

## Commit Style

Imperative one-sentence subject.
Explicit pathspec, never `git add -A`.
No trailers.

## Gates

Narrowest gate covering touched file types before every commit.
Full CI only at workstream end.

## Kickoff Ritual

Run `python3 ~/.agents/skills/agent-fleet/scripts/kickoff.py` at the start of every task and after any compaction.
```

## Step 3: Create Per-Agent Homes

For each agent, create a home directory with its own AGENTS.md:

```bash
mkdir -p "$FLEET_ROOT/agent_files/implementer"
mkdir -p "$FLEET_ROOT/agent_files/reviewer"
mkdir -p "$FLEET_ROOT/agent_files/tester"
```

Create `$FLEET_ROOT/agent_files/lead/AGENTS.md`:

```markdown
# Lead Agent

## Role

Coordinate the fleet, dispatch work, monitor progress, handle operator decisions.

## Responsibilities

- Monitor fleet liveness through `herdr agent list`
- Mine task board, including evergreen pool tasks, for dispatchable work
- Assign work to idle agents through safe-send gate
- Track progress and detect stalls
- Drain worker inboxes and act on reports
- Maintain operator decision log (`decision-log` skill)

## Wake Procedure

1. Run kickoff to load current state
2. Mine board for actionable work
3. Mine evergreen pool tasks on the board
4. Dispatch ungated work to idle agents
5. Ledger remaining items with specific existing blockers
6. Alarm if fewer than `gates.min_other_agents_working` (default 3) agents running and zero dispatch
7. Update task board after all actions

## Dispatch

Use goal-loop commands first.
Verify target ready with safe-send check.
Monitor pane for approval dialogs.
Re-check progress 5-10 minutes later.

## Evergreen Pool

Keep at least `evergreen.min_units` (default 3) unstarted pool tasks on the board.
Refill by decomposing gated parents.
```

Create similar AGENTS.md files for each worker agent with role-specific instructions.

## Step 4: Create Inbox Directories

Create inbox directories for each agent:

```bash
mkdir -p "$FLEET_ROOT/agent_files/_inbox/lead/read"
mkdir -p "$FLEET_ROOT/agent_files/_inbox/implementer/read"
mkdir -p "$FLEET_ROOT/agent_files/_inbox/reviewer/read"
mkdir -p "$FLEET_ROOT/agent_files/_inbox/tester/read"
```

## Step 5: Initialize Task Board

Initialize the todos board:

```bash
cd "$FLEET_ROOT/agent_files/_todos"
python3 ~/.agents/skills/task-management/scripts/todos.py init --title "Project Tasks" --file todos.yaml
```

Add initial tasks:

```bash
python3 ~/.agents/skills/task-management/scripts/todos.py add "Set up development environment" --file todos.yaml --assignee-kind agent --assignee-name lead --agent-type pi --priority medium
python3 ~/.agents/skills/task-management/scripts/todos.py add "Create project structure" --file todos.yaml --assignee-kind agent --assignee-name implementer --agent-type pi --priority high
```

Every task names the repositories it touches, and a task touching several repositories carries a lands-together marker and lands under one gate.
Task-management gains the `repos: [names]` and `lands_together: bool` fields as separate work, and the daemon and kickoff phases depend on them.

Verify board structure:

```bash
python3 ~/.agents/skills/task-management/scripts/todos.py list all --file todos.yaml
```

## Step 6: Create Leader-Wake Policy

Write the initial policy (see `skills/agent-fleet/references/leader-wake-setup.md` for complete steps).
The fleet name comes from `--fleet <fleet>` or `LEADER_WAKE_FLEET`, and the policy is written to `$XDG_CONFIG_HOME/leader-wake/<fleet>/policy.yaml` (default `~/.config`).
A new lead starts with its work area, which derives the lead's name, the first of `lead`, `lead2`, `lead3`, and so on that no lead uses, its inbox (`<work_area>/agent_files/_inbox/<name>`), and its `workspace_id` and `worker_workspace_id`, both the first of `w1`, `w2`, and so on that no lead uses.
No two leads may share a `worker_workspace_id`.
Set the other `leads.0.*` keys after it:

```bash
export LEADER_WAKE_FLEET=<fleet>
python3 ~/.agents/skills/agent-fleet/scripts/leader_wake_policy.py set leads.0.work_area "$FLEET_ROOT"
python3 ~/.agents/skills/agent-fleet/scripts/leader_wake_policy.py set work.todos agent_files/_todos/todos.yaml
python3 ~/.agents/skills/agent-fleet/scripts/leader_wake_policy.py set gates.min_other_agents_working 3
python3 ~/.agents/skills/agent-fleet/scripts/leader_wake_policy.py set tick_seconds 600
```

Override a derived key, such as `leads.0.workspace_id`, only when the lead lives in a different herdr workspace.
The `prompt` keys are optional wake-file overrides, empty by default, because the fixed wake instructions belong in the lead's `AGENTS.md` under "Handling a WAKE".
Set an override from a file with `python3 ~/.agents/skills/agent-fleet/scripts/leader_wake_policy.py set prompt.verify_line --file <path>`; the daemon validates any hand edit of the policy file on reload.

Validate the policy:

```bash
python3 ~/.agents/skills/agent-fleet/scripts/leader_wake_policy.py check
```

## Step 7: Install Systemd User Unit

The skill ships systemd unit templates in `skills/agent-fleet/references/systemd/`, and the instance name is the fleet name.
No tool installs or enables them: the operator copies `leader-wake@.service` to `$XDG_CONFIG_HOME/systemd/user/` (default `~/.config/systemd/user/`).

```bash
mkdir -p ~/.config/systemd/user
cp ~/.agents/skills/agent-fleet/references/systemd/leader-wake@.service ~/.config/systemd/user/
```

The daemon runs outside any pane, so it sends through `herdr_send.py` with `--external-caller`, `--from-role leader-wake`, and `--no-header`, where `--external-caller` skips only the `HERDR_ENV` check; do not set `HERDR_ENV` in the unit.
See [`leader-wake-setup.md`](./leader-wake-setup.md) for the unit's contents, the coordinator timers, and troubleshooting.

Start the service by hand (it is not enabled at login by default, per Q1; enabling is an explicit operator choice):

```bash
systemctl --user daemon-reload
systemctl --user start leader-wake@<fleet>.service
systemctl --user status leader-wake@<fleet>.service
```

Optionally, to start it at every login, the operator runs `systemctl --user enable leader-wake@<fleet>.service`.

## Step 8: Launch and Name Agents

Launch each agent in herdr with its home as cwd:

```bash
# Lead agent (pi kind)
herdr tab create --workspace w1 --cwd "$FLEET_ROOT/agent_files/lead" --label lead --no-focus
# Note the pane ID, e.g., w1:p1
herdr pane run w1:p1 "pi"
# Wait for pi to start, then name the session per agent-kinds.yaml
# The --no-header sends below are operator-run only, never used by agents
python3 ~/.agents/skills/herdr/scripts/herdr_send.py prompt w1:p1 --text "/name lead" --no-header

# Implementer agent (pi kind)
herdr tab create --workspace w1 --cwd "$FLEET_ROOT/agent_files/implementer" --label implementer --no-focus
herdr pane run w1:p2 "pi"
python3 ~/.agents/skills/herdr/scripts/herdr_send.py prompt w1:p2 --text "/name implementer" --no-header

# Reviewer agent (pi kind)
herdr tab create --workspace w1 --cwd "$FLEET_ROOT/agent_files/reviewer" --label reviewer --no-focus
herdr pane run w1:p3 "pi"
python3 ~/.agents/skills/herdr/scripts/herdr_send.py prompt w1:p3 --text "/name reviewer" --no-header
```

For other agent kinds, use their kind-specific session-naming commands from `skills/agent-fleet/references/agent-kinds.yaml`.

Verify agents are running:

```bash
herdr agent list
```

## Step 9: Smoke Check Leader Wake

Test that the lead can be woken:

```bash
# Verify lead is idle
python3 ~/.agents/skills/herdr/scripts/herdr_send.py check lead

# Send a test wake ping the way the daemon does, from a shell outside any herdr pane
python3 ~/.agents/skills/herdr/scripts/herdr_send.py prompt lead --text "WAKE smoke-test: manual check" \
  --external-caller --from-role leader-wake --no-header

# Check herdr_send exit code
echo $?
# Exit 0 means delivered successfully
```

Wait for the daemon's first tick (default 600 seconds, 10 minutes) or trigger manually by restarting the service:

```bash
systemctl --user restart leader-wake@<fleet>.service
```

Check daemon logs for wake decision:

```bash
journalctl --user -u leader-wake@<fleet>.service -n 20
```

Check wake log:

```bash
tail -20 ~/.local/state/leader-wake/<fleet>/wake_log.yaml
```

## Step 10: Create Evergreen Pool

The evergreen pool is a set of board tasks tagged `pool`; there is no pool file (Q10).
Add each unit as an unassigned task through the task-management CLI, tagged `pool` with the `tags` field that task-management gains as separate work (`tags: [pool]`).
The units below are examples of pre-authorized, ungated, useful pool tasks, and the daemon warns when fewer than `evergreen.min_units` (default 3) remain unstarted:

- U001, Code Review Checklist Update: review and update the code review checklist in docs/ based on recent review findings.
- U002, Test Coverage Report: generate test coverage report and identify untested modules.
- U003, Dependency Audit: audit project dependencies for updates and security issues.

## Task Board Tracking

The task board at `agent_files/_todos/todos.yaml` tracks work through these fields:

- `status`: `pending`, `in_progress`, `done`, or `blocked`
- `assignee.name`: agent name
- `priority`: `low`, `medium`, `high`, `critical`
- `description`: optional details including blocker reasons
- `tags`: `tags: [pool]` marks evergreen pool tasks (task-management change, separate work)
- `repos`: `repos: [names]`, the repositories the task touches (task-management change, separate work)
- `lands_together`: `lands_together: true` on a multi-repo task that lands under one gate (task-management change, separate work)

### Status Workflow

1. **Pending**: Task exists, not started.
   Actionable work for the daemon.
2. **In Progress**: Agent picked up task.
   Run `python3 ~/.agents/skills/task-management/scripts/todos.py start TASK_ID --file "$FLEET_ROOT/agent_files/_todos/todos.yaml"`.
3. **Blocked**: Task cannot proceed.
   Add blocker reason.
   Run `python3 ~/.agents/skills/task-management/scripts/todos.py update TASK_ID --blocked-reason "reason text" --file "$FLEET_ROOT/agent_files/_todos/todos.yaml"`.
4. **Done**: Task completed.
   Run `python3 ~/.agents/skills/task-management/scripts/todos.py done TASK_ID --file "$FLEET_ROOT/agent_files/_todos/todos.yaml"`.

### Reading the Board

The lead and daemon read actionable work:

```bash
python3 ~/.agents/skills/task-management/scripts/todos.py list all --file "$FLEET_ROOT/agent_files/_todos/todos.yaml"
```

Filtered views:

```bash
# Pending tasks only
python3 ~/.agents/skills/task-management/scripts/todos.py list all --status pending --file "$FLEET_ROOT/agent_files/_todos/todos.yaml"

# Blocked tasks
python3 ~/.agents/skills/task-management/scripts/todos.py list all --status blocked --file "$FLEET_ROOT/agent_files/_todos/todos.yaml"

# Agent tasks only
python3 ~/.agents/skills/task-management/scripts/todos.py list agent --file "$FLEET_ROOT/agent_files/_todos/todos.yaml"
```

The daemon evaluates wake reasons based on:

- Actionable work count (pending + in_progress, agent-assigned; blocked is read only by `board-blocked`)
- Number of running agents (from `herdr agent list`)
- Policy thresholds (`gates.min_other_agents_working`)
- Unstarted pool task count against `evergreen.min_units`, which warns when low

### Decision Log

The operator decision queue is kept with the `decision-log` skill (Q5), not in a file under `lead/`.
Each card includes:

- Letter (A, B, and so on), the identifier the operator answers by
- Question and options
- Recommendation
- Silent default (what happens if no answer arrives)
- Status (open, answered, withdrawn, or superseded) and the answer

See `skills/agent-fleet/references/decision-log-card-reference.md` for the card fields and examples.
The [Decision Log](../../../docs/specs/decision-log.md) specification defines the exact schema and commands.

When an answer lands, the lead:

1. Records the answer on the card with the decision-log CLI
2. Finds all board items blocked on that decision
3. Re-evaluates blockers
4. Dispatches if no other blocker remains
5. Archives the resolved card

## Verification Checklist

After setup, verify:

- [ ] Work area structure exists, with each declared repository checked out under `repos/<name>/`
- [ ] Fleet-wide AGENTS.md exists and is readable
- [ ] Each agent home has its own AGENTS.md
- [ ] Inbox directories exist for each agent
- [ ] Task board initialized and contains tasks
- [ ] Leader-wake policy validated
- [ ] Systemd user unit started
- [ ] All agents launched and named in herdr
- [ ] Lead responds to test message
- [ ] Daemon logs show tick decisions
- [ ] Evergreen pool exists with at least `evergreen.min_units` (default 3) unstarted pool tasks on the board

## Next Steps

1. Add real project tasks to the board
2. Dispatch first task to an idle agent
3. Monitor daemon behavior through logs
4. Tune policy thresholds based on fleet size
5. Build out evergreen pool tasks for common work
6. Establish decision log workflow with the `decision-log` skill

# Fleet Setup Guide

## Overview

Use the one [setup flow](../../../docs/specs/fleet-setup-check.md#the-setup-flow), driven by `fleet_setup_check.py`, for first-time setup.
The sections below are templates and command references for applying the answers, not another setup sequence.

## Prerequisites

- Herdr installed and running
- Python 3.12+ with venv support
- `skills/herdr`, `skills/task-management`, and `skills/agent-fleet` available
- One or more git repositories for the project, each checked out as a sibling worktree under `repos/<name>/`
- A single host: a fleet cannot span hosts, since herdr names and pane IDs are per server

## Work Area Template

Choose a work root directory and create the fleet structure:

```bash
export FLEET_ROOT=/path/to/your/project
mkdir -p "$FLEET_ROOT"/{repos,agents/{captain/_inbox/read,_data,_bin}}
```

The layout is:

- `repos/<name>/`: declared repository checkouts, each a sibling worktree and never nested inside another checkout (add one per repository)
- `agents/`: fleet coordination area
- `agents/captain/`: captain agent home and dispatch protocol
- `agents/_data/`: shared task board, decision log, and work-log folder
- `agents/<name>/_inbox/`: each agent's inbox; peers use `agents/+<lane>/<name>/_inbox/`
- `agents/_bin/`: optional shared scripts
- `agents/fleet-config.yaml` or `agents/fleets.yaml`: optional tracked configuration for one or several fleets, never both

The decision log is kept by the `decision-log` skill at `agents/_data/decisions.yaml`, as `decision_log.py --help` describes.
Work-root discovery and configuration selection follow [Discovery and Precedence](fleet-layout-rules.md#discovery-and-precedence).
Prefer the per-user configuration directory, especially for several fleets; a selected file wins whole.
Never create one configuration filename when the other exists.
There is no old-layout fallback or move tool.

The default templates are:

```yaml
root: agents
layout:
  agents_file: "{root}/{name}/AGENTS.md"
  inbox: "{root}/{name}/_inbox/"
kinds: {}
```

The [canonical layout contract](fleet-layout-rules.md#agent-folders-and-lanes) defines template validation, case matching, lane folders, map entries, and inbox creation.
Use `agents/+builders/builder1/` and `agents/+builders/builder2/` for two peers, with shared instructions at `agents/+builders/AGENTS.md` and optional individual instructions in each home.
Give each peer its own map entry; set `lane: builders` or let the reader derive it from the folder.
A supplied lane must match that folder; moving a peer requires moving its folder.
Match agent names and lane values to `[a-z][a-z0-9_-]{0,31}` case-insensitively; a lane name cannot equal an agent name.
Use the shared reader to complete a configured agent's missing home and inbox set, and refuse resolved paths outside the configured agent root.

Before launch, add each named agent to the selected file's `agents` map with its purpose and kind, and optional lane and runtime settings.
The `mkdir` commands in this guide use the default layout, so adjust them to a configured one.

When the project has a meta repository, do not declare it as one of the checkouts under `repos/`.
Its children are its submodules, and it records cross-repo landings with pin commits; the rules and setup needs are in [Meta Repositories](fleet-layout-rules.md#meta-repositories), and `fleet_meta.py check` reports what is missing.
The example files for a meta fleet, with a complete example fleet, are in [`meta-repo-examples/`](meta-repo-examples/fleet-example.md): [`meta-repo-agents.md`](meta-repo-examples/meta-repo-agents.md), [`meta-repo-meta.md`](meta-repo-examples/meta-repo-meta.md), and [`agent-home-agents.md`](meta-repo-examples/agent-home-agents.md).
The [setup flow](fleet-layout-rules.md#fleet-setup) asks the meta questions and whether the user wants an envoy, as [Envoy](fleet-layout-rules.md#envoy) describes.
Use the templates below to apply its answers.
An inter-fleet quartermaster above project captains owns shared host resources under [Quartermaster Role](fleet-rules.md#quartermaster-role); [Quartermaster Interfaces](quartermaster-interfaces.md) defines its durable state formats and tool interfaces.
With no quartermaster, the admiral covers resource and shared infrastructure duties while keeping priority decisions and resource moves in separate records (see [Optional Hierarchy and Role Resolution](fleet-rules.md#optional-hierarchy-and-role-resolution)).

## Shared Instruction Template

Create `$FLEET_ROOT/AGENTS.md` with fleet-wide rules:

```markdown
# Fleet-Wide Agent Rules

## Communication

Follow [Safe-Send Integration](~/.agents/skills/agent-fleet/references/fleet-rules.md#safe-send-integration) for routing, content placement, headers, and delivery failures.

## Task Board Hygiene

Update the board (`agents/_data/todos.yaml`) with the `todos.py` CLI at task pickup and completion.
A stale board causes missed wakes and false alarms.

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

Run `python3 ~/.agents/skills/agent-fleet/scripts/kickoff.py` from your agent folder at task start and after compaction.
Read the printed instruction paths in order: user-wide, repo root, shared agents, lane when present, then your own; later files win.
```

## Agent Home Templates

After the role and name answers, follow [role seeding](fleet-lifetimes.md#seed-instructions-and-dispatch-briefs).
For each configured agent, create a home directory with an inbox and an optional AGENTS.md:

```bash
mkdir -p "$FLEET_ROOT/agents/implementer"
mkdir -p "$FLEET_ROOT/agents/reviewer"
mkdir -p "$FLEET_ROOT/agents/tester"
```

Create `$FLEET_ROOT/agents/captain/AGENTS.md`:

```markdown
# Captain Agent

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
6. Alarm if fewer than `gates.min_other_agents_working` agents running and zero dispatch, unless the fleet is full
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

Give each worker agent a similar AGENTS.md with role-specific instructions.

## Inbox Templates

Create inbox directories for each agent:

```bash
mkdir -p "$FLEET_ROOT/agents/captain/_inbox/read"
mkdir -p "$FLEET_ROOT/agents/implementer/_inbox/read"
mkdir -p "$FLEET_ROOT/agents/reviewer/_inbox/read"
mkdir -p "$FLEET_ROOT/agents/tester/_inbox/read"
```

## Task Board Template

Initialize the todos board:

```bash
cd "$FLEET_ROOT/agents/_data"
python3 ~/.agents/skills/task-management/scripts/todos.py init --title "Project Tasks" --file todos.yaml
```

Add initial tasks:

```bash
python3 ~/.agents/skills/task-management/scripts/todos.py add "Set up development environment" --file todos.yaml --assignee-kind agent --agent-type captain --repos app --priority medium
python3 ~/.agents/skills/task-management/scripts/todos.py add "Create project structure" --file todos.yaml --assignee-kind agent --agent-type implementer --repos app meta --lands-together --priority high
```

An agent assignee names the fleet agent in `--agent-type`, not its kind such as `pi`, because kickoff matches a task to an agent by that field.
Every task names the repositories it touches with `--repos`, and a task touching several repositories carries `--lands-together` and lands under one gate.

Verify board structure:

```bash
python3 ~/.agents/skills/task-management/scripts/todos.py list all --file todos.yaml
```

## Fleet Monitor Policy Template

Write the initial policy with `fleet_monitor_policy.py`; [`fleet-monitor-setup.md`](./fleet-monitor-setup.md) has the complete steps, the captain-derivation rules, and the policy path.
The fleet name comes from `--fleet <fleet>` or `FLEET_MONITOR_FLEET`.
Start a new captain with its work area, then set the other keys:

```bash
export FLEET_MONITOR_FLEET=<fleet>
python3 ~/.agents/skills/agent-fleet/scripts/fleet_monitor_policy.py set captains.0.work_area "$FLEET_ROOT"
python3 ~/.agents/skills/agent-fleet/scripts/fleet_monitor_policy.py set work.todos agents/_data/todos.yaml
python3 ~/.agents/skills/agent-fleet/scripts/fleet_monitor_policy.py set gates.min_other_agents_working 1
python3 ~/.agents/skills/agent-fleet/scripts/fleet_monitor_policy.py set tick_seconds 600
```

Override a derived key, such as `captains.0.workspace_id`, only when the captain lives in a different herdr workspace.
The `prompt` keys are optional wake-file overrides, empty by default, because the fixed wake instructions belong in the captain's `AGENTS.md` under "Handling a WAKE".
Set an override from a file with `python3 ~/.agents/skills/agent-fleet/scripts/fleet_monitor_policy.py set prompt.verify_line --file <path>`.

Validate the policy:

```bash
python3 ~/.agents/skills/agent-fleet/scripts/fleet_monitor_policy.py check
```

## User Service Commands

Follow [Fleet Monitor Setup](fleet-monitor-setup.md) for Linux systemd or macOS launchd user services, including the watchdog and quartermaster jobs.
Choose manual start or login start explicitly.

## Launch and Naming Commands

Launch each agent in herdr with its home as cwd:

```bash
# Captain agent (pi kind)
herdr tab create --workspace w1 --cwd "$FLEET_ROOT/agents/captain" --label captain --no-focus
# Note the pane ID, e.g., w1:p1
herdr agent start captain --pane w1:p1 --kind pi
# Wait for pi to start, then name the session per agent-kinds.yaml
# The --no-header sends below are operator-run only, never used by agents
python3 ~/.agents/skills/herdr/scripts/herdr_send.py prompt w1:p1 --text "/name captain" --no-header

# Implementer agent (pi kind)
herdr tab create --workspace w1 --cwd "$FLEET_ROOT/agents/implementer" --label implementer --no-focus
herdr agent start implementer --pane w1:p2 --kind pi
python3 ~/.agents/skills/herdr/scripts/herdr_send.py prompt w1:p2 --text "/name implementer" --no-header

# Reviewer agent (pi kind)
herdr tab create --workspace w1 --cwd "$FLEET_ROOT/agents/reviewer" --label reviewer --no-focus
herdr agent start reviewer --pane w1:p3 --kind pi
python3 ~/.agents/skills/herdr/scripts/herdr_send.py prompt w1:p3 --text "/name reviewer" --no-header
```

For other agent kinds, use their kind-specific session-naming commands from `skills/agent-fleet/references/agent-kinds.yaml`.

Verify agents are running:

```bash
herdr agent list
```

## Fleet Monitor Smoke Check

Test that the captain can be woken:

```bash
# Verify captain is idle
python3 ~/.agents/skills/herdr/scripts/herdr_send.py check captain

# Send a test wake ping the way the daemon does, from a shell outside any herdr pane
python3 ~/.agents/skills/herdr/scripts/herdr_send.py prompt captain \
  --text 'WAKE: manual check / Wake id: smoke-test / Standing instructions: see AGENTS.md "Handling a WAKE".' \
  --external-caller --from fleet-monitor@<fleet> --wait 0 --no-handoff --yaml

# Check herdr_send exit code
echo $?
# Exit 0 means delivered successfully
```

Wait for the daemon's first tick (default 600 seconds, 10 minutes) or trigger manually by restarting the service:

```bash
systemctl --user restart fleet-monitor@<fleet>.service
```

Check daemon logs for wake decision:

```bash
journalctl --user -u fleet-monitor@<fleet>.service -n 20
```

Check wake log:

```bash
tail -20 ~/.local/state/fleet-monitor/<fleet>/wake_log.yaml
```

## Evergreen Pool Template

The evergreen pool is the set of board tasks tagged `pool`; there is no pool file.
Add each unit as an unassigned task through the task-management CLI, tagged `pool` (`--tags pool`).
These examples are pre-authorized, ungated pool tasks, and the daemon warns when fewer than `evergreen.min_units` (default 3) remain unstarted:

- U001, Code Review Checklist Update: review and update the code review checklist in docs/ based on recent review findings.
- U002, Test Coverage Report: generate test coverage report and identify untested modules.
- U003, Dependency Audit: audit project dependencies for updates and security issues.

## Task Board Tracking

The task board at `agents/_data/todos.yaml` tracks work through these fields:

- `status`: `pending`, `in_progress`, `blocked`, `done`, or `cancelled`
- `assignee.agent_type`: the fleet agent's name, for an agent assignee
- `priority`: `low`, `medium`, `high`, `critical`
- `description`: optional details
- `blocked_reason`: why a blocked task cannot proceed
- `tags`: `tags: [pool]` marks evergreen pool tasks
- `repos`: `repos: [names]`, the repositories the task touches
- `lands_together`: `lands_together: true` on a multi-repo task that lands under one gate

### Status Workflow

1. **Pending**: Task exists, not started.
   Actionable work for the daemon.
2. **In Progress**: Agent picked up task.
   Run `python3 ~/.agents/skills/task-management/scripts/todos.py start TASK_ID --file "$FLEET_ROOT/agents/_data/todos.yaml"`.
3. **Blocked**: Task cannot proceed.
   Add blocker reason.
   Run `python3 ~/.agents/skills/task-management/scripts/todos.py update TASK_ID --blocked-reason "reason text" --file "$FLEET_ROOT/agents/_data/todos.yaml"`.
4. **Done**: Task completed.
   Run `python3 ~/.agents/skills/task-management/scripts/todos.py done TASK_ID --file "$FLEET_ROOT/agents/_data/todos.yaml"`.

### Reading the Board

The captain and daemon read actionable work:

```bash
python3 ~/.agents/skills/task-management/scripts/todos.py list all --file "$FLEET_ROOT/agents/_data/todos.yaml"
```

Filtered views:

```bash
# Pending tasks only
python3 ~/.agents/skills/task-management/scripts/todos.py list all --status pending --file "$FLEET_ROOT/agents/_data/todos.yaml"

# Blocked tasks
python3 ~/.agents/skills/task-management/scripts/todos.py list all --status blocked --file "$FLEET_ROOT/agents/_data/todos.yaml"

# Agent tasks only
python3 ~/.agents/skills/task-management/scripts/todos.py list agent --file "$FLEET_ROOT/agents/_data/todos.yaml"
```

The daemon evaluates wake reasons based on:

- Actionable work count (pending + in_progress, agent-assigned; blocked tasks appear as wake content)
- Number of running agents (from `herdr agent list`)
- Policy thresholds (`gates.min_other_agents_working`)
- Unstarted pool task count against `evergreen.min_units`, which warns when low

### Decision Log

The operator decision queue is kept with the `decision-log` skill, not in a file under `captain/`.
[`decision-log-card-reference.md`](./decision-log-card-reference.md) lists the card fields and examples, and `decision_log.py --help` defines the schema and commands.
When an answer lands, the captain runs the staleness scan in that reference.

## Launch, Relaunch, and Stop Details

These rules describe what `fleet_agents.py agent` does; agents act on the short rules in `SKILL.md`.

Relaunch resumes the session by default, and `--fresh` omits the session arguments.
Do not hand-edit a relaunch command.
If a resume has no session value and the kind's session comes only from herdr, stop with an `Error:` line and ask the operator; don't start fresh on your own.
That error names the agent, says nothing was closed, and names `--session ID` and `--fresh`, and the exit is not sent.
agy does not take a session from the quit line.
When the kind's `quit_line` names the resume line, a missing herdr session is taken only from pane output printed after the exit, and a dry run shows the session as `from the exit line`.
That text is not a session id.
The event log records the relaunch as pending, then stores the id from the quit line after the start succeeds, or unknown when the line has none.
When that line is missing, the tool stops and reports the pane, the pane's last lines, and both `agent relaunch NAME --session ID` and `agent relaunch NAME --fresh`.
A kind with `quit_line.herdr: false` does not resume herdr's agent_session, including after `--wait`.
The quit line is the resume line after the last shell echo of the start command this tool ran in that pane.
That echo is the command this tool ran, quoted the same way as the start, and the last such line is the anchor even when it is also a quit line.
A quit id is a match after that anchor.
A resume line before that echo does not count, and no echo means that exit has no resume line.
When the log's last start for that pane is a resume of an id, that id stays unless a quit line after its echo names a different id.
When that start is fresh, a quit line after the fresh echo is required, and none means no session.
The text-only anchor applies only when the log has no start for that pane.
An up relaunch takes herdr's id when the kind trusts herdr and herdr has one, otherwise the quit line, and it does not start when that line has none.
A later relaunch does not resume pending, unknown, or `from the exit line`.
`agent stop` logs herdr's session when the kind trusts herdr and herdr has one.
Otherwise it logs the quit line this exit printed, when the kind has one, and otherwise it carries the last logged id forward.
`unknown` is that field only when the log holds no id, as after `--fresh` or a fresh launch.
A kind that does not trust herdr does not log herdr's id.
`--fresh`, and a launch whose id is not known yet, log `unknown` before the start, which replaces the older id.
A `--fresh` relaunch that stops before the start finishes, including needs_trust, leaves unknown, and the next down relaunch has no session.
The ready wait requires a verified empty input box for every kind.
Every exit, including an up relaunch and `--fresh`, waits for that same box, then sends the exit once more with `--again` if the text was not typed while the agent is still the foreground.
That resend does not rely on `/quit` or `/exit` being shorter than 20 characters.
A second miss reports the pane's last lines and the remaining command, and the exit is not typed once the shell is the foreground.
Herdr reporting the seat idle is not enough, including when a trust record means the tool does not wait on dialog chrome.
The herdr_send tool accepts one empty frame and can report sent before that frame keeps the text, so the naming line is sent once more when it does not take.
A line already on the pane before that send does not count as the rename.
When that launch reaches ready and herdr has a session the kind trusts, the log appends that id.
A launch that does not reach ready leaves `unknown` as the last session.
A relaunch records its session only after the start succeeds.
A failed start records that it failed and does not replace the last good session.
A down relaunch still reads only the last record.
Reuse its tab, pane, name, and home, and set its thread name again with `session_naming`.

### Ready Wait and Naming

While a `prompt_per_folder` record is absent, idle alone is not ready: wait for the dialog or for the ready screen, and a timeout names the pane and its last lines.
The naming send passes `--no-handoff` and `--again`, and only a delivered `result: sent` counts.
A refused or queued send fails at once with herdr_send's result.
The title check uses the kind's `title` rule, and a codex title matches `{name} | *`.
A naming send that does not take, so the title stays the default, is a failed step and the error includes that command.

## Verification Checklist

After setup, verify:

- [ ] Work area structure exists, with each declared repository checked out under `repos/<name>/`
- [ ] Fleet-wide AGENTS.md exists and is readable
- [ ] Each agent home has its own AGENTS.md
- [ ] Inbox directories exist for each agent
- [ ] Task board initialized and contains tasks
- [ ] Fleet-monitor policy validated
- [ ] Platform user service started
- [ ] All agents launched and named in herdr
- [ ] Captain responds to test message
- [ ] Daemon logs show tick decisions
- [ ] Evergreen pool exists with at least `evergreen.min_units` (default 3) unstarted pool tasks on the board

## Next Steps

1. Add real project tasks to the board
2. Dispatch first task to an idle agent
3. Monitor daemon behavior through logs
4. Tune policy thresholds based on fleet size
5. Build out evergreen pool tasks for common work
6. Establish decision log workflow with the `decision-log` skill

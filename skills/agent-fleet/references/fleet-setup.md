# Fleet Setup Guide

Run `fleet_setup_check.py` and follow its questions for first-time setup.
The sections below are templates for applying the answers, not another setup sequence.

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

Layout, lanes, configuration files, and meta repositories: [Fleet Layout Rules](fleet-layout-rules.md).
Example files for a meta repository fleet: [`meta-repo-examples/`](meta-repo-examples/fleet-example.md).
The default layout templates are:

```yaml
root: agents
layout:
  agents_file: "{root}/{name}/AGENTS.md"
  inbox: "{root}/{name}/_inbox/"
kinds: {}
```

Before launch, add each named agent to the selected file's `agents` map with its purpose and kind, and optional lane and runtime settings.

## Shared Instruction Template

Create `$FLEET_ROOT/AGENTS.md` with fleet-wide rules; kickoff prints the standing rules for commits, persistence, gates, and board hygiene on every run.

```markdown
# Fleet-Wide Agent Rules

## Communication

Follow [Safe-Send Integration](~/.agents/skills/agent-fleet/references/fleet-rules.md#safe-send-integration) for routing, content placement, headers, and delivery failures.

## Kickoff

Load the `agent-fleet` skill before any fleet work, and again after compaction; it governs kickoff, inboxes, sending, reporting, and worktrees here.

Re-read every instruction file that applies to you (the user-wide one, the root `AGENTS.md`, your agent folder's `AGENTS.md`, and any `meta.md` or `AGENTS.override.md` for your work) at kickoff, after compaction, and before each task, since they may have changed.

From your agent folder, run `python3 ~/.agents/skills/agent-fleet/scripts/kickoff.py`, then `python3 ~/.agents/skills/agent-fleet/scripts/agent_mail.py drain` until it reports none, at task start and after compaction.
```

## Agent Home Templates

Create each home's `AGENTS.md` from its role ([role seeding](fleet-lifetimes.md#seed-instructions-and-dispatch-briefs)) or from [`example-agents-md.md`](example-agents-md.md); `fleet_setup_check.py` creates the folders.

## Task Board Template

Create the board with `todos.py init --file agents/_data/todos.yaml` (task-management skill), and keep it current as that skill describes.

## Pool Tasks

The pool is the set of board tasks tagged `pool`; there is no pool file.
Add each as an unassigned task tagged `pool` (`--tags pool`).
The daemon warns when fewer than `evergreen.min_units` (default 3) remain unstarted.
Examples of pre-authorized, ungated pool tasks:

- Code Review Checklist Update: review and update the code review checklist in docs/ based on recent review findings.
- Test Coverage Report: generate a test coverage report and identify untested modules.
- Dependency Audit: audit project dependencies for updates and security issues.

## Fleet Monitor Policy and Service

Write the policy and install a user service as [Fleet Monitor Setup](fleet-monitor-setup.md) describes, and choose manual start or login start explicitly.
The captain's `AGENTS.md` carries the fixed wake instructions under "Handling a WAKE", so leave the `prompt` keys empty unless you need an override.

## Launch

Launch each configured agent with `fleet_agents.py agent launch NAME` (see `--help`), and verify with `herdr agent list`.

## Decision Log

The operator decision queue is kept with the `decision-log` skill, not in a file under `captain/`; see [Decision Log Rulings](fleet-rules.md#decision-log-rulings).

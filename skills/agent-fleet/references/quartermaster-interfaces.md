# Quartermaster Interfaces

## Overview

Formats and interfaces for the quartermaster duties' tools.
In the normal setup the policy's `admiral` block carries `hygiene` and `event_log`, and the admiral holds these duties; a `quartermaster` block with the same keys is the optional split.
A key path written `quartermaster.<key>` here means whichever of the two blocks holds the duties.
The rules and duties are in [Quartermaster Role](fleet-rules.md#quartermaster-role), including how shares move between fleets.

## Durable State Formats

The holder of these duties keeps these durable files, and reads everything else live.

### Event Log

The event log is an append-only YAML list, with one quoted line per event carrying a UTC timestamp, the decision, and why.
Its writers are `python3 ~/.agents/skills/agent-fleet/scripts/event_log.py append [--fleet <fleet>] "text"` and `seat_watch.py`, both under the shared lock.
The file is `$XDG_STATE_HOME/fleet-monitor/<fleet>/event_log.yaml` (default `~/.local/state`), in the quartermaster's own state directory.
When the log reaches `quartermaster.event_log.max_entries` (default 2000), the writer renames it to `event_log.yaml.bak-<UTC timestamp>-<sequence>-rotate` and starts a new one, and it keeps the last `backups.keep` backups (default 10).
Follow [Safe-Send Integration](fleet-rules.md#safe-send-integration) for native-message events and documented last-resort exception records.

```yaml
- "2026-12-11T09:30:00Z seat opened: captain-a implementer-1 (w1:p4); added to hang watch, backup taken"
- "2026-12-11T10:05:00Z landing: captain-a unit-7 to integration branch, 3 commits, gate passed; released heavy-run lane"
```

### Hang Watch List

The hang watch list is keyed by captain, with the herdr names each captain dispatches.
It lives beside the daemon policy at `$XDG_CONFIG_HOME/agent-fleet/fleets/<fleet>/hang_watch.yaml` (default `~/.config`).
Who is watched, automatically and by hand, is in [Hang Watch and Seat Watch](fleet-daemon-rules.md#hang-watch-and-seat-watch).
The list is the one bounded exception to the no-roster rule: it holds only the mapping from a name to the captain that dispatched it.
The daemon drops a name after `hang_watch.miss_ticks` consecutive misses (default 3).
Its writers are `fleet_monitor_policy.py watch add` and `watch remove` (`watch show` reads).
Each change takes the shared lock, writes a temporary file, copies the old file to `hang_watch.yaml.bak-<UTC timestamp>-<tag>`, validates the result, renames it into place, and keeps only the last `backups.keep` backups (default 10).
A watch entry is a seat, not a unit: remove it only when the seat closes, never when its work lands; a reused name stays, and a cwd or worktree change needs no edit.
`watch remove` of an absent name changes nothing, takes no backup, and exits 0, so a close report that arrives after `seat_watch.py` logged the seat GONE is a logged no-op.

```yaml
captain-a:
  - implementer-1
  - reviewer-1
captain-b:
  - builder-1
```

### Budget Targets

Budget rules live in the append-only record store defined in [Budget Records](../../../docs/specs/fleet-budget.md#budget-records).
The quartermaster records the operator's rules with `fleet-budget add` and ends them with `fleet-budget end`; it reads active rules with `fleet-budget list`.
Money and hard caps follow the caller guard in [Writing Records](../../../docs/specs/fleet-budget.md#writing-records).

### Operator Rulings

Rulings follow [Decision Log Rulings](fleet-rules.md#decision-log-rulings).
The quartermaster's own cards live in its per-user XDG decision log, whose log id is `quartermaster`; a project's cards live in that project's log under its own id.
When a project keeps a separate record repository, each ruling is also committed there, append-only and numbered, and the card's answer cites it in its `record` field.

### Seat Model and Effort

The quartermaster changes a seat's model or effort with the kind's `model_command` or `effort_command`, following the slash-command rule of [Safe-Send Integration](fleet-rules.md#safe-send-integration).

### Host File Backups

Before changing any file on a host, the quartermaster copies it next to itself as `<file>.bak-<timestamp>-<reason>`.
After the change, the quartermaster validates the changed file, by parsing it or by running the service's own check, restores the backup when validation fails, and logs both the change and any restore.

## Timed Tools and Results

The budget check-in, hygiene count, and seat watch run from systemd user timers, using the templates in `skills/agent-fleet/references/systemd/` that the operator copies to `$XDG_CONFIG_HOME/systemd/user/`; the quartermaster only reads their results.
Each tool logs its start and finish and writes its result file under `$XDG_STATE_HOME` (for example `fleet-monitor/<fleet>/hygiene.yaml` for the hygiene count).
A duty wake instance of the fleet-monitor daemon holds the duty schedule in policy (`schedule.duties`, with `every_minutes` or fixed `at` times, a `result_file`, and a `max_age_minutes`), with resource and infrastructure duties for the quartermaster and status-note duties for the admiral, including the three daily status-note times and the overnight `schedule.quiet_hours`.
The `status-note` duty wakes the admiral; the other duties also wake the admiral, or a configured quartermaster, and their cadence state is stored separately.
A result older than `max_age_minutes` is a missed run, logged as missed and named in the next wake body.

The hourly budget timer runs `fleet_budget.py check-in --fleet <fleet>` and writes `$XDG_STATE_HOME/quartermaster/pace.yaml` (default `~/.local/state/quartermaster/pace.yaml`).
Set that duty's `result_file` to `quartermaster/pace.yaml`; the existing duty-result reader applies `max_age_minutes` and reads the pool flags.
The [Check-In](../../../docs/specs/fleet-budget.md#check-in) section defines the YAML, and [Early and Free Resets](../../../docs/specs/fleet-budget.md#early-and-free-resets) replaces the daily early-reset duty with the five-minute watch.

## Built Tool Interfaces

These tools are built in the agent-fleet skill.

### Seat Watcher

`python3 ~/.agents/skills/agent-fleet/scripts/seat_watch.py --fleet <fleet> [--lease-minutes 30] [--poll-seconds 10] [--reconcile-seconds 60] [--retry-max-seconds 300]` runs for a bounded lease and exits, and a systemd user timer re-arms it.
It adds persistent and running on-call seats in each captain's `worker_workspace_id` to the hang watch and removes closed ones; it never adds ephemeral seats or role-holder names.
An unnamed seat outside the worker workspace needs `watch add <captain> pane:<id>`.
It exits 0 after the lease, 3 when another watcher holds the lock, and 1 on a bad policy.

### Repository Hygiene Counter

`python3 ~/.agents/skills/agent-fleet/scripts/repo_hygiene.py [--fleet <fleet>] [--branch-cap N] [--worktree-cap N] [--result <path>]` is read-only apart from its optional result file.

- Input: the declared repositories under `repos/<name>/` (with `--fleet`, every captain's work area from that fleet's policy) and a cap for branches and for worktrees.
- Method: `git for-each-ref refs/heads` for branches and `git worktree list` for worktrees, per repository, on every run.
- Output: YAML with a count, a cap, and an over-cap flag per repository; `--result` also writes it to that path, and a relative path is under `$XDG_STATE_HOME`.
- The captain deletes branches and worktrees; the quartermaster only flags.
- Caps default to 20 branches and 20 worktrees, `quartermaster.hygiene.branch_cap` and `worktree_cap` in policy override them, and `--branch-cap` and `--worktree-cap` override both.
- The shipped `quartermaster-hygiene@.service` and `.timer` templates run it hourly and write `fleet-monitor/<fleet>/hygiene.yaml` under `$XDG_STATE_HOME`.

```yaml
repos:
  - name: app
    branches: 14
    branch_cap: 10
    worktrees: 3
    worktree_cap: 6
    over_cap: true
```

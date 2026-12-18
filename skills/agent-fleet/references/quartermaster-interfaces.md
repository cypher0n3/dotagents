# Quartermaster Interfaces

## Overview

This reference holds the quartermaster's durable file formats, the interfaces of the tools this skill builds, and the interfaces of tools specified here but built elsewhere.
The fleet specification's hyphenated tool names (`fleet-monitor`, `fleet-monitor-policy`, `repo-hygiene`, `seat-watch`, `event-log append`) map to the underscored scripts `fleet_monitor.py`, `fleet_monitor_policy.py`, `repo_hygiene.py`, `seat_watch.py`, and `event_log.py append` in `skills/agent-fleet/scripts/`, each run with `python3`.
The rules and duties are in [Quartermaster Role](fleet-rules.md#quartermaster-role), including how shares move between fleets; the requirements are R-FLEET-030 through R-FLEET-039 and R-FLEET-125.
All YAML is read and written with the in-repository YAML library (`skills/_lib/yaml_lite/`), so it stays inside that library's subset: block mappings and sequences, plain and quoted scalars, block scalars, and comments; single-line flow collections are read and rewritten in block style ([YAML subset](fleet-rules.md#yaml-subset)).
The Budget Targets field names are illustrative, because the budget tools are not built in this skill.

## Durable State Formats

The quartermaster keeps these durable files, and reads everything else live.

### Event Log

The event log is an append-only YAML list, with one quoted line per event carrying a UTC timestamp, the decision, and why.
Its writers are `python3 ~/.agents/skills/agent-fleet/scripts/event_log.py append [--fleet <fleet>] "text"` and `seat_watch.py`, both under the shared lock.
A writer reads the clock before stamping, writes a temporary file and renames it into place, re-reads the file to validate it, and restores the previous content when validation fails; the locking and rename come from the locked-file helper in `skills/_lib/`.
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
The list is the one bounded exception to the no-roster rule: it holds only the mapping from a name to the captain that dispatched it.
Every tick the daemon checks each name against the live herdr listing, flags a miss in `wake_log.yaml`, and drops the name through the writer after `hang_watch.miss_ticks` consecutive misses (default 3).
The daemon automatically watches live seats in the captain's `worker_workspace_id`; a dispatch needs no hand-kept entry for them.
Use `fleet_monitor_policy.py watch add <captain> <name>` by hand only for a persistent or running on-call seat outside that workspace.
`seat_watch.py` maps eligible persistent and running on-call seats to a captain by workspace and maintains their entries automatically, excluding ephemeral seats and captain, quartermaster, and admiral names.
Never record an ephemeral seat in the manual list or any durable tracking record.
A watcher is idle by design: flag its missing pane or stopping mid-task, not idleness, and watch an on-call seat only while it runs.
An eligible seat outside the worker workspace that herdr shows without a name can be entered by its pane ID as `pane:<pane id>`, for example `fleet_monitor_policy.py watch add captain-a pane:wJ:p6`, and the daemon matches it against the live pane.
Every seat in the captain's `worker_workspace_id` is also tracked implicitly, listed or not, so the list is what brings in seats from other workspaces.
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

Budget targets are per pool and per window, with reset times, and are re-checked each window.
Money and hard caps are set by the operator and only read by the quartermaster.

```yaml
pools:
  - pool: pool-a
    window: day
    resets_at: "2026-12-12T00:00Z"
    target: 1000
    hard_cap: 1200
```

### Operator Rulings

An operator ruling is an answered `decision-log` card, and the card's answer is the record.
[Decision Log Rulings](fleet-rules.md#decision-log-rulings) gives each answered card a durable, append-only ruling number so that a ruling can be cited.
Each decision log has a log id, and a citation is `<log-id>:<number>` for a ruling or `<log-id>:<letter>` for a card.
The quartermaster's own cards live in its per-user XDG decision log, whose log id is `quartermaster`; a project's cards live in that project's log under its own id.
A ruling is valid only when its answer carries `--evidence`: a verbatim quote of the operator plus where and when it was given.
A ruling without a verbatim quote is not an operator ruling, and the caller is recorded for audit only.
When a project keeps a separate record repository, each ruling is also committed there, append-only and numbered, and the card's answer cites it in its `record` field.
The quartermaster and admiral check recorded rulings before asking again, with `decision-log list --status answered --search TEXT`.

### Host File Backups

Before changing any file on a host, the quartermaster copies it next to itself as `<file>.bak-<timestamp>-<reason>`.
After the change, the quartermaster validates the changed file, by parsing it or by running the service's own check, restores the backup when validation fails, and logs both the change and any restore.

## Timed Tools and Results

The hygiene count and seat watch run from systemd user timers, using the templates in `skills/agent-fleet/references/systemd/` that the operator copies to `$XDG_CONFIG_HOME/systemd/user/`; the quartermaster only reads their results.
The pace check and the early-reset check are not built yet: a `fleet-budget check-in` tool with a five-minute watch is specified to replace them.
Each tool logs its start and finish and writes its result file under `$XDG_STATE_HOME` (for example `fleet-monitor/<fleet>/hygiene.yaml` for the hygiene count).
A duty wake instance of the fleet-monitor daemon holds the duty schedule in policy (`schedule.duties`, with `every_minutes` or fixed `at` times, a `result_file`, and a `max_age_minutes`), with resource and infrastructure duties for the quartermaster and status-note duties for the admiral, including the three daily status-note times and the overnight `schedule.quiet_hours`.
The `status-note` duty wakes the admiral; the other duties wake the quartermaster or its covering admiral, and their cadence state is stored separately.
A result older than `max_age_minutes` is a missed run, logged as missed and named in the next wake body.

## Built Tool Interfaces

These tools are built in the agent-fleet skill.

### Seat Watcher

`python3 ~/.agents/skills/agent-fleet/scripts/seat_watch.py --fleet <fleet> [--lease-minutes 30] [--poll-seconds 10] [--reconcile-seconds 60] [--retry-max-seconds 300]` runs for a bounded lease and exits, and a systemd user timer re-arms it.

- Input: the fleet, the lease length in minutes (default 30), the fallback poll interval in seconds (default 10), the reconcile interval in seconds while subscribed (default 60), and the longest wait between subscription retries in seconds (default 300).
- Event source: an `events.subscribe` request on herdr's socket API for the seat events (`pane.created`, `pane.closed`, `pane.exited`, `pane.agent_detected`, `workspace.closed`), made through the herdr skill's [event-stream client](../../herdr/references/event-stream.md), which also gives the socket path rules (`$HERDR_SOCKET_PATH`, else `$XDG_CONFIG_HOME/herdr/herdr.sock`).
- A closed pane, an exited pane, or a closed workspace logs each seat it held GONE with `; reason closed` or `; reason exited` appended, so a dead process stays distinct from a closed pane.
- A `pane.agent_detected` event with `released: true` logs the seat on that pane GONE at once with `; reason released`, followed by `(final status <status>)` when herdr sends one.
  The listing still shows a released agent for some seconds, so the watcher ignores that pane until the listing drops it, and a later `pane.exited` for the pane logs nothing more.
  Any other event, and every reconcile interval, diffs `herdr agent list` against the seats already known, so a missed event is caught once and never logged twice.
- Fallback: when the stream drops or the subscription fails, it prints a `seat-watch:` line to standard output, diffs the listing every poll interval, and retries the subscription after the poll interval, doubling up to the retry maximum; a resubscribe prints a line and diffs once.
- Output: appended event-log entries, and `watch add` or `watch remove` calls.
- Degraded states: losing the listing writes `DEGRADED seat-watch: herdr listing unavailable; <detail>` to the event log once, and falling back to polling writes `DEGRADED seat-watch: herdr events unavailable, polling the listing; <detail>` once; each writes a matching `RECOVERED` line once when it ends, and the daemon lists any still active as `degraded:` warnings in the next wake body.
- Start: it reconciles first, adding every unwatched named persistent or running on-call seat in each captain's `worker_workspace_id`, so a gap between runs loses no eligible seat change; ephemeral seats and reserved role-holder names are excluded.
- Eligible NEW seats are added under the captain whose `worker_workspace_id` matches the seat's workspace, and GONE seats are removed.
- A seat in no captain's workspace is logged as not watched, and captain, quartermaster, and admiral names are never watched.
- An unnamed seat, such as an xorc seat, gets no NEW or GONE event, because the watcher follows names only.
  It is covered only by its captain's worker workspace or by a hand-added `pane:<pane id>` entry, which the daemon drops after `hang_watch.miss_ticks` misses.
  For an unnamed persistent or running on-call seat outside the worker workspace, the captain reports its pane ID so the quartermaster can add `pane:<pane id>`; an ephemeral seat stays out of the list.
- Herdr outage: a failed listing, at start or while polling, prints a `seat-watch:` line, keeps the last known seats, and keeps polling and retrying the subscription; when herdr returns, the next diff logs the changes, and a run that started during the outage reconciles on its first listing.
- Failure: a missing or invalid policy is an `Error:` line and exit 1, and the timer re-arms it later; a run that did not happen is logged as missed.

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

## Separate Tool Interfaces

These tools are specified by their interfaces only.
Their home is a separate skill, as future work, and they are not built in this skill.

Load and health checks in these tools read a model host's status or metrics endpoint (for example its slots or metrics route), never its system journal or service logs.
Those logs can contain secrets, such as partial API keys.

### Heavy-Run Lock

The lock is a tool a captain calls directly, not a request to the quartermaster.

- Input: a lane name, the holder identity (captain and agent name), a requested lease length, and a reason.
- Output: granted with an expiry time, or queued with a position; renewing a lease needs the same holder identity, and a lease that is not renewed expires and frees the lane.
- The quartermaster only arbitrates the queue order and may override a lease, and an override is logged in its event log.
- State: durable, so a restart keeps the holders and the queue.

### Budget Ledger and Pace Check

- Input: each pool's usage, read from its provider's usage command at the time of the check, the budget targets file, and the percentage thresholds in policy (`quartermaster.budget`).
- Output: per pool, usage against the straight-line mark for the window, flagged over-pace or behind-pace, with a same-hour escalation for over-pace.
- Usage comes in whole-percent steps, so pace is measured against the straight line from the window start, never projected from an interval shorter than a few steps.
- Each run confirms `resets_at` against the reset the provider reports, and a mismatch is flagged in place of a pace result.

### Host Change Runbook Helper

- Input: a host, the file or service to change, the change, the captains whose seats are paused, and the client configurations that name the backend.
- Steps: pause seats, back up the file, change it, test it, resume seats, and align the context limit in every client configuration naming that backend.
- Output: a log of the steps and a restart count; after repeated restarts of a service, reset its failed state before starting it.

## Herdr Skill Follow-Up

The cursor kind's status-bar pattern was fixed in the herdr skill with the three-tier send fallback, so a new status bar reads as `unrecognized_chrome` and the sender falls back to the next tier.
The tier rules are in the herdr and agent-fleet skills; further detail from the quartermaster is a herdr-skill change outside this skill.

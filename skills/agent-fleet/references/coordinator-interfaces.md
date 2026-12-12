# Coordinator Interfaces

## Overview

This reference holds the durable file formats of the coordinator role, the interfaces of the tools this skill builds, and the interfaces of tools specified here but built elsewhere.
The fleet specification names the tools with hyphens (`leader-wake`, `leader-wake-policy`, `repo-hygiene`, `seat-watch`, and `event-log append`); they map to the underscored scripts `leader_wake.py`, `leader_wake_policy.py`, `repo_hygiene.py`, `seat_watch.py`, and `event_log.py append` in `skills/agent-fleet/scripts/`, each run with `python3`.
The rules and duties are in the Coordinator Role section of [Agent Fleet Coordination](../../../docs/specs/agent-fleet.md), and the requirements are R-FLEET-030 through R-FLEET-039.
All YAML is written and read with the in-repository YAML library (`skills/_lib/yaml_lite/`), so it stays inside that library's subset: block mappings and sequences, plain and quoted scalars, block scalars, and comments, with single-line flow collections read and rewritten in block style ([flow collection repair](../../../docs/specs/yaml-lite.md#flow-collection-repair)).
The field names under Budget Targets are illustrative, because the budget tools are not built in this skill.

## Durable State Formats

The coordinator keeps these durable files, and reads everything else live.

### Event Log

The event log is an append-only YAML list, with one quoted line per event carrying a UTC timestamp, the decision, and why.
It is written only by `python3 ~/.agents/skills/agent-fleet/scripts/event_log.py append [--fleet <fleet>] "text"` and by `seat_watch.py`, always under the shared lock.
The writer reads the clock before stamping, writes a temporary file and renames it into place, re-reads the file to validate it, and restores the previous content when validation fails.
The locking and rename come from the locked-file helper in the shared library folder `skills/_lib/`.
The file is `$XDG_STATE_HOME/leader-wake/<fleet>/event_log.yaml` (default `~/.local/state`), the coordinator's own state directory, not shared temporary storage.
When the log reaches `coordinator.event_log.max_entries` (default 2000), the writer renames it to `event_log.yaml.bak-<timestamp>-rotate` and starts a new one, and it keeps the last `backups.keep` backups (default 10).
Each native agent message the coordinator sends is logged here with its target, time, and topic.

```yaml
- "2026-12-11T09:30Z seat opened: lead-a implementer-1 (w1:p4); added to hang watch, backup taken"
- "2026-12-11T10:05Z landing: lead-a unit-7 to integration branch, 3 commits, gate passed; released heavy-run lane"
```

### Hang Watch List

The hang watch list is keyed by lead, with the herdr names each lead dispatches.
It lives beside the daemon policy at `$XDG_CONFIG_HOME/leader-wake/<fleet>/hang_watch.yaml` (default `~/.config`).
The list is the one bounded exception to the no-roster rule: it holds only the mapping from a name to the lead that dispatched it.
Every tick the daemon checks each name against the live herdr listing, flags a miss in `wake_log.yaml`, and drops the name through the writer after `hang_watch.miss_ticks` consecutive misses (default 3).
A lead's dispatch registers a name with `leader_wake_policy.py watch add <lead> <name>`, and `seat_watch.py` maps a new seat to a lead by workspace, matching the lead's `worker_workspace_id` in policy.
A seat herdr shows without a name is entered by its pane ID as `pane:<pane id>`, for example `leader_wake_policy.py watch add lead-a pane:wJ:p6`, and the daemon matches it against the live pane.
Every seat in the lead's `worker_workspace_id` is also tracked implicitly, listed or not, so the list is what brings in seats from other workspaces.
`leader_wake_policy.py watch add`, `watch remove`, and `watch show` are its one writer command.
Each edit takes the shared lock, writes a temporary file, copies the old file to `hang_watch.yaml.bak-<UTC timestamp>Z-<tag>`, validates the result, renames it into place, and keeps only the last `backups.keep` backups (default 10).
A watch entry is a seat, not a unit: it is removed only when the seat closes, never when its work lands.
A reused name stays, and a change of the seat's cwd or worktree needs no edit.
`watch remove` of a name the list does not hold changes nothing, takes no backup, and exits 0, so a close report that arrives after `seat_watch.py` logged the seat GONE is a logged no-op.

```yaml
lead-a:
  - implementer-1
  - reviewer-1
lead-b:
  - builder-1
```

### Budget Targets

Budget targets are per pool and per window, with reset times, and are re-checked each window.
Money and hard caps are set by the operator and only read by the coordinator.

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
The [Decision Log](../../../docs/specs/decision-log.md#rulings) specification gives each answered card a durable, append-only ruling number so that a ruling can be cited.
Each decision log has a log id, and a citation is `<log-id>:<number>` for a ruling or `<log-id>:<letter>` for a card.
The coordinator's own cards live in its per-user XDG decision log, whose log id is `coordinator`; a project's cards live in that project's log under its own id.
A ruling is valid only when its answer carries `--evidence`: a verbatim quote of the operator plus where and when it was given.
A ruling without a verbatim quote is not an operator ruling, and the caller is recorded for audit only.
When a project keeps a separate record repository, each ruling is also committed there, append-only and numbered, and the card's answer cites it in its `record` field.
The coordinator checks recorded rulings before asking again, with `decision-log list --status answered --search TEXT`.

### Host File Backups

Before changing any file on a host, the coordinator copies it next to itself as `<file>.bak-<timestamp>-<reason>`.
After the change, the coordinator validates the changed file, by parsing it or by running the service's own check, restores the backup when validation fails, and logs both the change and any restore.

## Timed Tools and Results

The hygiene count and seat watch run from systemd user timers, using the templates in `skills/agent-fleet/references/systemd/` that the operator copies to `$XDG_CONFIG_HOME/systemd/user/`, and the coordinator only reads their results.
The pace check and the early-reset check follow the same pattern but are not built in this skill.
Each tool logs its start and finish and writes its result file under `$XDG_STATE_HOME` (for example `leader-wake/<fleet>/hygiene.yaml` for the hygiene count).
A coordinator wake instance of the leader-wake daemon holds the duty schedule in policy (`schedule.duties`, with `every_minutes` or fixed `at` times, a `result_file`, and a `max_age_minutes`), including the three daily status-note times and the overnight `schedule.quiet_hours`.
A result older than `max_age_minutes` is a missed run, logged as missed and named in the next wake file.

## Built Tool Interfaces

These tools are built in the agent-fleet skill.

### Seat Watcher

`python3 ~/.agents/skills/agent-fleet/scripts/seat_watch.py --fleet <fleet> [--lease-minutes 30] [--poll-seconds 10] [--reconcile-seconds 60] [--retry-max-seconds 300]` runs for a bounded lease and exits, and a systemd user timer re-arms it.

- Input: the fleet, the lease length in minutes (default 30), the fallback poll interval in seconds (default 10), the reconcile interval in seconds while subscribed (default 60), and the longest wait between subscription retries in seconds (default 300).
- Event source: an `events.subscribe` request on herdr's socket API (`$HERDR_SOCKET_PATH`, else `$XDG_CONFIG_HOME/herdr/herdr.sock`) for `pane.created`, `pane.closed`, `pane.exited`, `pane.agent_detected`, and `workspace.closed`, made through the herdr skill's [event-stream client](../../herdr/references/event-stream.md).
  The schema has no `agent_started` event; `pane.agent_detected` is herdr's agent lifecycle event.
  The socket fallback follows `XDG_CONFIG_HOME`, so an alternate `XDG_CONFIG_HOME` also moves the socket unless `HERDR_SOCKET_PATH` is set.
- A closed pane, an exited pane, or a closed workspace logs each seat it held GONE with `; reason closed` or `; reason exited` appended, so a dead process stays distinct from a closed pane.
- A `pane.agent_detected` event with `released: true` logs the seat on that pane GONE at once with `; reason released`, followed by `(final status <status>)` when herdr sends one.
  The listing still shows a released agent for some seconds, so the watcher ignores that pane until the listing drops it, and a later `pane.exited` for the pane logs nothing more.
  Any other event, and every reconcile interval, diffs `herdr agent list` against the seats already known, so a missed event is caught once and never logged twice.
- Fallback: when the stream drops or the subscription fails, it prints a `seat-watch:` line to standard output, diffs the listing every poll interval, and retries the subscription after the poll interval, doubling up to the retry maximum; a resubscribe prints a line and diffs once.
- Output: appended event-log entries, and `watch add` or `watch remove` calls.
- Degraded states: losing the listing writes `DEGRADED seat-watch: herdr listing unavailable; <detail>` to the event log once, and falling back to polling writes `DEGRADED seat-watch: herdr events unavailable, polling the listing; <detail>` once; each writes a matching `RECOVERED` line once when it ends, and the daemon lists any still active as `degraded:` warnings in the next wake file.
- Start: it reconciles first, adding every unwatched named seat in each lead's `worker_workspace_id`, so a gap between runs loses no seat change.
- NEW seats are added under the lead whose `worker_workspace_id` matches the seat's workspace, and GONE seats are removed.
- A seat in no lead's workspace is logged as not watched, and lead and coordinator names are never watched.
- An unnamed seat, such as an xorc seat, gets no NEW or GONE event, because the watcher follows names only.
  It is covered only by its lead's worker workspace or by a hand-added `pane:<pane id>` entry, which the daemon drops after `hang_watch.miss_ticks` misses.
  A lead reports the pane ID of each unnamed seat when it opens, so the coordinator can add `pane:<pane id>`.
- Herdr outage: a failed listing, at start or while polling, prints a `seat-watch:` line, keeps the last known seats, and keeps polling and retrying the subscription; when herdr returns, the next diff logs the changes, and a run that started during the outage reconciles on its first listing.
- Failure: a missing or invalid policy is an `Error:` line and exit 1, and the timer re-arms it later; a run that did not happen is logged as missed.

### Repository Hygiene Counter

`python3 ~/.agents/skills/agent-fleet/scripts/repo_hygiene.py [--fleet <fleet>] [--branch-cap N] [--worktree-cap N] [--result <path>]` is read-only apart from its optional result file.

- Input: the declared repositories under `repos/<name>/` (with `--fleet`, every lead's work area from that fleet's policy) and a cap for branches and for worktrees.
- Method: `git for-each-ref refs/heads` for branches and `git worktree list` for worktrees, per repository, on every run.
- Output: YAML with a count, a cap, and an over-cap flag per repository; `--result` also writes it to that path, and a relative path is under `$XDG_STATE_HOME`.
- The lead deletes branches and worktrees; the coordinator only flags.
- Caps default to 20 branches and 20 worktrees, `coordinator.hygiene.branch_cap` and `worktree_cap` in policy override them, and `--branch-cap` and `--worktree-cap` override both.
- The shipped `coordinator-hygiene@.service` and `.timer` templates run it hourly and write `leader-wake/<fleet>/hygiene.yaml` under `$XDG_STATE_HOME`.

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

The lock is a tool a lead calls directly, not a request to the coordinator.

- Input: a lane name, the holder identity (lead and agent name), a requested lease length, and a reason.
- Output: granted with an expiry time, or queued with a position; renewing a lease needs the same holder identity, and a lease that is not renewed expires and frees the lane.
- The coordinator only arbitrates the queue order and may override a lease, and an override is logged in its event log.
- State: durable, so a restart keeps the holders and the queue.

### Budget Ledger and Pace Check

- Input: each pool's usage, read from its provider's usage command at the time of the check, the budget targets file, and the percentage thresholds in policy (`coordinator.budget`).
- Output: per pool, usage against the straight-line mark for the window, flagged over-pace or behind-pace, with a same-hour escalation for over-pace.
- Usage comes in whole-percent steps, so pace is measured against the straight line from the window start, never projected from an interval shorter than a few steps.
- Each run confirms `resets_at` against the reset the provider reports, and a mismatch is flagged in place of a pace result.

### Cross-Host Relay

- Input: a target host, a payload file path, and a short description.
- Output: an acknowledgment id returned by the receiving side; no acknowledgment means the relay is not receipt.
- Used for relaying a shared repository update to other hosts.

### Host Change Runbook Helper

- Input: a host, the file or service to change, the change, the leads whose seats are paused, and the client configurations that name the backend.
- Steps: pause seats, back up the file, change it, test it, resume seats, and align the context limit in every client configuration naming that backend.
- Output: a log of the steps and a restart count; after repeated restarts of a service, reset its failed state before starting it.

## Herdr Skill Follow-Up

The cursor kind's status-bar pattern was fixed in the herdr skill with the three-tier send fallback, so a new status bar reads as `unrecognized_chrome` and the sender falls back to the next tier.
Lead helpers send with `herdr_send.py prompt <target>` (tier 1), then `prompt <target> --tui <kind>` (tier 2) for kinds with a delivery profile; `--raw-fallback` (tier 3) is only a deliberate manual step.
The leader-wake daemon never uses `--raw-fallback`, and sends tier 2 only when the lead's kind has delivery mode `run`.
Native agent messaging is preferred where both sides support it, and `herdr_send.py` applies to pane sends.
Any further detail from the coordinator is still welcome, and it is a herdr-skill change outside this skill.

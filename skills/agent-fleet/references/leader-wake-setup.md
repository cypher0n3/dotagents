# Leader-Wake Daemon Setup

## Overview

This document describes how to install, configure, and operate the leader-wake daemon as a systemd user service.

## Installation Steps

The following steps install and configure the leader-wake daemon.

### Create Policy File

The fleet name comes from `--fleet <fleet>` or the `LEADER_WAKE_FLEET` environment variable.
The policy lives at `$XDG_CONFIG_HOME/leader-wake/<fleet>/policy.yaml` (default `~/.config`), and the hang watch list `hang_watch.yaml` sits beside it.
The daemon's `state.yaml`, `wake_log.yaml`, `event_log.yaml`, and the default result files live under `$XDG_STATE_HOME/leader-wake/<fleet>/` (default `~/.local/state`).

Use `leader_wake_policy.py` to seed the initial policy.
A new lead must start with its work area, an absolute path, which derives the name, the first of `lead`, `lead2`, `lead3`, and so on that no lead uses, the inbox (the work area's configured `layout.inbox`, by default `<work_area>/agent_files/_inbox/<name>`), and the `workspace_id` and `worker_workspace_id`, both the first of `w1`, `w2`, and so on that no lead uses.
No two leads may share a `worker_workspace_id`.
Renaming the lead with `set leads.0.name <name>` moves an inbox still at the derived default to the newly resolved inbox of that name; an inbox set by hand is kept.
Then set the remaining keys; set a derived `leads.0.*` key afterward only to override it:

```bash
export LEADER_WAKE_FLEET=<fleet>
python3 ~/.agents/skills/agent-fleet/scripts/leader_wake_policy.py set leads.0.work_area /path/to/your/project
python3 ~/.agents/skills/agent-fleet/scripts/leader_wake_policy.py set work.todos agent_files/_todos/todos.yaml
python3 ~/.agents/skills/agent-fleet/scripts/leader_wake_policy.py set gates.min_other_agents_working 3
python3 ~/.agents/skills/agent-fleet/scripts/leader_wake_policy.py set gates.running_review_max_agents 3
python3 ~/.agents/skills/agent-fleet/scripts/leader_wake_policy.py set evergreen.min_units 3
python3 ~/.agents/skills/agent-fleet/scripts/leader_wake_policy.py set stall.seconds 1800
python3 ~/.agents/skills/agent-fleet/scripts/leader_wake_policy.py set stall.hash_lines 20
python3 ~/.agents/skills/agent-fleet/scripts/leader_wake_policy.py set stall.evidence_lines 6
python3 ~/.agents/skills/agent-fleet/scripts/leader_wake_policy.py set prompting.cooldown_seconds 300
python3 ~/.agents/skills/agent-fleet/scripts/leader_wake_policy.py set prompting.max_prompts_per_hour 6
python3 ~/.agents/skills/agent-fleet/scripts/leader_wake_policy.py set prompting.backlog_review_seconds 21600
python3 ~/.agents/skills/agent-fleet/scripts/leader_wake_policy.py set prompting.duty_seconds 3600
python3 ~/.agents/skills/agent-fleet/scripts/leader_wake_policy.py set prompting.review_seconds 3600
python3 ~/.agents/skills/agent-fleet/scripts/leader_wake_policy.py set prompting.stuck_input_ticks 2
python3 ~/.agents/skills/agent-fleet/scripts/leader_wake_policy.py set prompting.wake_file_ttl_seconds 3600
python3 ~/.agents/skills/agent-fleet/scripts/leader_wake_policy.py set prompting.wake_file_retention_days 7
python3 ~/.agents/skills/agent-fleet/scripts/leader_wake_policy.py set log.max_entries 2000
python3 ~/.agents/skills/agent-fleet/scripts/leader_wake_policy.py set hang_watch.min_minutes_between_wakes 30
python3 ~/.agents/skills/agent-fleet/scripts/leader_wake_policy.py set hang_watch.miss_ticks 3
python3 ~/.agents/skills/agent-fleet/scripts/leader_wake_policy.py set backups.keep 10
python3 ~/.agents/skills/agent-fleet/scripts/leader_wake_policy.py set tick_seconds 600
```

The `leads` list holds one entry per lead the instance serves, and a list item is addressed by index (`leads.0`, `leads.1`).
The `todos` path is relative to each lead's `work_area`.

The `prompt` keys are optional overrides for the wake file and default to empty strings.
An empty key writes no text: the wake file carries a one-line pointer such as `Running review: see AGENTS.md "Handling a WAKE".`, and the fixed instructions live in the lead's `AGENTS.md` (see [`example-agents-md.md`](./example-agents-md.md)).
A set key is written in place of its pointer line, and `header` adds a first line above `WAKE: <reasons>`.
The `backlog-review` and `running-review` pointer lines, and the `no-idle-violation` section that `prompt.no_idle_violation` overrides, carry the short form of the skill's "No idleness" rule.
Multi-line override text is set from a file, one key at a time, with `python3 ~/.agents/skills/agent-fleet/scripts/leader_wake_policy.py set <key> --file <path>`, for example `python3 ~/.agents/skills/agent-fleet/scripts/leader_wake_policy.py set prompt.running_review --file running_review.txt`.
The values end up in the policy file in this shape and are written into the wake file, never into the one-line ping:

```yaml
prompt:
  header: ''
  verify_line: ''
  hourly_duties: ''
  running_review: |
    Skim each running agent's goal and recent output, and redirect an off-track goal.
  board_blocked: ''
  no_idle_violation: ''
work:
  statuses:
    - pending
    - in_progress
  assignee_kinds:
    - agent
```

A direct hand edit of the policy file is not a supported path, but the daemon validates it at start and on every reload, so an invalid edit never takes effect.

Validate the policy:

```bash
python3 ~/.agents/skills/agent-fleet/scripts/leader_wake_policy.py check
```

### Install the Systemd User Unit

The skill ships unit templates in `skills/agent-fleet/references/systemd/`, and the instance name is the fleet name.
The operator copies them to `$XDG_CONFIG_HOME/systemd/user/` (default `~/.config/systemd/user/`); no tool installs or enables them.
The daemon's template is `leader-wake@.service`:

```bash
mkdir -p ~/.config/systemd/user
cp ~/.agents/skills/agent-fleet/references/systemd/leader-wake@.service ~/.config/systemd/user/
```

Its core is the `ExecStart` line and the restart rules:

```ini
ExecStart=/usr/bin/env python3 %h/.agents/skills/agent-fleet/scripts/leader_wake.py --fleet %i
Restart=on-failure
RestartPreventExitStatus=78
```

Exit status 78 is a configuration-fatal stop and is not restarted.
Only one daemon runs per fleet: it holds an exclusive lock on `$XDG_STATE_HOME/leader-wake/<fleet>/daemon.lock` for its lifetime, and a second instance logs the conflict and exits 78.
On SIGTERM or SIGINT, as `systemctl --user stop` sends, the daemon logs `stopping` in `wake_log.yaml`, saves its state, and exits 0.

The daemon finds `herdr_send.py` and `decision_log.py` under a root holding `skills/<skill>/scripts/`, chosen in this order:

1. `--agents-root <path>`.
2. The `AGENTS_HOME` environment variable.
3. The checkout the running `leader_wake.py` belongs to, when its `skills/` holds both the herdr and decision-log skills, so a worktree uses its own copies.
4. `~/.agents`.

A missing tool under the chosen root is a configuration-fatal stop.
The daemon runs outside any pane, so it sends through `herdr_send.py` with `--external-caller`, `--from-role leader-wake`, and `--no-header`, where `--external-caller` skips only the `HERDR_ENV` check; do not set `HERDR_ENV` in the unit.
See the `--external-caller` rules under [Safe-Send Integration](../../../docs/specs/agent-fleet.md#safe-send-integration) and the exit-14 entry in the daemon exit code list.

Reload systemd user configuration:

```bash
systemctl --user daemon-reload
```

### Install the Outside Watchdog

The watchdog checks the daemon from outside it, every 5 minutes, and is installed beside the daemon's unit.
Like that unit, it is copied by the operator and is not started or enabled by any tool.
On Linux, copy the systemd user template service and timer, then enable the timer when you choose:

```bash
cp ~/.agents/skills/agent-fleet/references/systemd/leader-wake-watchdog@.service ~/.config/systemd/user/
cp ~/.agents/skills/agent-fleet/references/systemd/leader-wake-watchdog@.timer ~/.config/systemd/user/
systemctl --user daemon-reload
systemctl --user enable --now leader-wake-watchdog@<fleet>.timer
```

On macOS, copy `references/launchd/leader-wake-watchdog.plist` to `~/Library/LaunchAgents/leader-wake-watchdog.<fleet>.plist`, replace `FLEET` and `HOME`, and load it with `launchctl bootstrap gui/$(id -u)` when you choose.
No launchd unit ships for the daemon, so on macOS the watchdog is heartbeat-only and skips the daemon-down check, which its output and `leader_wake.py status` note as `daemon_check`.

Each run reads `state.yaml`, `wake_log.yaml`, and the daemon unit's state.
It raises one alert per episode when the heartbeat is older than its stale threshold, absent, or unreadable, or when the daemon is enabled but not running (`daemon-stale:<fleet>`), and when the daemon is running, enabled, or showing a fresh heartbeat and its herdr calls have failed for one outcome window (`herdr-unreachable:<fleet>`).
The stale threshold is the daemon's planned sleep, `tick_seconds` or its herdr backoff, which it records as `next_tick_due`, plus one tick interval, capped at one hour plus one tick.
The alert is a file `<key with _>_<stamp>.md` starting with `Key: <key>` in the policy's `operator_inbox`, else `coordinator.operator_inbox`, else a keyed card in the first lead's decision log.
On recovery it appends `RECOVERED <stamp>`, renames the file to end in `.closed`, and sends a recovered notification.
Herdr's own unit state never raises an alert; `leader_wake.py status` shows it as `herdr_unit`.
The watchdog never starts, stops, restarts, or signals the daemon or herdr, and exits 0 when healthy, 3 when any alert is open, and 1 on a bad fleet name or policy.

### Send Tiers

The daemon never uses `--raw-fallback`.
It sends tier 1, a plain `herdr_send.py prompt <lead>`, or tier 2, `prompt <lead> --tui <kind>`, when the lead's kind has a delivery profile with mode `run`.
Lead helpers send tier 1 first, then tier 2 for kinds with a delivery profile; tier 3, `--raw-fallback`, is only a deliberate manual step.
Native agent messaging is preferred where both sides support it, and `herdr_send.py` applies to pane sends.

### Start the Service

Start the service by hand (it is not enabled at login by default, per Q1):

```bash
systemctl --user start leader-wake@<fleet>.service
```

Check the service status:

```bash
systemctl --user status leader-wake@<fleet>.service
```

Enabling the service at login is an explicit operator choice, made separately with `systemctl --user enable leader-wake@<fleet>.service`.

## Coordinator Timers and Wake Instance

A coordinator wake instance is a daemon instance whose policy also has a `coordinator` object (name, inbox, operator inbox, urgent push command, optional budget percentages that default to 5, 15, and 2, and hygiene caps) and a `schedule` of duties.
Each timed duty runs from a systemd user timer under `$XDG_CONFIG_HOME/systemd/user/`, and the coordinator only reads the result files they write under `$XDG_STATE_HOME`; the daemon wakes the coordinator on the schedule.

The skill ships these templates in `skills/agent-fleet/references/systemd/`, to be copied by the operator like the daemon's unit:

- `coordinator-hygiene@.service` and `coordinator-hygiene@.timer`: an hourly oneshot that runs `repo_hygiene.py --fleet %i --result leader-wake/%i/hygiene.yaml`, which writes `leader-wake/<fleet>/hygiene.yaml` relative to `$XDG_STATE_HOME`.
- `coordinator-seat-watch@.service` and `coordinator-seat-watch@.timer`: a timer every 30 minutes (`OnCalendar=*:0/30`) that runs `seat_watch.py --fleet %i --lease-minutes 30`, so each run holds a 30-minute lease and the next one re-arms it.
  A run that starts while another watcher still holds the fleet's `seat-watch.lock` prints why and exits 3 without watching, so the unit shows as failed for that run.

```bash
cp ~/.agents/skills/agent-fleet/references/systemd/coordinator-* ~/.config/systemd/user/
systemctl --user daemon-reload
```

`repo_hygiene.py` defaults to caps of 20 branches and 20 worktrees, `coordinator.hygiene` in policy overrides them, and `--branch-cap` and `--worktree-cap` override both.
It counts each repository under `repos/` once: a linked worktree checked out there (its `.git` is a file) is counted in its repository's worktrees, not as a repository of its own.
It exits 0 when every repository is within its caps, 1 when a repository could not be counted or on any other error, and 3 when a repository is over a cap; the hygiene unit lists 3 in `SuccessExitStatus`, so an over-cap finding reaches the result file without failing the run.
This skill does not build the budget pace check or the early-reset check; the coordinator interfaces reference only mentions them.

Start a timer by hand with `systemctl --user start coordinator-hygiene@<fleet>.timer`; enabling it at login is a separate operator choice, as for the daemon.
A result file older than its duty's `max_age_minutes` is a missed run, logged in `wake_log.yaml` and named in the next wake file.
The coordinator's durable files each have one writer command, `event_log.py append` and `leader_wake_policy.py watch`, which take the shared lock, write through a temporary file, and keep the last `backups.keep` backups.

## Operation

The daemon is controlled through systemd and monitored through logs and state files.

### Checking Daemon Status

View current status:

```bash
systemctl --user status leader-wake@<fleet>.service
```

View recent logs:

```bash
journalctl --user -u leader-wake@<fleet>.service -n 50
```

Follow live logs:

```bash
journalctl --user -f -u leader-wake@<fleet>.service
```

Check the daemon's heartbeat, which it records in `state.yaml` at the end of every completed tick, a tick that ends in a skip included:

```bash
python3 ~/.agents/skills/agent-fleet/scripts/leader_wake.py status --fleet <fleet>
```

It prints YAML with `heartbeat`, `age_seconds`, `tick_seconds`, and `stale`, and exits 0 when the heartbeat is no older than its stale threshold, 3 when it is older, absent, or unreadable, and 1 on a malformed fleet name or a bad policy.
A daemon that resumes after a longer gap puts `heartbeat-stale: <age_seconds>` in that tick's `wake_log.yaml` entries and under `Warnings:` in its wake files.

### Desktop Notifications

The daemon sends one desktop notification for each operator card or alert it raises, and one when a missing-lead episode ends.
It uses `notify-send` on a freedesktop desktop (KDE Plasma, GNOME, Hyprland with mako), `osascript` on macOS, and a toast through `powershell.exe` under WSL.
The unit template sets `DBUS_SESSION_BUS_ADDRESS=unix:path=%t/bus` so a user service can reach the session bus.
Set `notify.desktop` to `auto` (the default), `on`, or `off`, `notify.urgency` to `low`, `normal`, or `critical`, and `notify.quiet_hours` to local `start` and `end` times:

```bash
python3 ~/.agents/skills/agent-fleet/scripts/leader_wake_policy.py set notify.desktop auto
```

Each result is an event-log line, `NOTIFY <key> sent`, `NOTIFY <key> failed: <detail>`, or `NOTIFY <key> skipped: <reason>`.
`leader_wake.py status` shows under `notify` the resolved mode, why `auto` resolved to off, and any active notifier degraded state.

### Reading Wake Files

Each delivered wake is a file at `<lead's inbox>/<timestamp>-wake.md` (by default `agent_files/_inbox/<lead>/`), announced to the lead by the one-line ping `WAKE <path>: <reason>, <reason>`, where the path is relative to the lead's work root.
The daemon sends the ping with `--no-header`, since the reserved `leader-wake` role and the `WAKE` prefix identify it, and the saved message still records the role, so the sweep by role still drops it.
The daemon still sweeps wake files with the old `-leader-wake-wake.md` suffix, since they also end in `-wake.md`.
The lead moves it to `_inbox/<lead>/read/` when drained.
The daemon moves unread wake files older than `prompting.wake_file_ttl_seconds` into `read/` and deletes read ones older than `prompting.wake_file_retention_days`.

### Reading Decision Log

The daemon logs every tick decision to `~/.local/state/leader-wake/<fleet>/wake_log.yaml`:

```bash
tail -50 ~/.local/state/leader-wake/<fleet>/wake_log.yaml
```

The log is a YAML list of entries with `time`, `decision`, `reasons`, `skip_reason`, `send`, `wake_file`, `warnings`, and `alarm`, and it rotates to `wake_log.1.yaml` at `log.max_entries`.
The `compacting-unverified` warning, for a lead kind with no `compacting` pattern, appears once per lead each time the daemon starts, not on every tick.
A pool-low warning in an entry means fewer than `evergreen.min_units` unstarted pool tasks exist on the board.

### Stuck-Input Cards

When a lead's input box holds the same unsubmitted draft for `prompting.stuck_input_ticks` ticks, the daemon calls `decision_log.py add --fleet <fleet> --key leader-wake:<fleet>:<lead>:stuck-input:<hash>`, and `close --fleet <fleet> --key ...` when the draft clears.
It sets `AGENT_WORK_ROOT` to the lead's work area for both calls, so they never fall back to the per-user log.
When the work area has no fleet log (`{root}/lead/decisions.yaml`, by default `agent_files/lead/decisions.yaml`) yet, the daemon first runs `decision_log.py init --fleet` once and logs it as `decision-log-init`; if that fails, it logs an error that names the command to run by hand.
A card closed because the draft changed says so in its reason, and a new card tracks the new draft; a card closed because the box emptied says the box is empty again.

### Reading the Event Log

The coordinator event log is `$XDG_STATE_HOME/leader-wake/<fleet>/event_log.yaml`, with one quoted YAML line per event stamped in UTC.
Only `event_log.py` and `seat_watch.py` write it, under the shared lock, and each append is validated and restored on failure.
At `coordinator.event_log.max_entries` (default 2000) it rotates to `event_log.yaml.bak-<timestamp>-rotate`, and the last `backups.keep` backups (default 10) are kept.
Append an event with `python3 ~/.agents/skills/agent-fleet/scripts/event_log.py append [--fleet <fleet>] "text"`.

### Modifying Policy

Change policy settings with `leader_wake_policy.py`:

```bash
python3 ~/.agents/skills/agent-fleet/scripts/leader_wake_policy.py set gates.min_other_agents_working 5
python3 ~/.agents/skills/agent-fleet/scripts/leader_wake_policy.py set tick_seconds 300
```

The daemon hot-reloads the policy at the next tick.
An invalid edit is rejected: the daemon keeps running on the last good policy and records the error in `wake_log.yaml`.
`python3 ~/.agents/skills/agent-fleet/scripts/leader_wake_policy.py set` refuses invalid values at write time, and the daemon refuses to start on an invalid policy.

View current policy:

```bash
python3 ~/.agents/skills/agent-fleet/scripts/leader_wake_policy.py show
```

Get a specific key:

```bash
python3 ~/.agents/skills/agent-fleet/scripts/leader_wake_policy.py get gates.min_other_agents_working
```

### Upgrade Note: No Idleness

The default wake prompts now carry the short form of the skill's "No idleness" rule, and kickoff seeds new leads with it.
An existing policy keeps its old text in every `prompt.*` key it already sets, until that key is cleared with `python3 ~/.agents/skills/agent-fleet/scripts/leader_wake_policy.py set prompt.<key> ''`.
Run `python3 ~/.agents/skills/agent-fleet/scripts/leader_wake_policy.py prompt` to see the text a wake file now carries.

### Stopping the Service

Stop the daemon:

```bash
systemctl --user stop leader-wake@<fleet>.service
```

Disable automatic start, if it was enabled:

```bash
systemctl --user disable leader-wake@<fleet>.service
```

### Troubleshooting

If the service fails to start:

1. Check policy validation: `python3 ~/.agents/skills/agent-fleet/scripts/leader_wake_policy.py check`
2. Check herdr is running: `herdr status`
3. Check logs: `journalctl --user -u leader-wake@<fleet>.service -n 100`
4. Verify work area path exists and is accessible
5. Verify todos board file exists at the configured path
6. If the status shows exit status 78, the daemon stopped on a configuration-fatal error (for example a missing tool path, an invalid policy, or a herdr skill without `--external-caller`) and systemd will not restart it; fix the cause from the journal, then start it again

If herdr is down, the daemon keeps running: it skips ticks with exponential backoff up to one hour, logs each skip, and resumes normal ticking, with a fresh startup sweep, once herdr returns.
If the lead is missing, the daemon likewise skips and retries until the lead returns.
If prompts are not delivered:

1. Check wake preconditions in the logs
2. Verify lead agent is in herdr workspace: `herdr agent list`
3. Check cooldown and rate-limit settings; a wake with a hang reason (`stall-likely` or `blocked`) skips `prompting.max_prompts_per_hour`, because `hang_watch.min_minutes_between_wakes` already paces it
4. Test manual prompt: `python3 ~/.agents/skills/herdr/scripts/herdr_send.py check lead`

If prompts are delivered but ignored:

1. Check lead agent's input box is empty
2. Verify lead is not compacting
3. Check wake log for `herdr_send.py` exit codes and outcomes (see Leader-Wake Daemon section in [Agent Fleet Coordination](../../../docs/specs/agent-fleet.md) for exit code meanings and required operator actions)
4. Test wake reason evaluation: `python3 ~/.agents/skills/agent-fleet/scripts/leader_wake_policy.py prompt`

## State Management

Daemon state at `~/.local/state/leader-wake/<fleet>/state.yaml` tracks:

- Per-agent output hashes for stall detection, keyed by agent name with a pane-ID fallback, computed after removing each kind's `stall_ignore` patterns
- Last cadence timestamps for periodic reasons
- Cooldown expiry
- Rate-limit window

The state file is loaded at daemon start, so cooldown, rate-limit, and cadence clocks survive restarts, and agents herdr no longer lists are dropped.
A change of a lead's `work_area` or `name` on reload resets that lead's state.
The state file is automatically managed by the daemon.
Do not edit it manually.

## Policy Schema

See `skills/agent-fleet/references/policy-schema.yaml` for the policy as a JSON Schema document, including the list of supported keywords that defines the validator subset.

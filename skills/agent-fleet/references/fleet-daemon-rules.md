# Fleet Daemon Rules

## Fleet Monitor Daemon

The fleet monitor watches the fleet through herdr and prompts a captain only when conditions say it should act.
Detection is deterministic, and every prompt tells the captain to verify before acting.

- `fleet_monitor.py` is the daemon.
  One tick reads the fleet, evaluates wake conditions, maybe delivers one prompt, and always logs the decision.
  `fleet_monitor_policy.py` (show, get, set, prompt, check) is the one validating writer for the policy: never edit `policy.yaml` by hand.
  `set` takes one or more KEY VALUE pairs and applies them all or none.
- Both take `--fleet <name>` or `FLEET_MONITOR_FLEET`, and everything the daemon owns is per fleet, so several fleets share a host.
- Policy validation runs on `set`, at daemon start (an invalid policy fails fast), and on hot reload (an invalid edit is rejected, the daemon keeps the last good policy, and `wake_log.yaml` records the error).
- The policy `captains` list holds one entry per captain (`name`, `work_area`, `inbox`, `workspace_id`, `worker_workspace_id`, and optional `workspace_label` and `worker_workspace_label`), addressed by index such as `captains.0.name`.
  Each captain gets its own wake evaluation, state, cooldown, and rate limit.
  A reload that changes a captain's `work_area` or `name` resets that captain's state.
- Files: policy at `~/.config/agent-fleet/fleets/<fleet>/policy.yaml`; `state.yaml` and `wake_log.yaml` under `~/.local/state/fleet-monitor/<fleet>/`.
  The unit is `fleet-monitor@<fleet>.service`, started by hand and not enabled at login by default.
  Fleet setup never installs or enables it.
- State (cooldown and rate-limit clocks, cadence timestamps) survives restarts, so a restart never causes an early repeated wake.

### Wake Preconditions

All must hold before a wake is delivered.

- The captain's herdr state is `idle`, `done`, or `working`; any other state skips as `captain-<state>`.
  A working captain is woken like an idle one, since its agent queues or steers the wake line itself.
- The captain's input box is empty.
- The captain is not compacting: its kind's `compacting` pattern does not match the pane tail, or herdr reports no compacting state.
  A kind with neither is treated as not compacting, and the log entry records `compacting-unverified`.
- At least one wake reason fires.
- `prompting.cooldown_seconds` and `prompting.max_prompts_per_hour` allow it.
  A wake carrying a hang reason (`stall-likely` or `blocked`) is exempt from the hourly cap, since `hang_watch.min_minutes_between_wakes` limits those wakes.

### Wake Reasons

Wake triggers are in [Fleet Rules](fleet-rules.md#wake-triggers).

- Actionable work is a task with a status in `work.statuses` (default `pending` and `in_progress`) and an assignee kind in `work.assignee_kinds` (default `agent`); blocked tasks are never actionable.
  Only `pending` tasks are ready for dispatch.
- `stall-likely: <agent>`: a working pane's output tail is unchanged for `stall.seconds` (default 1800) after removing its kind's `stall_ignore` patterns.
- `blocked: <agent>`: herdr reports `blocked`, or an idle or done pane matches its kind's `blocked_pattern`.
- `stuck-input` is never a wake reason: an unchanged draft held for `prompting.stuck_input_ticks` opens one decision-log card, closed when the input box empties.
- When a `work-pending` wake repeats with no increase in running workers, the entry carries `alarm: under-dispatch`.
- The policy schema is `policy-schema.yaml` in this folder.

### Tick Log

`wake_log.yaml` is a YAML list, newest last, one entry per captain per tick.
Empty keys are left out.
The keys are `time`, `captain`, `decision` (`wake`, `skip`, or `error`), `reasons`, `skip_reason`, `send` (exit code, `kept`, and `tier`), `wake_id`, `delivery_form` (`inline` or `file`), `wake_file`, `warnings`, `alarm`, and `focused`.

- Past `log.max_entries` the log rotates to `wake_log.1.yaml`.
  A log that does not parse is renamed `wake_log.bad-<UTC timestamp>.yaml`, and a new one starts with an `error` entry naming it.
- Warnings include `watch-miss: <name>`, `watch-drop: <name>` (after `hang_watch.miss_ticks` misses, default 3), `hang-batched`, `<duty>: missed`, `heartbeat-stale: <age_seconds>`, `ambiguous-captain: <n> matches`, and `degraded: <component>: <what>`.
- `captain-missing` entries name the cause: `herdr agent name <name> not found in workspace <id>`.
  Run `herdr agent rename <pane> <name>` on the captain's pane, or update `captains[].name`.
- After a lost name or a herdr restart the daemon renames each seat back itself and warns `seat-name-restored: <name> on <pane>`.
  A `seat-name-unrestored: <name>: <why>` warning, also in the event log once per episode, means it found no single unnamed pane for that seat; find the pane and run `herdr agent rename <pane> <name>`.
- Skips `input-not-empty` and `input-unverified:<why>` mean the captain's input box was not safe to prompt; the daemon retries next tick.

### Failure Classes

- Skip: log it, do not consume the cooldown, retry next tick.
- Backoff: herdr is unreachable.
  The daemon skips ticks and retries with a delay that starts at `tick_seconds` and doubles up to 3600 seconds, sending and sweeping nothing.
  On the first good read it resets, reruns the startup sweep, and re-baselines stall clocks so downtime is not read as a stall.
  A `herdr` call over 30 seconds counts as unreachable; a `herdr_send.py` or decision-log call over 120 seconds is killed and logged as exit 124, a skip.
- Config-fatal: the daemon logs the error and exits 78.
  The unit sets `RestartPreventExitStatus=78`, so systemd leaves it stopped and the error stays in the journal.
  Other unexpected exits restart under `Restart=on-failure`.
- A stop signal (SIGTERM or SIGINT) lets the send under way finish, wakes no further captain, logs `stopping: <signal>`, saves state, and exits 0.
- Degraded states (herdr backoff, no fleet decision log for a captain, seat watcher without a subscription) write `DEGRADED <component>: <what>; <detail>` to the event log when they start and `RECOVERED <component>: <what>` when they end.
  Active ones show in the next wake under `Warnings:`.

### `herdr_send.py` Exit Codes

A failed delivery never consumes the cooldown; the codes' meanings are in the herdr skill's Safe Sends reference, and the daemon acts as follows.

- 0: the cooldown starts.
- 2: config-fatal.
- 10: a missing TUI profile is config-fatal; other cases drop the saved wake, log a skip, and retry.
  Check the captain pane for stuck input.
- 11: skip and retry.
  Refer the dialog to the operator; never answer another agent's blocked dialog.
- 12: skip and retry; the daemon never passes `--disable-working`.
- 13: a missing captain or target is a skip with a `captain-missing` entry, retried with backoff.
  A message another caller dropped or expired (`result: dead`) is a skip with nothing to drop.
  An ambiguous target, wrong kind, agent-owned `run` target, or own pane is config-fatal: fix the target name in the policy.
- 14: config-fatal, because the daemon always passes `--external-caller`, so the installed herdr skill is too old; never set `HERDR_ENV` in the unit.
- 20: skip and retry; a persistent failure becomes backoff.
- 21: config-fatal, since the line is a fixed template and this means a daemon defect or changed herdr skill.
- Any other code, such as 1 from a crash or a negative signal code: skip, log the code, and retry.

## Hang Watch and Seat Watch

- The hang watch list is `~/.config/agent-fleet/fleets/<fleet>/hang_watch.yaml`, keyed by captain, holding herdr names or `pane:<id>`.
  The daemon automatically watches every live non-captain seat in each of the captain's worker workspaces; no hand-kept entry is needed for one.
  Use `fleet_monitor_policy.py watch add <captain> <name>` only for seats outside that workspace, and rename an existing manual entry when relaunching its agent.
  A watcher's designed idleness is not a hang, though a missing pane or stopping mid-task is; watch an on-call agent only while running.
- `seat_watch.py` subscribes to herdr seat events, reconciles with a full `herdr agent list` diff every 60 seconds, and polls every 10 seconds when the stream drops.
  It reports a seat gone with its reason (`closed`, `exited`, or `released`), or after `hang_watch.miss_ticks` listings without it.
  It runs for a lease (default 30 minutes) from a timer, holds `~/.local/state/fleet-monitor/<fleet>/seat-watch.lock`, and maps a new seat to a captain by workspace.
  A second watcher finding the lock held prints an error and exits 3.
  It exits 0 after a lease and 1 on a bad fleet name or policy.
- `repo_hygiene.py` counts branches and worktrees per declared repository against a cap (`quartermaster.hygiene`, default 20 each).
  It is read-only and exits 0, 3 when over cap, or 1 when a count fails.

## Heartbeat

- The daemon writes `heartbeat` and `next_tick_due` to `state.yaml` at the end of every completed tick, including a tick that skipped.
- The stale threshold is the planned sleep (at least `tick_seconds`, at most 3600 seconds) plus one `tick_seconds`; without `next_tick_due` it is two tick intervals.
- `fleet_monitor.py status --fleet <name>` prints `heartbeat`, `age_seconds`, `tick_seconds`, and `stale`.
  It exits 0 when fresh, 3 when stale, absent, or unreadable, and 1 on a bad fleet name or policy.
- A daemon resuming after a silent gap puts `heartbeat-stale: <age_seconds>` under `Warnings:` in its first wake.

## Outside Watchdog

`fleet_monitor_watchdog.py` runs from the platform scheduler, one job per fleet, and never restarts, stops, or signals the daemon or herdr.

- Linux runs it every 5 minutes from a systemd user template, `fleet-monitor-watchdog@<fleet>.service` and `.timer`.
  macOS uses launchd user agents.
  Windows has no built template, so the watchdog there checks the heartbeat only and says so.
- A fleet is stale when the heartbeat is older than the threshold, absent, or unreadable, or when the daemon is enabled but not running.
  Where the platform cannot be queried, the watchdog checks the heartbeat only and notes that the check is skipped.
- It raises an alert file keyed `daemon-stale:<fleet>`, or `herdr-unreachable:<fleet>` when the daemon runs but herdr stays unreachable for one outcome window, one per episode.
  The file goes in the policy's `operator_inbox`, else the `operator_inbox` of a configured quartermaster or, by default, of the admiral, else a card in the first captain's decision log.
  An open alert file is one whose name starts with the key and does not end in `.closed`.
- On recovery it appends `RECOVERED <stamp>`, renames the file to end in `.closed`, writes `RECOVERED fleet-monitor: heartbeat` to the event log, and sends one notification.
- It exits 0 when healthy, 3 when any alert is open, and 1 on a bad fleet name or policy.

## Desktop Notifications

- The daemon and watchdog send one desktop notification when they raise an operator card or alert, once per episode, and one `recovered` notification when it ends.
  The card stays the record.
  A notifier failure never blocks the card; the first failure of an episode writes `DEGRADED notifier: ...`, and the end writes `RECOVERED notifier: ...`.
  Each result is an event-log line, `NOTIFY <key> sent`, `NOTIFY <key> failed: <detail>`, or `NOTIFY <key> skipped: <reason>`.
- The `notify` policy keys, including the note limits and quiet-hour rules under `notify.notes`, are in `policy-schema.yaml`.
- A systemd user service has no session bus by default, so the unit templates set `DBUS_SESSION_BUS_ADDRESS=unix:path=%t/bus`; launchd agents need none.
- `fleet_notify.py note` writes a decision-log question card first (owner `operator`, key `note:<fleet>:<sender>:<stamp>`), then notifies; a failed notification never removes the card.
  Exit 0: shown.
  4: the card was written but the note was not shown, with a reason.
  1: a check refused the note, and nothing was shown.
  2: the parser refused the command, and nothing was written.

## Installed Units

A fleet folder still at the old `~/.config/fleet-monitor/<fleet>/` moves to `~/.config/agent-fleet/fleets/<fleet>/` when a fleet command adopts it, and the command prints a `Note:`.
The next command finishes or undoes an interrupted move.
If the move keeps failing, finish it by hand as [Fleet Monitor Setup](fleet-monitor-setup.md#macos-user-agents) describes.

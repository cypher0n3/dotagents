# Fleet Monitor Daemon Setup

## Overview

This document gives the steps to install, start, check, read, and stop the fleet-monitor daemon and its watchdog and quartermaster jobs as systemd or launchd user services.
For the fleet monitor rename, follow [Replacing an Old Leader-Wake Install](migrate-leader-wake.md).

The rules behind these steps live in the daemon rules reference:

- [Fleet Monitor Daemon](fleet-daemon-rules.md#fleet-monitor-daemon): policy validation, wake reasons and preconditions, failure classes, `herdr_send.py` exit codes, `wake_log.yaml` keys, stuck-input cards, and the state kept across restarts.
- [Heartbeat](fleet-daemon-rules.md#heartbeat) and [Outside Watchdog](fleet-daemon-rules.md#outside-watchdog): the heartbeat, its stale threshold, and the outside watchdog's alerts and exit codes.
- [Desktop Notifications](fleet-daemon-rules.md#desktop-notifications): the `notify` policy keys, the event-log result lines, and notifier failures.
- [Quartermaster Interfaces](quartermaster-interfaces.md): the event log, the hang watch list, and the timed tools and their results.

## Paths

The fleet name comes from `--fleet <fleet>` or the `FLEET_MONITOR_FLEET` environment variable.

- Policy: `$XDG_CONFIG_HOME/agent-fleet/fleets/<fleet>/policy.yaml` (default `~/.config`), with the hang watch list `hang_watch.yaml` beside it.
- State: `state.yaml`, `wake_log.yaml`, `event_log.yaml`, and the default result files under `$XDG_STATE_HOME/fleet-monitor/<fleet>/` (default `~/.local/state`).
- Policy schema: `skills/agent-fleet/references/policy-schema.yaml`.

## Install

Write the policy first, then copy the jobs for your platform: the systemd user units on Linux, or the [macOS user agents](#macos-user-agents).
No tool installs, starts, or enables a job.

### Create the Policy

Start each captain with its work area, an absolute path.
That fills in the captain's name, the first of `captain`, `captain2`, and so on that no captain uses; its inbox, the work area's `layout.inbox`, by default `<work_area>/agents/<name>/_inbox`; and its `workspace_id` and `worker_workspace_id`, each the first of `w1`, `w2`, and so on that no captain uses.
No two captains may share a `worker_workspace_id`.
Renaming the captain with `set captains.0.name <name>` moves an inbox still at the derived default to the inbox of the new name; an inbox set by hand is kept.
Set a derived `captains.0.*` key afterward only to override it, then set the remaining keys:

```bash
export FLEET_MONITOR_FLEET=<fleet>
python3 ~/.agents/skills/agent-fleet/scripts/fleet_monitor_policy.py set captains.0.work_area /path/to/your/project
python3 ~/.agents/skills/agent-fleet/scripts/fleet_monitor_policy.py set work.todos agents/_data/todos.yaml
python3 ~/.agents/skills/agent-fleet/scripts/fleet_monitor_policy.py set gates.min_other_agents_working 1
python3 ~/.agents/skills/agent-fleet/scripts/fleet_monitor_policy.py set evergreen.min_units 3
python3 ~/.agents/skills/agent-fleet/scripts/fleet_monitor_policy.py set stall.seconds 1800
python3 ~/.agents/skills/agent-fleet/scripts/fleet_monitor_policy.py set stall.hash_lines 20
python3 ~/.agents/skills/agent-fleet/scripts/fleet_monitor_policy.py set stall.evidence_lines 6
python3 ~/.agents/skills/agent-fleet/scripts/fleet_monitor_policy.py set prompting.cooldown_seconds 300
python3 ~/.agents/skills/agent-fleet/scripts/fleet_monitor_policy.py set prompting.max_prompts_per_hour 6
python3 ~/.agents/skills/agent-fleet/scripts/fleet_monitor_policy.py set prompting.duty_seconds 3600
python3 ~/.agents/skills/agent-fleet/scripts/fleet_monitor_policy.py set prompting.stuck_input_ticks 2
python3 ~/.agents/skills/agent-fleet/scripts/fleet_monitor_policy.py set prompting.wake_file_ttl_seconds 3600
python3 ~/.agents/skills/agent-fleet/scripts/fleet_monitor_policy.py set prompting.wake_file_retention_days 7
python3 ~/.agents/skills/agent-fleet/scripts/fleet_monitor_policy.py set log.max_entries 2000
python3 ~/.agents/skills/agent-fleet/scripts/fleet_monitor_policy.py set hang_watch.min_minutes_between_wakes 30
python3 ~/.agents/skills/agent-fleet/scripts/fleet_monitor_policy.py set hang_watch.miss_ticks 3
python3 ~/.agents/skills/agent-fleet/scripts/fleet_monitor_policy.py set backups.keep 10
python3 ~/.agents/skills/agent-fleet/scripts/fleet_monitor_policy.py set tick_seconds 600
```

The `captains` list holds one entry per captain, addressed by index (`captains.0`, `captains.1`), and the `todos` path is relative to each captain's `work_area`.
Set `quartermaster` and `coordinator_inbox` together in one call, as [Optional Hierarchy and Role Resolution](fleet-rules.md#optional-hierarchy-and-role-resolution) requires:

```bash
python3 ~/.agents/skills/agent-fleet/scripts/fleet_monitor_policy.py set captains.0.quartermaster NAME captains.0.quartermaster_inbox PATH
```

The `prompt.*` keys are optional overrides of the wake body's pointer lines, and the fixed instructions live in the captain's `AGENTS.md` (see [`example-agents-md.md`](./example-agents-md.md)).
Set multi-line text from a file, one key at a time, and print the text a wake body carries:

Only low work with an idle captain, independent hourly duties, and hang reasons trigger captain wakes; see [Wake Triggers](fleet-rules.md#wake-triggers).
Old review cadence and running-review threshold settings load but policy `check` and the daemon log report them as ignored.

```bash
python3 ~/.agents/skills/agent-fleet/scripts/fleet_monitor_policy.py set prompt.running_review --file running_review.txt
python3 ~/.agents/skills/agent-fleet/scripts/fleet_monitor_policy.py prompt
```

An existing policy keeps the text of every `prompt.*` key it already sets, so it does not pick up a newer default, such as the short "No idleness" rule, until you clear the key with `set prompt.<key> ''`.

Validate the policy:

```bash
python3 ~/.agents/skills/agent-fleet/scripts/fleet_monitor_policy.py check
```

### Install the Systemd User Units

The templates are in `skills/agent-fleet/references/systemd/`, and each instance name is the fleet name.
Copy them to `$XDG_CONFIG_HOME/systemd/user/` (default `~/.config/systemd/user/`).
The units must see the same `XDG_STATE_HOME` as your shell; when the shell sets it, run `systemctl --user import-environment XDG_STATE_HOME` or set it in the unit.
The units must also use the same `XDG_CONFIG_HOME` as the running herdr server; when they differ, set `HERDR_SOCKET_PATH` in the unit to the server's socket.
Never set `HERDR_ENV` in a unit; the daemon sends as an external caller, as [Safe-Send Integration](fleet-rules.md#safe-send-integration) describes.

Copy the daemon and the outside watchdog:

```bash
mkdir -p ~/.config/systemd/user
cp ~/.agents/skills/agent-fleet/references/systemd/fleet-monitor@.service ~/.config/systemd/user/
cp ~/.agents/skills/agent-fleet/references/systemd/fleet-monitor-watchdog@.service ~/.config/systemd/user/
cp ~/.agents/skills/agent-fleet/references/systemd/fleet-monitor-watchdog@.timer ~/.config/systemd/user/
```

For a quartermaster wake instance, a policy with a `quartermaster` object and a `schedule` of duties, also copy the hygiene and seat-watch services and timers:

```bash
cp ~/.agents/skills/agent-fleet/references/systemd/quartermaster-* ~/.config/systemd/user/
```

Then reload the user manager:

```bash
systemctl --user daemon-reload
```

The daemon finds `herdr_send.py` and `decision_log.py` under the first of `--agents-root <path>`, `$AGENTS_HOME`, the checkout `fleet_monitor.py` belongs to when its `skills/` holds both the herdr and decision-log skills, and `~/.agents`.
A tool missing from that root stops the daemon with exit status 78.

## Start and Enable

Start the daemon by hand, and start the watchdog timer:

```bash
systemctl --user start fleet-monitor@<fleet>.service
systemctl --user enable --now fleet-monitor-watchdog@<fleet>.timer
```

For a quartermaster wake instance, start its timers too:

```bash
systemctl --user start quartermaster-hygiene@<fleet>.timer
systemctl --user start quartermaster-seat-watch@<fleet>.timer
```

Starting a job at login is a separate choice, made with `systemctl --user enable` on the service or timer, for example `systemctl --user enable fleet-monitor@<fleet>.service`.

## macOS User Agents

The templates in `references/launchd/` cover `fleet-monitor`, `fleet-monitor-watchdog`, `quartermaster-hygiene`, and `quartermaster-seat-watch`, with labels `<job>.<fleet>`.
[Outside Watchdog](fleet-daemon-rules.md#outside-watchdog) gives their schedules, their restart rules, and the daemon's `--launchd` flag.
A Mac test confirmed job PATH resolution, launchctl exit 113 and the `state =` parse, the BSD sed and plutil render loop, and the start, stop, kill, exit 78, and watchdog lifecycle.
THETA also captured a successful print with `state = SIGTERMed` during an unload.
A valid outer state means the service is loaded: only `running` means running, and any other value, including `SIGTERMed` or `xpcproxy`, means not running; failed or malformed queries remain unknown.
Other launchd behavior is unverified.
Interval firings can be missed while the Mac sleeps or the job is already running, so check result freshness after a gap.

Render the plists outside `~/Library/LaunchAgents`, for example beside the fleet's policy.
The loop takes the XDG directories from your shell, so the jobs use the same `XDG_CONFIG_HOME` as a herdr server started from it; when they differ, set `HERDR_SOCKET_PATH` in the job to the server's socket.
A fleet folder still at the old `~/.config/fleet-monitor/<fleet>/` moves to `~/.config/agent-fleet/fleets/<fleet>/` when an operational or mutation command explicitly adopts it.
On macOS, the move rebinds loaded jobs to their new plist paths and permits one normal RunAtLoad run for an originally idle job before it returns to idle; [Installed Units](fleet-daemon-rules.md#installed-units) describes state checks, preflight refusals, and recovery.

```bash
set -eu
fleet=example
config_home="${XDG_CONFIG_HOME:-$HOME/.config}"
state_home="${XDG_STATE_HOME:-$HOME/.local/state}"
data_home="${XDG_DATA_HOME:-$HOME/.local/share}"
cache_home="${XDG_CACHE_HOME:-$HOME/.cache}"
jobs="$config_home/agent-fleet/fleets/$fleet/launchd"
fleet_state="$state_home/fleet-monitor/$fleet"
mkdir -p "$jobs" "$fleet_state"
plist_value() {
  printf '%s' "$1" | sed -e 's/&/\&amp;/g' -e 's/</\&lt;/g' -e 's/>/\&gt;/g' -e 's/\\/\\\\/g' -e 's/[&|]/\\&/g'
}
home_value=$(plist_value "$HOME")
fleet_value=$(plist_value "$fleet")
config_value=$(plist_value "$config_home")
state_value=$(plist_value "$state_home")
data_value=$(plist_value "$data_home")
cache_value=$(plist_value "$cache_home")
for job in fleet-monitor fleet-monitor-watchdog quartermaster-hygiene quartermaster-seat-watch; do
  sed -e "s|@HOME@|$home_value|g" -e "s|@FLEET@|$fleet_value|g" \
      -e "s|@CONFIG_HOME@|$config_value|g" -e "s|@STATE_HOME@|$state_value|g" \
      -e "s|@DATA_HOME@|$data_value|g" -e "s|@CACHE_HOME@|$cache_value|g" \
      "$HOME/.agents/skills/agent-fleet/references/launchd/$job.plist" > "$jobs/$job.$fleet.plist"
  plutil -lint "$jobs/$job.$fleet.plist"
done
```

For a checkout outside `~/.agents`, adjust the template script paths before running the loop.
Never set `HERDR_ENV`; the daemon sends as an external caller.
Bootstrap only the jobs you want, after every plist passes lint, then check the daemon and read its log:

```bash
launchctl bootstrap "gui/$(id -u)" "$jobs/fleet-monitor.$fleet.plist"
launchctl bootstrap "gui/$(id -u)" "$jobs/fleet-monitor-watchdog.$fleet.plist"
# Quartermaster fleets only:
launchctl bootstrap "gui/$(id -u)" "$jobs/quartermaster-hygiene.$fleet.plist"
launchctl bootstrap "gui/$(id -u)" "$jobs/quartermaster-seat-watch.$fleet.plist"
launchctl print "gui/$(id -u)/fleet-monitor.$fleet"
python3 "$HOME/.agents/skills/agent-fleet/scripts/fleet_monitor.py" status --fleet "$fleet"
tail -n 100 "$fleet_state/fleet-monitor.stderr.log"
```

To start a job at login, keep only the plists you chose in `~/Library/LaunchAgents/<job>.<fleet>.plist`; bootstrap those paths to start now, or leave them for the next login.
To move a job between locations, boot its label out first, and never load two daemon instances for one fleet.
`launchctl bootout` returns before the job is gone, so wait until `launchctl print` no longer finds it before you bootstrap again.
This wait uses `/bin/sh` and BSD tools, gives up after 10 tries, and names the label that stayed loaded:

```sh
fleet=example
jobs="${XDG_CONFIG_HOME:-$HOME/.config}/agent-fleet/fleets/$fleet/launchd"
job=fleet-monitor
label="gui/$(id -u)/$job.$fleet"
launchctl bootout "$label"
tries=0
while launchctl print "$label" >/dev/null 2>&1; do
  tries=$((tries + 1))
  if [ "$tries" -ge 10 ]; then
    echo "launchctl bootout left $label loaded" >&2
    exit 1
  fi
  sleep 1
done
launchctl bootstrap "gui/$(id -u)" "$jobs/$job.$fleet.plist"
```

To stop a job and keep it unloaded, run the same bootout, then remove its login plist.
After fixing a configuration-fatal cause shown in stderr, start a daemon that is still loaded with `launchctl kickstart "gui/$(id -u)/fleet-monitor.$fleet"`.

When a folder move hands a job to its helper and the helper fails, the move is put back and the next fleet tool writes `Note: could not finish moving ...`.
The manual fallback below supports only loaded jobs that are running and enabled; it refuses loaded idle or disabled jobs before any unload or folder move.
For a loaded idle job, use an operational fleet command so the maintained mover can perform the permitted RunAtLoad run and verify its return to idle at the new plist path.
An unreadable state also stops this fallback; only an explicit missing-service reply means unloaded.
The commands run in a subshell, so a stop ends the subshell and never the terminal.
Each attempted unload is recorded before calling bootout, since a failed or interrupted call may still unload its job.
On failure, restoration leaves an already running job alone, waits within the same bound for a terminating job to disappear, then bootstraps it from the old folder before the move or the new one after it.
An unreadable state, exhausted wait, or failed bootstrap reports that restoration failed:

```sh
(
set -eu
fleet=example
config="${XDG_CONFIG_HOME:-$HOME/.config}"
old="$config/fleet-monitor/$fleet"
new="$config/agent-fleet/fleets/$fleet"
domain="gui/$(id -u)"
disabled=$(launchctl print-disabled "$domain")
running=""
for plist in "$old"/launchd/*.plist; do
  label=$(basename "$plist" .plist)
  [ -f "$plist" ] || continue
  if state=$(launchctl print "$domain/$label" 2>&1); then
    case "$disabled" in *"\"$label\" => disabled"*|*"\"$label\" => true"*)
      echo "$label is loaded and disabled; use the fleet tool" >&2
      exit 1 ;;
    esac
    if printf '%s\n' "$state" | grep -q "$(printf '^\tstate = running$')"; then
      running="$running $label"
    else
      echo "$label is loaded but not running; use the fleet tool" >&2
      exit 1
    fi
  else
    code=$?
    if [ "$code" -ne 113 ] || ! printf '%s\n' "$state" | grep -q 'Could not find service'; then
      echo "cannot read $label; use the fleet tool" >&2
      exit 1
    fi
  fi
done
attempted=""
from="$old"
restore() {
  failed=0
  for done in $attempted; do
    tries=0
    while :; do
      if state=$(launchctl print "$domain/$done" 2>&1); then
        if printf '%s\n' "$state" | grep -q "$(printf '^\tstate = running$')"; then break; fi
      else
        code=$?
        if [ "$code" -eq 113 ] && printf '%s\n' "$state" | grep -q 'Could not find service'; then
          if ! launchctl bootstrap "$domain" "$from/launchd/$done.plist"; then
            echo "could not restore $done from $from" >&2
            failed=1
          fi
        else
          echo "cannot read $done during restoration" >&2
          failed=1
        fi
        break
      fi
      tries=$((tries + 1))
      if [ "$tries" -ge 30 ]; then
        echo "could not restore $done: it stayed loaded without running" >&2
        failed=1
        break
      fi
      sleep 1
    done
  done
  return "$failed"
}
trap restore EXIT
for label in $running; do
  attempted="$attempted $label"
  launchctl bootout "$domain/$label"
  tries=0
  while launchctl print "$domain/$label" >/dev/null 2>&1; do
    tries=$((tries + 1))
    if [ "$tries" -ge 30 ]; then
      echo "launchctl bootout left $label loaded; loading the stopped jobs again from $from" >&2
      exit 1
    fi
    sleep 1
  done
done
mkdir -p "$config/agent-fleet/fleets"
mv -n "$old" "$new"
[ ! -e "$old" ] || exit 1
[ -d "$new" ] || exit 1
from="$new"
for label in $running; do
  launchctl bootstrap "$domain" "$new/launchd/$label.plist"
done
trap - EXIT
)
```

For a move that already reached the new folder, use the maintained mover's recovery record rather than rerunning this old-folder fallback.

The [launchctl(1) manual](https://keith.github.io/xcode-man-pages/launchctl.1.html) defines GUI targets and path-based bootstrap and bootout, and warns that print output is not a stable API.
The [launchd.plist(5) manual](https://keith.github.io/xcode-man-pages/launchd.plist.5.html) defines restart conditions, throttling, scheduling, environment, and log paths, and [Apple's launchd guide](https://developer.apple.com/library/archive/documentation/MacOSX/Conceptual/BPSystemStartup/Chapters/CreatingLaunchdJobs.html) confirms that the user's LaunchAgents directory is loaded at login.

## Check Status

Check the service and the daemon's heartbeat:

```bash
systemctl --user status fleet-monitor@<fleet>.service
python3 ~/.agents/skills/agent-fleet/scripts/fleet_monitor.py status --fleet <fleet>
```

`status` prints YAML with the heartbeat, its age, whether it is stale, the herdr unit's state, and, under `notify`, the resolved notification mode and any notifier problem, and, under `notes`, the agent notes sent and held in the last 24 hours.
It exits 0 when the heartbeat is fresh, 3 when it is stale, absent, or unreadable, and 1 on a bad fleet name or policy; [Heartbeat](fleet-daemon-rules.md#heartbeat) defines stale.

Set desktop notifications to `auto`, `on`, or `off`, and the other `notify` keys that [Desktop Notifications](fleet-daemon-rules.md#desktop-notifications) lists, the same way:

```bash
python3 ~/.agents/skills/agent-fleet/scripts/fleet_monitor_policy.py set notify.desktop auto
```

Set `notify.hung_excerpt` to `false` to omit a hung captain's last pane output, which is redacted and cut to 120 characters, from its notification.

A captain, quartermaster, or admiral sends the operator a note with `fleet_notify.py note`, as [Desktop Notifications](fleet-daemon-rules.md#desktop-notifications) describes.
Its limits sit under `notify.notes`, each optional with the default shown:

```bash
python3 ~/.agents/skills/agent-fleet/scripts/fleet_monitor_policy.py set notify.notes.title_max 60
python3 ~/.agents/skills/agent-fleet/scripts/fleet_monitor_policy.py set notify.notes.body_max 300
python3 ~/.agents/skills/agent-fleet/scripts/fleet_monitor_policy.py set notify.notes.urgent.per_sender_seconds 900
python3 ~/.agents/skills/agent-fleet/scripts/fleet_monitor_policy.py set notify.notes.urgent.quiet_hours send
python3 ~/.agents/skills/agent-fleet/scripts/fleet_monitor_policy.py set notify.notes.fyi.per_fleet_seconds 3600
python3 ~/.agents/skills/agent-fleet/scripts/fleet_monitor_policy.py set notify.notes.fyi.quiet_hours hold
```

An interval of `0` turns its rate limit off; an urgent note's `quiet_hours` is `send` or `hold`, and an FYI note's is `hold`, `send`, or `drop`.

## Read Logs

Read the service journal, recent or live:

```bash
journalctl --user -u fleet-monitor@<fleet>.service -n 50
journalctl --user -f -u fleet-monitor@<fleet>.service
```

Read the daemon's per-tick decisions, a YAML list whose keys [Tick Log](fleet-daemon-rules.md#tick-log) lists:

```bash
tail -50 "${XDG_STATE_HOME:-$HOME/.local/state}/fleet-monitor/<fleet>/wake_log.yaml"
```

The event log, `$XDG_STATE_HOME/fleet-monitor/<fleet>/event_log.yaml`, holds degraded states and notification results; [Quartermaster Interfaces](./quartermaster-interfaces.md#event-log) gives its format.
Watchdog alerts are files in the policy's `operator_inbox`, else the quartermaster's `operator_inbox` or the covering admiral's `operator_inbox`, else cards in the first captain's decision log, as [Outside Watchdog](fleet-daemon-rules.md#outside-watchdog) describes.
Read a long wake file named in a wake with `agent_mail.py drain` or `read`, which moves it to the inbox's `read/` directory.

## Change the Policy

Change settings with `set`; several KEY VALUE pairs in one call are validated together, and the daemon picks up the change at its next tick:

```bash
python3 ~/.agents/skills/agent-fleet/scripts/fleet_monitor_policy.py set gates.min_other_agents_working 5
python3 ~/.agents/skills/agent-fleet/scripts/fleet_monitor_policy.py set tick_seconds 300
```

View the policy, or one key:

```bash
python3 ~/.agents/skills/agent-fleet/scripts/fleet_monitor_policy.py show
python3 ~/.agents/skills/agent-fleet/scripts/fleet_monitor_policy.py get gates.min_other_agents_working
```

## Stop

Stop the daemon, and disable start at login if you enabled it:

```bash
systemctl --user stop fleet-monitor@<fleet>.service
systemctl --user disable fleet-monitor@<fleet>.service
```

The daemon finishes the send under way, saves its state, and exits 0.

## Troubleshooting

If the service fails to start:

1. Check the policy: `python3 ~/.agents/skills/agent-fleet/scripts/fleet_monitor_policy.py check`
2. Check herdr is running: `herdr status`
3. Check the journal: `journalctl --user -u fleet-monitor@<fleet>.service -n 100`
4. Check that the work area and the todos board exist at the configured paths.
5. Exit status 78 is a configuration-fatal stop, such as a missing tool, an invalid policy, or a herdr skill without `--external-caller`, and systemd does not restart it; fix the cause from the journal, then start the service again.

While herdr is down or the captain is missing, the daemon keeps running, skips ticks, and resumes by itself.
A seat-watch run that finds another watcher still holding the fleet's lock exits 3 and shows as failed for that run, as [Hang Watch and Seat Watch](fleet-daemon-rules.md#hang-watch-and-seat-watch) describes.

If wakes are not delivered:

1. Check the skip reasons in `wake_log.yaml`.
2. Check the captain is in its herdr workspace: `herdr agent list`
3. Check the cooldown and rate-limit settings.
4. Test a manual send: `python3 ~/.agents/skills/herdr/scripts/herdr_send.py check captain`

If wakes are delivered but ignored:

1. Check the captain's input box is empty and the captain is not compacting.
2. Look up the `herdr_send.py` exit codes in `wake_log.yaml` in the exit-code list in [`herdr_send.py` Exit Codes](fleet-daemon-rules.md#herdr_sendpy-exit-codes).
3. Print the wake text: `python3 ~/.agents/skills/agent-fleet/scripts/fleet_monitor_policy.py prompt`

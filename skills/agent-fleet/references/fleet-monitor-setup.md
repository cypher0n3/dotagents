# Fleet Monitor Daemon Setup

## Overview

This document gives the steps to install, start, check, read, and stop the fleet-monitor daemon and its watchdog and coordinator jobs as systemd or launchd user services.
For the fleet monitor rename, follow [Replacing an Old Leader-Wake Install](migrate-leader-wake.md).

The rules behind these steps live in the specifications:

- [Fleet Monitor Daemon](../../../docs/specs/agent-fleet.md#fleet-monitor-daemon): policy validation, wake reasons and preconditions, failure classes, `herdr_send.py` exit codes, `wake_log.yaml` keys, stuck-input cards, and the state kept across restarts.
- [Daemon Liveness](../../../docs/specs/agent-fleet.md#daemon-liveness): the heartbeat, its stale threshold, and the outside watchdog's alerts and exit codes.
- [Desktop Notifications](../../../docs/specs/fleet-notifications.md): the `notify` policy keys, the event-log result lines, and notifier failures.
- [Coordinator Interfaces](coordinator-interfaces.md): the event log, the hang watch list, and the timed tools and their results.

## Paths

The fleet name comes from `--fleet <fleet>` or the `FLEET_MONITOR_FLEET` environment variable.

- Policy: `$XDG_CONFIG_HOME/fleet-monitor/<fleet>/policy.yaml` (default `~/.config`), with the hang watch list `hang_watch.yaml` beside it.
- State: `state.yaml`, `wake_log.yaml`, `event_log.yaml`, and the default result files under `$XDG_STATE_HOME/fleet-monitor/<fleet>/` (default `~/.local/state`).
- Policy schema: `skills/agent-fleet/references/policy-schema.yaml`.

## Install

Write the policy first, then copy the jobs for your platform: the systemd user units on Linux, or the [macOS user agents](#macos-user-agents).
No tool installs, starts, or enables a job.

### Create the Policy

Start each lead with its work area, an absolute path.
That fills in the lead's name, the first of `lead`, `lead2`, and so on that no lead uses; its inbox, the work area's `layout.inbox`, by default `<work_area>/agent_files/_inbox/<name>`; and its `workspace_id` and `worker_workspace_id`, each the first of `w1`, `w2`, and so on that no lead uses.
No two leads may share a `worker_workspace_id`.
Renaming the lead with `set leads.0.name <name>` moves an inbox still at the derived default to the inbox of the new name; an inbox set by hand is kept.
Set a derived `leads.0.*` key afterward only to override it, then set the remaining keys:

```bash
export FLEET_MONITOR_FLEET=<fleet>
python3 ~/.agents/skills/agent-fleet/scripts/fleet_monitor_policy.py set leads.0.work_area /path/to/your/project
python3 ~/.agents/skills/agent-fleet/scripts/fleet_monitor_policy.py set work.todos agent_files/_todos/todos.yaml
python3 ~/.agents/skills/agent-fleet/scripts/fleet_monitor_policy.py set gates.min_other_agents_working 3
python3 ~/.agents/skills/agent-fleet/scripts/fleet_monitor_policy.py set gates.running_review_max_agents 3
python3 ~/.agents/skills/agent-fleet/scripts/fleet_monitor_policy.py set evergreen.min_units 3
python3 ~/.agents/skills/agent-fleet/scripts/fleet_monitor_policy.py set stall.seconds 1800
python3 ~/.agents/skills/agent-fleet/scripts/fleet_monitor_policy.py set stall.hash_lines 20
python3 ~/.agents/skills/agent-fleet/scripts/fleet_monitor_policy.py set stall.evidence_lines 6
python3 ~/.agents/skills/agent-fleet/scripts/fleet_monitor_policy.py set prompting.cooldown_seconds 300
python3 ~/.agents/skills/agent-fleet/scripts/fleet_monitor_policy.py set prompting.max_prompts_per_hour 6
python3 ~/.agents/skills/agent-fleet/scripts/fleet_monitor_policy.py set prompting.backlog_review_seconds 21600
python3 ~/.agents/skills/agent-fleet/scripts/fleet_monitor_policy.py set prompting.duty_seconds 3600
python3 ~/.agents/skills/agent-fleet/scripts/fleet_monitor_policy.py set prompting.review_seconds 3600
python3 ~/.agents/skills/agent-fleet/scripts/fleet_monitor_policy.py set prompting.stuck_input_ticks 2
python3 ~/.agents/skills/agent-fleet/scripts/fleet_monitor_policy.py set prompting.wake_file_ttl_seconds 3600
python3 ~/.agents/skills/agent-fleet/scripts/fleet_monitor_policy.py set prompting.wake_file_retention_days 7
python3 ~/.agents/skills/agent-fleet/scripts/fleet_monitor_policy.py set log.max_entries 2000
python3 ~/.agents/skills/agent-fleet/scripts/fleet_monitor_policy.py set hang_watch.min_minutes_between_wakes 30
python3 ~/.agents/skills/agent-fleet/scripts/fleet_monitor_policy.py set hang_watch.miss_ticks 3
python3 ~/.agents/skills/agent-fleet/scripts/fleet_monitor_policy.py set backups.keep 10
python3 ~/.agents/skills/agent-fleet/scripts/fleet_monitor_policy.py set tick_seconds 600
```

The `leads` list holds one entry per lead, addressed by index (`leads.0`, `leads.1`), and the `todos` path is relative to each lead's `work_area`.
Set `coordinator` and `coordinator_inbox` together in one call, as [Self-Coordinating Lead](../../../docs/specs/agent-fleet.md#self-coordinating-lead) requires:

```bash
python3 ~/.agents/skills/agent-fleet/scripts/fleet_monitor_policy.py set leads.0.coordinator NAME leads.0.coordinator_inbox PATH
```

The `prompt.*` keys are optional overrides of the wake body's pointer lines, and the fixed instructions live in the lead's `AGENTS.md` (see [`example-agents-md.md`](./example-agents-md.md)).
Set multi-line text from a file, one key at a time, and print the text a wake body carries:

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
Never set `HERDR_ENV` in a unit; the daemon sends as an external caller, as [Safe-Send Integration](../../../docs/specs/agent-fleet.md#safe-send-integration) describes.

Copy the daemon and the outside watchdog:

```bash
mkdir -p ~/.config/systemd/user
cp ~/.agents/skills/agent-fleet/references/systemd/fleet-monitor@.service ~/.config/systemd/user/
cp ~/.agents/skills/agent-fleet/references/systemd/fleet-monitor-watchdog@.service ~/.config/systemd/user/
cp ~/.agents/skills/agent-fleet/references/systemd/fleet-monitor-watchdog@.timer ~/.config/systemd/user/
```

For a coordinator wake instance, a policy with a `coordinator` object and a `schedule` of duties, also copy the hygiene and seat-watch services and timers:

```bash
cp ~/.agents/skills/agent-fleet/references/systemd/coordinator-* ~/.config/systemd/user/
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

For a coordinator wake instance, start its timers too:

```bash
systemctl --user start coordinator-hygiene@<fleet>.timer
systemctl --user start coordinator-seat-watch@<fleet>.timer
```

Starting a job at login is a separate choice, made with `systemctl --user enable` on the service or timer, for example `systemctl --user enable fleet-monitor@<fleet>.service`.

## `macOS` User Agents

The templates in `references/launchd/` cover `fleet-monitor`, `fleet-monitor-watchdog`, `coordinator-hygiene`, and `coordinator-seat-watch`, with labels `<job>.<fleet>`.
[Outside Watchdog](../../../docs/specs/agent-fleet.md#outside-watchdog) gives their schedules, their restart rules, and the daemon's `--launchd` flag.
A Mac test confirmed job PATH resolution, launchctl exit 113 and the `state =` parse, the BSD sed and plutil render loop, and the start, stop, kill, exit 78, and watchdog lifecycle; other launchd behavior is unverified, and a `state = xpcproxy` line still parses as unknown.
Interval firings can be missed while the Mac sleeps or the job is already running, so check result freshness after a gap.

Render the plists outside `~/Library/LaunchAgents`, for example beside the fleet's policy.
The loop takes the XDG directories from your shell, so the jobs use the same `XDG_CONFIG_HOME` as a herdr server started from it; when they differ, set `HERDR_SOCKET_PATH` in the job to the server's socket.

```bash
set -eu
fleet=example
config_home="${XDG_CONFIG_HOME:-$HOME/.config}"
state_home="${XDG_STATE_HOME:-$HOME/.local/state}"
data_home="${XDG_DATA_HOME:-$HOME/.local/share}"
cache_home="${XDG_CACHE_HOME:-$HOME/.cache}"
jobs="$config_home/fleet-monitor/$fleet/launchd"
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
for job in fleet-monitor fleet-monitor-watchdog coordinator-hygiene coordinator-seat-watch; do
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
# Coordinator fleets only:
launchctl bootstrap "gui/$(id -u)" "$jobs/coordinator-hygiene.$fleet.plist"
launchctl bootstrap "gui/$(id -u)" "$jobs/coordinator-seat-watch.$fleet.plist"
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
jobs="${XDG_CONFIG_HOME:-$HOME/.config}/fleet-monitor/$fleet/launchd"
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

The [launchctl(1) manual](https://keith.github.io/xcode-man-pages/launchctl.1.html) defines GUI targets and path-based bootstrap and bootout, and warns that print output is not a stable API.
The [launchd.plist(5) manual](https://keith.github.io/xcode-man-pages/launchd.plist.5.html) defines restart conditions, throttling, scheduling, environment, and log paths, and [Apple's launchd guide](https://developer.apple.com/library/archive/documentation/MacOSX/Conceptual/BPSystemStartup/Chapters/CreatingLaunchdJobs.html) confirms that the user's LaunchAgents directory is loaded at login.

## Check Status

Check the service and the daemon's heartbeat:

```bash
systemctl --user status fleet-monitor@<fleet>.service
python3 ~/.agents/skills/agent-fleet/scripts/fleet_monitor.py status --fleet <fleet>
```

`status` prints YAML with the heartbeat, its age, whether it is stale, the herdr unit's state, and, under `notify`, the resolved notification mode and any notifier problem.
It exits 0 when the heartbeat is fresh, 3 when it is stale, absent, or unreadable, and 1 on a bad fleet name or policy; [Heartbeat](../../../docs/specs/agent-fleet.md#heartbeat) defines stale.

Set desktop notifications to `auto`, `on`, or `off`, and the other `notify` keys that [Policy and Environment](../../../docs/specs/fleet-notifications.md#policy-and-environment) lists, the same way:

```bash
python3 ~/.agents/skills/agent-fleet/scripts/fleet_monitor_policy.py set notify.desktop auto
```

## Read Logs

Read the service journal, recent or live:

```bash
journalctl --user -u fleet-monitor@<fleet>.service -n 50
journalctl --user -f -u fleet-monitor@<fleet>.service
```

Read the daemon's per-tick decisions, a YAML list whose keys [Fleet Monitor Daemon](../../../docs/specs/agent-fleet.md#fleet-monitor-daemon) lists:

```bash
tail -50 "${XDG_STATE_HOME:-$HOME/.local/state}/fleet-monitor/<fleet>/wake_log.yaml"
```

The event log, `$XDG_STATE_HOME/fleet-monitor/<fleet>/event_log.yaml`, holds degraded states and notification results; [Coordinator Interfaces](./coordinator-interfaces.md#event-log) gives its format.
Watchdog alerts are files in the policy's `operator_inbox`, else `coordinator.operator_inbox`, else cards in the first lead's decision log, as [Outside Watchdog](../../../docs/specs/agent-fleet.md#outside-watchdog) describes.
Process a long wake file named in a wake before moving it to the inbox's `read/` directory.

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

While herdr is down or the lead is missing, the daemon keeps running, skips ticks, and resumes by itself.
A seat-watch run that finds another watcher still holding the fleet's lock exits 3 and shows as failed for that run, as [Tooling Placement](../../../docs/specs/agent-fleet.md#tooling-placement) describes.

If wakes are not delivered:

1. Check the skip reasons in `wake_log.yaml`.
2. Check the lead is in its herdr workspace: `herdr agent list`
3. Check the cooldown and rate-limit settings.
4. Test a manual send: `python3 ~/.agents/skills/herdr/scripts/herdr_send.py check lead`

If wakes are delivered but ignored:

1. Check the lead's input box is empty and the lead is not compacting.
2. Look up the `herdr_send.py` exit codes in `wake_log.yaml` in the exit-code list of [Fleet Monitor Daemon](../../../docs/specs/agent-fleet.md#fleet-monitor-daemon).
3. Print the wake text: `python3 ~/.agents/skills/agent-fleet/scripts/fleet_monitor_policy.py prompt`

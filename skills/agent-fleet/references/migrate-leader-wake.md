# Replacing an Old Leader-Wake Install

## Names and Timing

Use these steps immediately after updating the checkout, because the old units' scripts are gone.
`leader_wake.py`, `leader_wake_policy.py`, and `leader_wake_watchdog.py` become `fleet_monitor.py`, `fleet_monitor_policy.py`, and `fleet_monitor_watchdog.py`.
The `leader-wake` config/state roots, daemon unit prefix, and sender role become `fleet-monitor`; the watchdog unit prefix becomes `fleet-monitor-watchdog`, and `LEADER_WAKE_FLEET` becomes `FLEET_MONITOR_FLEET`.

Each lead must set `coordinator` and `coordinator_inbox` together or omit both; existing inbox-only policies now fail validation, so add the coordinator name before restarting.

## Manual Systemd Replacement

Set the fleet name, omit absent units, and stop any other job writing this fleet's config or state during the move.
Remove shared old templates only after their last old fleet is stopped; the new config/state destinations must be absent.

```bash
set -eu
fleet=example
fleet_config="${XDG_CONFIG_HOME:-$HOME/.config}"
fleet_state="${XDG_STATE_HOME:-$HOME/.local/state}"
fleet_units="$fleet_config/systemd/user"
fleet_skill="$HOME/.agents/skills/agent-fleet"
systemctl --user disable --now "leader-wake-watchdog@$fleet.timer"
systemctl --user stop "leader-wake-watchdog@$fleet.service"
systemctl --user disable --now "leader-wake@$fleet.service"
if pgrep -af '[l]eader_wake.py|[l]eader_wake_watchdog.py'; then
  echo "Inspect the listed processes; stop this fleet's old processes before continuing." >&2
  exit 1
fi
mkdir -p "$fleet_config/fleet-monitor" "$fleet_state/fleet-monitor"
mv -nT "$fleet_config/leader-wake/$fleet" "$fleet_config/fleet-monitor/$fleet"
mv -nT "$fleet_state/leader-wake/$fleet" "$fleet_state/fleet-monitor/$fleet"
test ! -e "$fleet_config/leader-wake/$fleet" && test -d "$fleet_config/fleet-monitor/$fleet" || {
  echo "Config move incomplete; inspect both paths before continuing." >&2
  exit 1
}
test ! -e "$fleet_state/leader-wake/$fleet" && test -d "$fleet_state/fleet-monitor/$fleet" || {
  echo "State move incomplete; inspect both paths before continuing." >&2
  exit 1
}
unset LEADER_WAKE_FLEET
export FLEET_MONITOR_FLEET="$fleet"
python3 "$fleet_skill/scripts/fleet_monitor_policy.py" show
# For each live policy value holding an old path, substitute its actual key and new path:
python3 "$fleet_skill/scripts/fleet_monitor_policy.py" set '<path-key>' '<new-path>'
python3 "$fleet_skill/scripts/fleet_monitor_policy.py" check
rm "$fleet_units/leader-wake@.service" "$fleet_units/leader-wake-watchdog@.service" "$fleet_units/leader-wake-watchdog@.timer"
cp "$fleet_skill/references/systemd/fleet-monitor@.service" "$fleet_units/"
cp "$fleet_skill/references/systemd/fleet-monitor-watchdog@.service" "$fleet_units/"
cp "$fleet_skill/references/systemd/fleet-monitor-watchdog@.timer" "$fleet_units/"
systemctl --user daemon-reload
systemctl --user start "fleet-monitor@$fleet.service"
systemctl --user start "fleet-monitor-watchdog@$fleet.timer"
python3 "$fleet_skill/scripts/fleet_monitor.py" status --fleet "$fleet"
```

Require a fresh heartbeat before leaving; enable the new daemon or timer at login only if wanted.
After the new daemon is healthy, list open decision cards whose key starts with `leader-wake:` and close those that no longer apply; `no-idle:`, `daemon-stale:`, and `herdr-unreachable:` keys are unchanged.

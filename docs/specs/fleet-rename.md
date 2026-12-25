# Fleet Rename

## Overview

`fleet_agents.py fleet rename OLD NEW [--dry-run]` gives a stopped fleet a new name on this host.
The requirements are in [Fleet Rename Requirements](fleet-rename-requirements.md).
It takes the shape of [Renaming an Agent](fleet-config.md#renaming-an-agent): it builds the whole plan, runs every check, and only then changes anything.

Traces To: R-FLEET-232 through R-FLEET-236

## Places

Traces To: R-FLEET-232, R-FLEET-234

The steps run in this order, and a place already under the new name is left out of the plan:

1. State folder: rename `$XDG_STATE_HOME/fleet-monitor/OLD/` to `NEW/`, with the event log, wake log, and saved state inside it unedited.
2. Policy folder: move it to `$XDG_CONFIG_HOME/agent-fleet/fleets/NEW/`, from the [old path](config-paths.md#old-paths) when it is still there.
   A folder that is a symlink moves as a link.
3. Launchd plists in the policy folder: rename each `<job>.OLD.plist` to `<job>.NEW.plist`, and change its label, its fleet argument, and every path inside a moved folder.
   The file is rewritten as a property list in its own format, so XML comments are not kept.
4. Policies: in every configured fleet's policy, change `OLD` in `backends.holders`, and each value that is a path inside a moved folder, such as `backends.registry` or a duty's `result_file`.
   Each policy is written through the policy tool's locked, validated writer.
5. Backend registries: change the `lane_limits` holder in every registry a configured fleet reads.
   Holder names are left alone here and in step 4 when the fleet's own `backends.holders` is set and does not list the fleet's name, because the holder is then a host.
6. Configuration files: rename the `fleets.yaml` key in place, and change a `fleet` key and each `relays` address `NAME@OLD`.
   The files are the per-user file, the file `AGENT_FLEET_CONFIG` names, the tracked file above the current directory, and the tracked file of every work root in any configured fleet's policy.
7. Seat records: change `fleet` in the rows of `backend-seats.yaml` and `temp-agents.yaml`.
8. Budget records: for each active record whose scope is the fleet, append the same record scoped to `NEW`, and end the old one with a superseding record.
   Both keep the original `source` and `set_by`, since the rename does not change who set the rule, and one locked write holds them all.

Some places keep the old name on purpose:

- Decision logs, work logs, tasks, and inbox messages hold no live fleet name; an address in one, such as `captain@OLD`, is history.
- The budget watch's delivery book keeps its keys, so an alert scoped to the fleet may be sent once more on the day of the rename; its entries expire after two days.

## Checks

Traces To: R-FLEET-233

The command runs these checks before the first change, and a dry run runs them too:

1. Both names match the [fleet name rule](fleet-config.md#fleet-name) and differ.
2. The old name has a policy folder, a state folder, or a configuration entry.
3. No place above already uses the new name.
   The check builds the plan for renaming `NEW` and refuses when that plan has any step, so it covers exactly the places a rename covers.
4. No place exists under both names, and the fleet has no policy folder at both the old and the current path, since a leftover old folder would come back as a fleet named `OLD`.
5. No [unfinished folder move](config-paths.md#installed-units) is recorded for either name.
6. The daemon's and the seat watch's instance locks are free.
   The rename then holds each lock that exists until it ends, so neither can start meanwhile.
7. No systemd unit of the fleet is active, and no launchd job of it is loaded.
   The unit names come from the shipped templates, and the queries are read-only.
   The error names each one with the command that stops it.
   When the scheduler cannot be read, the instance locks still decide about the daemon, and the operator's list says that the units were not checked.
8. Herdr lists no live agent of the fleet.
   An agent is the fleet's when its name is in the fleet's agents map, policy, or watch list, or when it runs in one of its workspaces.
   A name another fleet also uses counts for the fleet whose workspace the agent runs in.

## Interrupted Rename

Traces To: R-FLEET-235

Before the first step the command writes `.fleet-rename.yaml` in the `fleets/` folder with both names and the start time, and removes it after the last.
The host has one such record, so one fleet rename runs at a time, and the command holds a lock on it while it works.

Every step finds what is left to change by looking at the files, so running it twice changes nothing the second time.
While the record exists, the command accepts only its two names:

- `fleet rename OLD NEW` finishes the rename.
- `fleet rename NEW OLD` undoes it, by renaming whatever already carries the new name back.

Check 3 is what makes the undo exact, since every use of the new name then came from the rename.
Neither command runs checks 2 and 3 again; the others still apply.
A failed step stops the rename, prints `result: partial` with `done`, `remaining`, `finish`, and `undo`, and exits 1.
A failure before any step finished removes the record and says that nothing changed.

`paths.config_dir`, which every fleet tool uses to find a fleet's folder, reads the record.
For either name it writes one `Note:` with both commands on a lookup, and refuses with them on an operational or mutating request, which includes a daemon start.

## Records and Output

Traces To: R-FLEET-234, R-FLEET-236

Each finished step appends `fleet rename OLD to NEW: <step>` to the event log in the moved state folder, and a last line says the rename is complete.
The event log is the one place that records the rename; the wake log keeps the daemon as its one writer.

Output is a YAML mapping of `fleet`, `new_name`, `dry_run`, `result`, `steps`, and `by_hand`.
`result` is `planned`, `renamed`, or `partial`.
`by_hand` lists what applies of:

- on Linux, the commands that disable each enabled unit of `OLD` and enable its `NEW` instance, and the command that starts the daemon;
- on macOS, the `launchctl bootstrap` command for each moved plist, and each copy under `~/Library/LaunchAgents/` to replace;
- the herdr workspace whose label is the old name, and the `workspace_label` policy keys that must change with it;
- each tracked configuration file to commit;
- every `--fleet OLD` and `FLEET_MONITOR_FLEET=OLD` in shell profiles, scripts, and `AGENTS.md` files, and the address `NAME@NEW` for fleets on other hosts.

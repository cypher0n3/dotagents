# Fleet Configuration Folder

## Overview

Fleet configuration lives under `${XDG_CONFIG_HOME:-~/.config}/agent-fleet/`, with one file per area and one subfolder per fleet.
Shared CLI settings, external skill configuration, and the task tool's settings stay under `${XDG_CONFIG_HOME:-~/.config}/dotagents/`.
The requirements are in [Configuration Folder Requirements](config-paths-requirements.md).

Traces To: R-FLEET-157 through R-FLEET-161

## Layout

The configuration folders hold these files, each optional:

```text
~/.config/
  agent-fleet/
    fleet-config.yaml       # selected whole file; or fleets.yaml for several fleets
    backends.yaml           # host-shared backend registry
    fleets/<fleet>/
      policy.yaml
      policy.schema.json
      hang_watch.yaml
      launchd/
  dotagents/
    cli.yaml                # shared CLI settings, from Command Input
    external-skills.yaml    # external skill folders
    todos-config.yaml       # task tool ref kinds and trackers
```

`~/.config` stands for `${XDG_CONFIG_HOME:-~/.config}` throughout, and `XDG_CONFIG_HOME` counts when it is set and not empty.
Each file is optional, and every setting in it has a default, so a missing file means every default.
Each fleet keeps its own folder because the daemon reloads a fleet's policy on its own.

- `cli.yaml` holds `stdin_wait_seconds`, the wait of [Reading Standard Input](cli-tolerance.md#reading-standard-input).
- `todos-config.yaml` holds the user's default ref kinds and trackers for the task tool, under a board's own settings, as [Settings](task-management.md#settings) describes.
- `backends.yaml` is the host-shared registry of [Backend Capacity](backend-capacity.md), so it sits beside the fleet folders and not in one; a fleet's policy can still name another file in `backends.registry`.
- `fleets/<fleet>/launchd/` holds a fleet's manually started launchd plists on macOS, as [Fleet Monitor Setup](../../skills/agent-fleet/references/fleet-monitor-setup.md) places them.

The shared helper `skills/_lib/config_paths/` names the fleet folder and shared CLI settings path, resolves the XDG config, state, and data base folders with a blank variable read as unset, and moves an old fleet folder, so every tool finds the same files.

## Old Paths

A fleet folder moves from `~/.config/fleet-monitor/<fleet>/` to `~/.config/agent-fleet/fleets/<fleet>/`.
The move carries every file inside it, including a per-fleet `backends.yaml`.
All queries, status reports, validation, plans, previews, and shared policy or registry lookups resolve existing old or new folders without moving them or rewriting their contents.
`config_dir` and `configured_fleets` default to this lookup; only an explicit `adopt=True` at an operational or mutation boundary may move the selected folder.
Lookups leave pending move records untouched and do not acquire move locks or recover jobs, including when the new folder already exists.
The move preserves policy bytes, comments, key order, encoding, and line endings exactly.

An operational tool that adopts a fleet folder and finds it only at the old path moves it to the new path and writes `Note: moved <old> to <new>`.
When both paths exist, the tool reads the new path, leaves the old one, and writes `Note: <old> is no longer read; <new> is used`, once per process.
A move that fails, for example from a read-only folder, leaves the fleet folder where it is, reads it there, and writes the reason as `Note: could not move <old> to <new>: <reason>; reading <old>`.
A move renames the whole fleet folder in one step and never merges two folders, so running it again finds the new path and does nothing.
One process moves a fleet folder at a time: the mover holds the lock `.<fleet>.move.lock` beside the new path, under `agent-fleet/fleets/`, one per fleet so a move of one fleet never waits for another, taken without waiting, and checks both paths again once it holds it.
A process that finds the lock held moves nothing, unloads nothing, and reads the old path until the move is done.
On platforms with `flock`, including macOS, the empty lock sidecar remains after a completed move; its presence does not mean the lock is held.
Keeping its inode prevents a waiting process and a new mover from locking different files at the same pathname; the kernel releases the lock when its holder closes it or exits.
A move that fails because another process finished it first reads the new path without a note; any other failure that leaves the folder at the new path, such as an undo that could not move it back, reads the new path and writes the failure note.
A fleet folder that is a symlink moves as a link: the new link points at the old link's absolute target, so a relative link still reaches the same folder, and a failed move puts the original link back.
The notes go to standard error, as every tolerant fix does, and a batch's check pass writes none, so the real run writes each one.

An unfinished [fleet rename](fleet-rename.md#interrupted-rename) is reported on a lookup of either of its fleets and refuses adoption.
Host fleet discovery finds each fleet at either path without adopting it; an operational caller must explicitly request adoption.

## A Running Daemon

A running daemon picks up a moved policy at its next reload: when its policy folder is gone, it looks the fleet up again, without moving anything, and reads the new folder.
When the daemon starts with an old folder, it explicitly adopts the folder and then reads the new one; its own launchd job goes to the helper of [Installed Units](#installed-units).
The launchd templates point at the new folder, and the systemd units keep looking up the folder by fleet name.

## Installed Units

On macOS, the plists in a fleet's `launchd/` folder are files the folder move carries along, and a job loaded from one names that plist's path.
The move handles the fleet's installed jobs and verifies their original observed state after reloading:

1. Before the move it records, for each plist in the old `launchd/` folder, whether its job is loaded, whether it is disabled, and whether it is running, with read-only `launchctl print` and `launchctl print-disabled` queries.
   A loaded disabled job, or an idle job with KeepAlive or an unreadable plist, refuses the move before changing jobs or files.
   These cases have no supported bounded return-to-idle guarantee.
2. It unloads, with `launchctl bootout`, each remaining loaded job, including a loaded idle job, and waits until `launchctl print` no longer finds it, for up to 30 seconds, since launchd allows a job 20 seconds to exit.
   A successful print with a valid outer state still means loaded, including `SIGTERMed` and unfamiliar state values, so unloading keeps polling until the job is absent or the existing bound is exhausted.
3. It moves the folder and rewrites each plist's text that names the old folder to name the new one; a binary or non-UTF-8 plist moves as it is, since replacing bytes in it would break it.
   A `backends.registry` naming a file inside an old fleet folder is read at its new place when that exists and at the named path otherwise; this lookup only resolves and never moves or recovers anything, so a reader such as another fleet's daemon never moves a folder it does not own, and the move stays with the fleet's own readers.
   Once the file is at its new place, the lookup writes, once per process, `Note: policy key backends.registry names <old path>, an old path; set it to <new path>`.
   The lookup keeps the operator's policy file as written, comments and formatting included, and it also holds when a failed move leaves the old folder in use.
4. It loads again, with `launchctl bootstrap` and the plist's new path, each job it unloaded.
   Reloading an originally idle job permits one normal RunAtLoad run; the move waits within the same bound for it to finish and verifies loaded idle at the new plist path.

An unloaded job stays unloaded, and each job's disabled override remains unchanged.
An originally idle job must report the explicit `not running` state and the expected outer plist path after bootstrap; transient or unfamiliar states do not prove idle completion.
Later scheduled runs remain possible.
If a job does not finish within the bound or the host refuses bootstrap, the move fails, attempts rollback, and keeps its recovery record whenever restoration cannot be established.
An unfinished restoration is reported as a failure, not a completed move.
When any step fails, an interrupt or a timeout included, the move attempts to put the folder, plists, and jobs back on their original paths and states, reads the old folder, and writes the failure as a `Note:` line; an interrupt is raised again once the undo is done.
The undo works from each job's recorded state: every job is recorded before its `bootout` or `bootstrap` call, since a call that times out may still have taken effect, so a job loaded from the new path is unloaded again and a job that is not loaded is loaded from its old path to restore its original state.
The undo and interrupted-move recovery use the same bound when a recorded running job is still loaded but not running: wait until the unfinished unload completes, then bootstrap its original plist.
A job already running needs no reload, while a failed query or an exhausted wait reports the restoration failure and keeps unfinished recovery state.
After a move it writes `Note: reloaded <label> from <plist>` for each job it loaded again.
Before it unloads any job, the move records each job's original running and disabled flags with the jobs to load again in `.<fleet>.unit-move.json` beside the new folder, and it removes the record once the move or its undo is done.
Record updates sync a sibling temporary file, atomically replace the record, and sync its directory, so an interrupted write leaves usable recovery state.
If saving undo intent fails, restoration is still attempted and the persistence failure is reported; the record stays until restoration and its saved completion are confirmed.
A record is never overwritten: a move that finds one first finishes that interrupted move, holding the same lock, and moves nothing while it cannot.
The record keeps each job's pending undo unload and reload actions independently of the folder location, recording their completion after each successful action so a retry still unloads a job holding the new definition after the folder moved back.
Inline rollback and helper-start failure save this same undo intent before restoration and checkpoint each completed action; recovery resumes the pending actions even when the folder is already back at the old path.
A legacy job record without state flags means running and enabled; supplied `running` and `disabled` flags must be booleans.
An undo removes the record only when it ran to its end with every step done; an undo cut short, by a second interrupt for example, leaves the record for the next read.
When a process is killed between unloading and loading again, the next explicit operational adoption of the fleet's folder finds the record, takes the move lock, loads each recorded job that is not loaded from wherever the folder now is, writes `Note: reloaded <label> from <plist> after an interrupted move`, and removes the record; a move in progress holds the lock, so the record is left to it.
For a job it cannot load, it writes `Note: could not reload <label> from <plist> after an interrupted move: <reason>` and keeps the record for the next read.
The tool never asks launchd anything when the fleet folder has no `launchd/` folder.

A process that launchd started knows its own job from `XPC_SERVICE_NAME`, which launchd sets, and when that job is one the move must unload, unloading it inline would stop the move halfway.
So the move does everything else, the folder, the plists, and every other job, and then hands its own job to a detached helper, `fleet_unit_move.py`, started in a new session so it outlives the mover and reaped by a waiting thread so it never lingers as a zombie, and writes `Note: handed <label> to a helper that loads it again from <plist>`.
This holds for every fleet tool that launchd runs: the daemon, the watchdog, the hygiene count, and the seat watch.
The helper takes the move lock, waiting up to two minutes for the mover to release it, unloads the job, waits until it is gone, and loads it from its new plist, keeping its state, since only a loaded and running job is handed over.
When the helper fails, it puts the whole move back from the record, the folder, the plists, and every job on its old path, and leaves the reason in the record, so the next read writes `Note: could not finish moving <old> to <new>: <reason>; the jobs are back on <old>`.
The helper reads and revalidates the record after taking the lock, and keeps completion, rollback, and record updates under that lock.
A helper that cannot acquire the lock changes no jobs, paths, or record and leaves recovery to a later reader or helper.
A reader that is itself any loaded job in the record, by its `XPC_SERVICE_NAME`, never finishes or undoes the handover inline, since either could unload the reader: it starts a new helper with the same record, then marks the record fresh and writes the handed note again; a helper that cannot start is a `Note: could not start a helper for <label>: <reason>`, and the record stays stale for the next read.
Readers start a new helper for one handover at most three times, counted in the record; after that they write `Note: could not finish moving <old> to <new>: its helper was started 3 times without finishing <label>; finish the move by hand as fleet-monitor-setup.md describes`, and the record stays for a reader outside it to finish or undo.
A record handed to a helper is left to it for ten minutes; after that the next read finishes the handover itself, unloading the handed job if it is still loaded and loading it from its new plist with `Note: loaded <label> from <plist>, which its helper did not finish`, or puts the move back with the failure note above.
Before declaring a handover complete, the helper or reader checks that the folder reached the new path, finishes rewriting its plists, and reloads every recorded job still missing.
A record written before the folder moved is undone from the old folder instead.
When the helper cannot be started, the move is undone at once, as for any failed step.
[Fleet Monitor Setup](../../skills/agent-fleet/references/fleet-monitor-setup.md#macos-user-agents) gives the manual `bootout`, move, and `bootstrap` commands as the fallback when a helper fails.
The commands are run through an injected runner, so the tests use a stubbed `launchctl` and never a real one.

On Linux, the systemd unit templates name no path in a fleet's folder: each `ExecStart` passes `--fleet <fleet>` and no `Environment` line names the folder, and the unit files live in `~/.config/systemd/user/`, outside it.
So a move needs no `systemctl` call, and a running daemon follows the move at its next reload, as [A Running Daemon](#a-running-daemon) describes.

## Changes Elsewhere

Every specification, skill, reference, template, and test that names an old path names the new one, in the same change.
Tracked configuration lives at `agents/fleet-config.yaml` or `agents/fleets.yaml`, never both.
Selection, whole-file precedence, and creation exclusivity follow [Fleet Configuration and Agent File Layout](fleet-config.md#discovery-and-precedence); `--config` and `AGENT_FLEET_CONFIG` remain explicit overrides.

## Removing the Old Paths

The draft of this design said reading the old paths is removed one release after it ships.
The repository has no releases, so the fallback stays until a later, separate change removes it.
This fallback covers per-user fleet configuration folders only, not the retired `agent_files/` work layout.

## Out of Scope

- Data and state folders under `XDG_DATA_HOME` and `XDG_STATE_HOME`, which a later draft can align the same way.
- Configuration that belongs to other programs, such as herdr, systemd, or the agent tools.

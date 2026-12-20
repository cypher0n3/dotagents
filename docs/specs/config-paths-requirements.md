# Configuration Folder Requirements

## Overview

These requirements put fleet configuration under one folder, with one file per area and one folder per fleet, while shared CLI and external skill settings keep their existing folder.
The [Fleet Configuration Folder](config-paths.md) specification describes how each requirement is met.

## Requirements

Each requirement below carries the next free `R-FLEET` number, continuing the [Agent Fleet Coordination Requirements](agent-fleet-requirements.md) and the [Command Input Requirements](cli-input-requirements.md).

### R-FLEET-157: Fleet Configuration Folder

Configuration SHALL use `${XDG_CONFIG_HOME:-~/.config}/agent-fleet/` for the user-wide `fleet-config.yaml` or `fleets.yaml`, the host-shared backend registry `backends.yaml`, and one folder per fleet at `fleets/<fleet>/` holding that fleet's policy, policy schema, hang watch list, and launchd plists, and `${XDG_CONFIG_HOME:-~/.config}/dotagents/` for shared `cli.yaml`, `external-skills.yaml`, and the task tool's `todos-config.yaml`.
Each file SHALL be optional, and a missing file SHALL mean every default.
Project file placement and selection follow [R-FLEET-070](agent-fleet-requirements.md#r-fleet-070-fleet-configuration-discovery-and-precedence); `--config` and `AGENT_FLEET_CONFIG` remain explicit overrides.

Rationale: One folder per program is where a user looks for its settings, and one file per area keeps each small.

### R-FLEET-158: Old Paths Move on First Read

The first operational tool that adopts `~/.config/fleet-monitor/<fleet>/` and finds it only at the old path SHALL move the whole folder to `~/.config/agent-fleet/fleets/<fleet>/` and write `Note: moved <old> to <new>`.
When both paths exist, the tool SHALL read the new path, leave the old one, and write `Note: <old> is no longer read; <new> is used`.
A move that fails SHALL leave the folder where it is, read it there, and write the reason.
A move SHALL be safe to run again, and a running daemon SHALL pick up a moved policy at its next reload.
All queries, status reports, validation, plans, previews, and shared policy or registry lookups SHALL resolve the existing folder without moving it, changing any file, acquiring a move lock, or recovering pending move records or jobs.
Folder lookup and host fleet discovery SHALL default to resolution only; adoption SHALL require an explicit operational or mutation request.

### R-FLEET-159: Installed Launchd Jobs Keep Their State Through a Move

A move of a fleet folder SHALL carry that fleet's launchd plists and keep each job's state exactly: it SHALL record whether each job is loaded, disabled, and running before the move, unload each loaded job, and load again only the jobs it unloaded, from their new paths.
It SHALL NOT enable a disabled job or load one that was not loaded; an originally idle job may perform one normal RunAtLoad run before returning to idle.
When any step fails, it SHALL put the folder and plists back on their old paths, restore each job's original state, read the old folder, and report the failure.
It SHALL write a `Note:` line naming each job it loaded again.
When the job running the moving process is one to unload, the move SHALL hand that job to a detached helper that unloads it and loads it from its new path once the mover is gone, and that puts the whole move back and reports when it fails.

Rationale: Moving a loaded job's plist leaves launchd naming a file that is gone; reloading an idle periodic job may run its normal startup work, while its final idle state and disabled override must be preserved.

### R-FLEET-160: Systemd Units Need No Move

The systemd unit templates SHALL name no path inside a fleet's configuration folder, so a move SHALL need no `systemctl` call.

### R-FLEET-161: Old Path Fallback

Reading and moving the old paths, and the lookup that reads a file an old path in a policy names at its new place with a note naming the policy key, SHALL stay until a later, separate change removes them.

Rationale: Existing hosts keep working while they move, and the repository has no release to time the removal by.

# One Configuration Folder

## Overview

This draft puts every dotagents configuration file under one folder, `${XDG_CONFIG_HOME:-~/.config}/dotagents/`, with one file per area and one subfolder per fleet.
Nothing in it is implemented.

## Layout

```text
~/.config/dotagents/
  cli.yaml                  # shared CLI settings, from Command Input From YAML
  external-skills.yaml      # external skill folders
  fleet-config.yaml         # user-wide fleet defaults
  fleets/<fleet>/
    policy.yaml
    policy.schema.json
    hang_watch.yaml
    backends.yaml
    launchd/
```

`~/.config` stands for `${XDG_CONFIG_HOME:-~/.config}` throughout.
Each file is optional, and every setting in it has a default, so a missing file means every default.
Each fleet keeps its own folder because the daemon reloads a fleet's policy on its own.

## Old Paths

These paths move:

- **Old path:** `~/.config/agent-fleet/fleet-config.yaml`
  - new path: `~/.config/dotagents/fleet-config.yaml`
- **Old path:** `~/.config/fleet-monitor/<fleet>/`
  - new path: `~/.config/dotagents/fleets/<fleet>/`

`~/.config/dotagents/external-skills.yaml` already has its place.

The first tool that reads one of these files and finds it only at the old path moves it to the new path and writes `Note: moved <old> to <new>`.
When both paths exist, the tool reads the new path, leaves the old one, and writes `Note: <old> is no longer read; <new> is used`.
A move that fails, for example from a read-only folder, leaves the file where it is, reads it there, and writes the reason.
A running daemon picks up a moved policy at its next reload, and the launchd and systemd unit templates point at the new folder.
Reading the old paths is removed one release after this ships.

## Changes Elsewhere

Every specification, skill, reference, template, and test that names an old path names the new one, in the same change.
The project-level `fleet-config.yaml` at a repository root and the `--config` and `AGENT_FLEET_CONFIG` overrides are unchanged.

## Out of Scope

- Data and state folders under `XDG_DATA_HOME` and `XDG_STATE_HOME`, which a later draft can align the same way.
- Configuration that belongs to other programs, such as herdr, systemd, or the agent tools.

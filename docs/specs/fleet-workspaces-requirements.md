# Fleet Workspaces Requirements

## Overview

These requirements cover a fleet that works in several herdr workspaces, and a captain that watches workers in several.
[Fleet Configuration and Agent File Layout](fleet-config.md#fleet-workspaces) specifies how they are met.

## Requirements

Each requirement below carries the next free `R-FLEET` number, continuing the [Agent Kinds Requirements](agent-kinds-requirements.md), whose last requirement is R-FLEET-252.

### R-FLEET-253: Workspace List

A fleet's configuration SHALL be able to list several herdr workspaces by label.
A fleet that lists none SHALL use the one workspace labeled with its name, so a configuration that names a single label, or none, keeps its meaning.

### R-FLEET-254: Seat Lookup Across Workspaces

Setup, the agent check, and sends, including seat slash commands sent with `herdr_send.py`, SHALL find a seat by its herdr agent name across every workspace the fleet lists.
Detected agents SHALL be registered from every listed workspace.
A send SHALL rely on herdr keeping live agent names unique, and SHALL NOT check for duplicate names itself.

### R-FLEET-255: Duplicate Names and Unresolved Labels

Registering detected agents SHALL refuse an agent name found in two listed workspaces, ephemeral names included, as a usage error, exit code 2, that names both workspaces.
A listed label that no herdr workspace carries SHALL cause no registration from it, with a note naming the label for a label in the `workspaces` list, and SHALL NOT be replaced by a guess from unrelated live agents.

Rationale: One name must reach one seat, and an unresolved workspace is never inferred from live agents.

### R-FLEET-256: Captain Workspace Lists

A captain's policy entry SHALL accept a list for `workspace_label`, `worker_workspace_id`, and the label key `worker_workspace_label`, and the admiral's acting-captain settings SHALL accept the same.
A single value SHALL keep its meaning, with no error, as a list of one.
The fleet-monitor daemon SHALL look a captain up across every listed captain workspace, SHALL watch the workers of every listed worker workspace, and SHALL map a new seat to the one captain whose worker workspaces hold its workspace.
A worker workspace listed under two captains, by ID or by label, SHALL be an error for the captains it names, and a captain name found in two of its listed workspaces SHALL be an error naming both workspaces, with no guess, that stops only that captain's tick.
A listed label that no herdr workspace carries SHALL be skipped with a note naming it, and the captain's other workspaces SHALL keep working.
The backend and budget views, the note sender, and the fleet rename check SHALL count the same worker workspaces as the daemon, label-only ones included, and SHALL note what they cannot resolve and never count fewer workers silently.

Rationale: One captain can lead workers across several workspaces, and one workspace has one captain.

# Fleet Rename Requirements

## Overview

These requirements cover renaming a whole fleet on one host.
[Fleet Rename](fleet-rename.md) specifies how they are met.

## Requirements

Each requirement below carries an `R-FLEET` number past those claimed by open work, continuing the [Agent Fleet Coordination Requirements](agent-fleet-requirements.md).

### R-FLEET-232: Rename a Fleet

`fleet_agents.py fleet rename <old> <new>` SHALL change every live place on the host that holds the fleet's name:

- the fleet's policy folder, with the launchd plists in it, and its state folder;
- its key in `fleets.yaml`, the `fleet` key of a configuration file, and each `relays` address in it, in the per-user file and in the tracked file of each configured fleet's work roots;
- each fleet policy, its own and every other fleet's, that lists the name as a backend holder or names a path inside a moved folder;
- the backend registry's thread limits, the active budget records scoped to the fleet, and the host-wide records of live and temporary seats.

Rationale: The name is spread over many files, and a rename by hand misses some of them.

### R-FLEET-233: Fleet Rename Refusals and Plan

The rename SHALL refuse with an error naming the cause, and change nothing, when:

- the fleet's daemon, its seat watch, any of its systemd units or launchd jobs, or any of its agents is running;
- herdr cannot be read, so running agents cannot be ruled out;
- the new name is invalid, or any place the rename covers already uses it;
- no fleet has the old name;
- a file the rename must read is invalid.

The rename SHALL run every check before it changes anything, and `--dry-run` SHALL print the full plan and change nothing.

Rationale: A running daemon or agent writes into the folders being moved, and a name in use would merge two fleets.

### R-FLEET-234: Append-Only Records Stay as Written

The rename SHALL NOT edit an existing entry of the event log, the wake log, the decision log, the work log, or the budget records, or a message or task that is already written.
It SHALL append an event-log entry for each change, and SHALL replace a scoped budget record only by appending records that supersede it.

Rationale: A log that is rewritten no longer shows what happened under the old name.

### R-FLEET-235: Interrupted Fleet Rename

When a rename stops partway, the tool SHALL print what was done, what remains, the command that finishes it, and the command that undoes it, and both commands SHALL work from any point the rename can stop at, including a killed process.
Until one of them completes, every fleet tool that looks up either fleet's folder SHALL say that the rename is unfinished, a tool that changes or runs that fleet SHALL refuse, and another fleet rename SHALL be refused.

Rationale: A fleet left half under each name would otherwise look like two working fleets.

### R-FLEET-236: Steps Left to the Operator

The rename and its dry run SHALL end by listing what the operator must do by hand, including the systemd or launchd commands for the fleet's units.
The rename SHALL NOT install, enable, disable, start, or stop a unit.

Rationale: Starting services is the operator's choice, and a forgotten unit keeps starting the old name.

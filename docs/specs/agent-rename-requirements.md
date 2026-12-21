# Agent Rename Requirements

## Overview

These requirements cover renaming a configured agent and reporting an agent folder that has no map entry.
[Renaming an Agent](fleet-config.md#renaming-an-agent) and the [Agent Tool](fleet-config.md#agent-tool) specify how they are met.

## Requirements

Each requirement below carries an `R-FLEET` number past those claimed by open work, continuing the [Agent Fleet Coordination Requirements](agent-fleet-requirements.md).

### R-FLEET-210: Rename a Configured Agent

`fleet_agents.py entry rename <old> <new>` SHALL rename the agent in the agents map, in every other entry's `captain`, in every policy field that names it as a captain, quartermaster, or admiral, in the assignee and `claimed_by` of every open task on the board, and in the hang watch list, both as a watched agent and as a captain.
The rename SHALL move the agent's home, with its own `AGENTS.md` and its whole inbox, to the home of the new name, and a policy inbox that pointed at the old inbox SHALL point at the new one.
Closed tasks SHALL keep the name they were recorded with.
The rename SHALL print the command that starts the agent in its new home, and, for a kind that files sessions and memory by start folder, SHALL name the old and new folders so the operator can move or link them.

Rationale: A rename by hand touched six places and left the agent's sessions and memory behind.

### R-FLEET-211: Rename Refusals and Plan

The rename SHALL refuse with an error naming the cause, and change nothing, when the agent is running or its state cannot be read, when the new name is invalid, reserved, taken, or a lane name, when the new home already exists, or when the rename would move an `in_progress` claim the agent holds.
The rename SHALL run every check before it changes anything, and `--dry-run` SHALL print the full plan and change nothing.

Rationale: A running agent writes into the folder being moved, and herdr still lists it under the old name.

### R-FLEET-212: Unmapped Agent Folders in the Agent Check

`fleet_agents.py agent check` SHALL report an agent folder that has no map entry as an `unmapped` difference with the command that settles it, SHALL keep checking the rest, and SHALL count it as a fault.

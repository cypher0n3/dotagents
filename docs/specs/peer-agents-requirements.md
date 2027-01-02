# Peer Agents in Lanes Requirements

## Overview

These requirements define distinct agents working one lane.
[Fleet Configuration and Agent File Layout](fleet-config.md#agent-folders-and-lanes), [Agent Fleet Coordination](agent-fleet.md#peers-in-lanes), and [Task Management](task-management.md#lane-assignment-and-claims) specify the mechanisms.
The names refer to agent work lanes, separate from backend capacity lanes.

## Requirements

The first eleven requirements preserve their numbers from the approved peer draft, with `DRAFT` removed.

### R-PEER-001: Lane Folders

Peers working one lane SHALL each have their own named subfolder inside `agents/+<lane>/`, where the leading `+` marks the lane folder and the remainder names the lane.

### R-PEER-002: Free Agent Names

Agent names SHALL be free of any tool interpretation of numbers, base names, or lane membership.

### R-PEER-003: Instruction Order

An agent SHALL read instructions from user-wide, repo root, shared agents, lane when present, then its own file, with the most specific winning a conflict.

### R-PEER-004: Identity From Location

Kickoff SHALL identify the calling agent from its folder, with no option to name another agent.

### R-PEER-005: Lane Assignment

A todo SHALL accept a lane name or an individual agent name as its assignee.

### R-PEER-006: Claiming a Todo

A peer SHALL claim a todo under the task lock before work, with a competing claim refused while another peer holds it.
A caller with no agent identity, outside herdr and outside the agents directory, SHALL act as the operator, who may start a todo without a claim and release any claim, as [Operator](task-management.md#operator) defines; a fleet configuration problem outside the caller's lane SHALL be reported without stopping the claim.

### R-PEER-007: Messages Address Agents

Messaging SHALL address individual agents and refuse a lane address with an error listing its agents.

### R-PEER-008: One Entry per Peer

Each peer SHALL have its own `agents` map entry for purpose, kind, optional model, and optional lane, with no count shorthand.

### R-PEER-009: Lane Matches Folder

Tools SHALL derive an absent `lane` from the folder and reject a supplied lane that does not match it.

### R-PEER-010: Known Agents Get Inboxes

When using or setting up a known map agent's inbox, fleet tooling SHALL find the agent's existing home by name and create its missing inbox, read subfolder, and `.gitignore` containing `*`, with one note naming each created path.
Only commands that create or move an agent, and the explicit setup repair, SHALL create an agent home; any other tool SHALL refuse a known agent with no home, or with two, naming the candidates and the remedy, and SHALL create nothing.
An agent SHALL name only the other agent; the tools SHALL resolve every folder from the fleet configuration and the folders on disk.
Commands that only check or report, such as fleet entry validation, the agent check, and the raw-herdr audit, SHALL create none of these paths and SHALL print one note naming each path that is missing.

### R-PEER-011: Peers Stay Distinct

Panes, messages, notes, wake tracking, and hang tracking SHALL identify each peer by its own agent name.

### R-PEER-012: Case-Insensitive Names

Fleet tooling SHALL match agent and lane names without regard to case across map keys, folders, herdr names, todo assignees, message addresses, and sender filters, and reject names differing only in case with an error naming both spellings.

### R-PEER-013: Shared Dispatching Captain

Configuration validation SHALL reject a lane whose peers name different dispatching captains, comparing captain names case-insensitively.

### R-PEER-014: Shared Work Role

Configuration validation SHALL reject a lane whose peers have different optional `role` values, including a supplied role beside an omitted role.

### R-PEER-015: Turn an Agent Into a Lane

`fleet_agents.py entry lane --from <agent> --lane <lane>` SHALL move the agent's home, with its own `AGENTS.md` and its whole inbox, to the lane's peer folder, named by `--peer` or by default the agent's own name.
Unread messages, the `read/` history, and the inbox `.gitignore` SHALL arrive unchanged, so no message is lost or delivered again.
The agent's entry SHALL gain `lane: <lane>` and keep its role and captain.
`--add N` SHALL make sure the lane holds at least N peers besides the converted agent, each new peer with its own entry copied from the converted one, its own home, and its own inbox.

### R-PEER-016: Lane Conversion References

When the peer name differs from the agent name, the conversion SHALL rename the agent in the agents map, in every other entry's `captain`, in the assignee and `claimed_by` of every open task on the board, and in the hang watch list.
Closed tasks SHALL keep the name they were recorded with.

### R-PEER-017: Lane Conversion Refusals

The conversion SHALL refuse with an error naming the cause, and change nothing, when the agent is running or its state cannot be read, when the lane name equals an agent name, when the peer name is invalid, reserved, or taken, when the peer folder already exists, or when a rename would move an `in_progress` claim the agent holds.

Rationale: a running agent writes into the folder being moved, and an in-progress claim is held by a live session under its old name; its captain releases it first.

### R-PEER-018: Lane Conversion Plan and Repeat

The conversion SHALL run every check before it changes anything.
`--dry-run` SHALL print the full plan and change nothing.
A repeated conversion that finds the work already done SHALL report that there is nothing to do and change nothing.
The conversion SHALL NOT write a lane's shared `AGENTS.md`; when none exists it SHALL print a note naming where shared instructions go.

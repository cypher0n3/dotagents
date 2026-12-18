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

### R-PEER-007: Messages Address Agents

Messaging SHALL address individual agents and refuse a lane address with an error listing its agents.

### R-PEER-008: One Entry per Peer

Each peer SHALL have its own `agents` map entry for purpose, kind, optional model, and optional lane, with no count shorthand.

### R-PEER-009: Lane Matches Folder

Tools SHALL derive an absent `lane` from the folder and reject a supplied lane that does not match it.

### R-PEER-010: Known Agents Get Inboxes

When using or setting up a known map agent's inbox, fleet tooling SHALL create its missing home, inbox, read subfolder, and `.gitignore` containing `*`, with one note naming each created path, and create none for an unknown name.

### R-PEER-011: Peers Stay Distinct

Panes, messages, notes, wake tracking, and hang tracking SHALL identify each peer by its own agent name.

### R-PEER-012: Case-Insensitive Names

Fleet tooling SHALL match agent and lane names without regard to case across map keys, folders, herdr names, todo assignees, message addresses, and sender filters, and reject names differing only in case with an error naming both spellings.

### R-PEER-013: Shared Dispatching Captain

Configuration validation SHALL reject a lane whose peers name different dispatching captains, comparing captain names case-insensitively.

### R-PEER-014: Shared Work Role

Configuration validation SHALL reject a lane whose peers have different optional `role` values, including a supplied role beside an omitted role.

# Peer Agents in Lanes

## Status and Scope

Draft; nothing in it is implemented.
This proposal lets several agents work one lane as peers.
A lane is a folder that holds the peers and the instructions they share.
It builds on [Fleet Configuration and Agent File Layout](../specs/fleet-config.md), on [Agents Folder Layout](agents-folder-layout.md), and on work in progress that is not on `main` yet: the pending `agents` map addition to Fleet Configuration and Agent File Layout, Agent Notes to the Operator (`docs/specs/agent-notes-requirements.md`, pending), and Backend Capacity (`docs/specs/backend-capacity.md`, pending).

In this draft, the captain is the role the shipped specs call the lead, and the quartermaster and the admiral take over the shipped coordinator's duties; see [Armada](armada.md).

Requirement IDs in this draft carry `DRAFT` (`R-PEER-DRAFT-NNN`) and are not allocated.
On promotion they receive real IDs in the requirements document, and the section citations here are updated in the same change.

This draft replaces an earlier design that gave peers numbered names (Builder, Builder2) with a shared home.
Agent names are now free, and tools never read numbers out of names.

These terms are used below.

- A lane is a group of peers that do the same kind of work, such as `builders`.
- A peer is one agent in a lane, such as `builder1`.
- A lane folder is the folder `agents/+<lane>/`, which holds the lane's shared `AGENTS.md` and one subfolder per peer.
- The lane name is the lane folder's name without the leading `+`.

## Requirements

These requirements say what lanes and peers must do.

### R-PEER-DRAFT-001: Lane Folders

Peers that work one lane SHALL sit in a lane folder, `agents/+<lane>/`, with each peer in its own subfolder named for the agent.
A leading `+` SHALL mark a lane folder, and the lane name SHALL be the folder name without the `+`.

### R-PEER-DRAFT-002: Free Agent Names

Agent names SHALL be free-form, and no tool SHALL read a number, a base name, or a lane out of an agent's name.

### R-PEER-DRAFT-003: Instruction Order

An agent SHALL read its instruction files from least to most specific: user-wide, repo-root `AGENTS.md`, `agents/AGENTS.md`, the lane's `AGENTS.md` when the agent is in a lane, then the agent's own `AGENTS.md`.
The most specific file SHALL win on a conflict.

### R-PEER-DRAFT-004: Identity From Location

Kickoff SHALL identify the calling agent from the folder it runs in, with no option to name the agent.

### R-PEER-DRAFT-005: Lane Assignment

A todo SHALL be assignable to a lane name or to one agent name.

### R-PEER-DRAFT-006: Claiming a Todo

A peer SHALL claim a todo assigned to its lane, under the task lock, before working it.
The claim SHALL be refused when another peer holds the todo.

### R-PEER-DRAFT-007: Messages Address Agents

A message SHALL be addressed to an agent name.
A lane name used as an address SHALL be refused with an error that lists the lane's agents.

### R-PEER-DRAFT-008: One Entry per Peer

Each peer SHALL have its own entry in the `agents` map, with its own `purpose`, `kind`, and `model`, and the tools SHALL NOT offer a count shorthand for several peers.
The entry SHALL hold an optional `lane` key that names the peer's lane.

### R-PEER-DRAFT-009: Lane Matches Folder

The `lane` key of an agent SHALL match the lane folder the agent sits in.
When the key is absent, the tools SHALL fill it from the folder, and a mismatch SHALL be an error.

### R-PEER-DRAFT-010: Known Agents Get Inboxes

The fleet tooling SHALL create a missing inbox folder for each known agent, in the agent's own folder, and print a note naming the path.
A known agent SHALL be a name in the `agents` map, and the tooling SHALL NOT create an inbox for any other name.

### R-PEER-DRAFT-011: Peers Stay Distinct

Panes, messages, notes, wake tracking, and hang tracking SHALL identify each peer by its own agent name.

## Specification

This section says how lanes and peers work.

### Layout

Traces To: R-PEER-DRAFT-001, R-PEER-DRAFT-002

The repo root holds `agents/`, as in [Agents Folder Layout](agents-folder-layout.md).
Every agent has its own folder with an `_inbox/` and an optional `AGENTS.md`.
Peers of one lane sit under a lane folder:

```text
agents/
  AGENTS.md              # optional; shared by every fleet agent
  captain/
    _inbox/
  +builders/             # lane folder; the lane name is builders
    AGENTS.md            # shared by the peers of this lane
    builder1/
      _inbox/
      AGENTS.md          # optional; this peer's own instructions
    builder2/
      _inbox/
  reviewer/
    _inbox/
```

- `+` marks a lane folder.
  It is not part of the lane name, and no agent folder or agent name starts with it.
  A leading `_` stays for data folders that are not agents, such as `_data` and `_inbox`, and a leading `-` is not used because it reads as a command option.
- A folder directly under `agents/` is an agent folder unless its name starts with `+` or `_`.
- A folder directly under a lane folder is a peer's agent folder.
  A lane folder holds no other agent folders, and a lane folder cannot hold another lane folder.
- The folder name of an agent is its configured name in lowercase, as for any agent.
- A lane name follows the same rules as an agent name and must not equal the name of any agent; see Open Question 1.
- An agent's name is free.
  `builder1` and `builder2` are ordinary names, and a tool that needs the lane reads the folder or the `lane` key, never the name.

With the paths of [Resolving Paths](../specs/fleet-config.md#resolving-paths), an agent outside a lane resolves to `agents/<name>/`, and a peer resolves to `agents/+<lane>/<name>/`.
The audit finds agents by walking `agents/`: one level for agent folders, and one level inside each `+` folder for peers.

### Instruction Order

Traces To: R-PEER-DRAFT-003

An agent's instruction files, least specific first:

1. The user-wide `AGENTS.md`.
2. The repo-root `AGENTS.md`.
3. `agents/AGENTS.md`.
4. `agents/+<lane>/AGENTS.md`, only for a peer.
5. The agent's own `AGENTS.md`.

A missing file is skipped.
On a conflict the later file wins.
Kickoff prints the paths in this order, so the agent reads them in this order.

### Kickoff Identity

Traces To: R-PEER-DRAFT-004

Kickoff finds the agent from the current directory:

1. Walk up from the current directory to the nearest folder that is a direct child of `agents/` or of a `+` folder under `agents/`.
2. The name of that folder, matched case-insensitively to the `agents` map, is the agent.
3. A current directory outside every agent folder is an error that lists the known agents.

The kickoff command takes no option that names the agent.
Inside a lane, the lane is the `+` folder that holds the agent folder.

### The Agents Map

Traces To: R-PEER-DRAFT-008, R-PEER-DRAFT-009

Each peer has its own entry, with its own `purpose`, `kind`, and `model`, and the entry gains the optional key `lane`:

```yaml
agents:
  captain:
    purpose: Dispatches work and reviews results.
    kind: claude
  builder1:
    lane: builders
    purpose: Implements one scoped change at a time, with tests.
    captain: captain
    kind: codex
  builder2:
    lane: builders
    purpose: Implements one scoped change at a time, with tests.
    captain: captain
    kind: claude
    model: sonnet
```

- Peers may differ in every key, since each is a separate session.
- There is no `count` key and no shorthand that starts several peers from one entry.
- `lane` must match the lane folder that holds the agent's folder, compared in lowercase.
  When `lane` is absent and the agent sits in a lane folder, the tools use the folder's lane, as the tools fix input when the intent is clear.
  When `lane` is set and the folder is not that lane's folder, or the agent sits in no lane folder, it is an error that names the agent, the key, and the folder.
- The `agents` map check reports a lane folder that holds a folder with no map entry, and a map entry whose folder is missing, as for any agent.
- Every member of a lane names the same `captain`, since the captain dispatches the lane; the map check reports a lane whose peers differ.
  Peers of one lane share one `role`, from [Fleet Roles](fleet-roles.md#name-and-role).

### Todos

Traces To: R-PEER-DRAFT-005, R-PEER-DRAFT-006

The todo's assignee names a lane or one agent:

- `assignee: builders` assigns the todo to the lane; every peer of the lane sees it at kickoff.
- `assignee: builder1` assigns it to that one agent, and only that agent sees it.
- A name that is both is refused at the configuration check; see Open Question 1.
- Todos stay in the one shared file, `agents/_data/todos.yaml`.

A peer claims a lane todo before working it:

1. The peer starts the todo with the existing start command, which sets the status to `in_progress` under the file lock the task tool already takes.
2. The start records the peer's name in the todo's `claimed_by` field in the same locked write.
3. A start on a todo that is `in_progress` and claimed by a different peer is refused with an error that names the claimant, and nothing is written.
4. The same peer may start its own claimed todo again, as after a compaction.
5. The captain releases a claim by setting the todo back to `pending`, which clears `claimed_by`.
6. A todo assigned to one agent is claimed the same way, and the refusal never fires for it because only that agent can see it.

The `claimed_by` field is new to task management, so the task-management specification and its requirements change on promotion.

### Messages

Traces To: R-PEER-DRAFT-007, R-PEER-DRAFT-011

The send tool and any native agent-to-agent channel, in the order of [Channels](fleet-roles.md#channels), address an agent by name.
A name that matches a lane and no agent is refused with a usage error that lists the lane's agent names, since delivery must not guess a peer.
A name that matches an agent is delivered to that agent's inbox, `agents/+<lane>/<name>/_inbox/` for a peer.
The `from` header and the first line of a native message carry the sender's own name.

### Missing Inboxes

Traces To: R-PEER-DRAFT-010

A name is known when it is a key of the `agents` map.
An unknown name is refused with the usual error and no folder is made.
A lane name is not an agent, so a lane has no inbox of its own.

When a tool needs the inbox of a known agent, the agent's own folder exists, and the inbox is missing, it creates the inbox and its `read/` subfolder and prints `Note: created <path>`.
It never creates the agent's folder: a missing agent folder is a setup finding, and its inbox is reported missing with it.
The path is the agent's own `_inbox/` from [Layout](#layout), so a peer's inbox is made inside its lane subfolder.
Kickoff, the send tool, and `fleet_meta.py check` of [Meta Repositories](meta-repos.md#missing-inboxes) all follow this rule, through one function in the shared reader.
An existing inbox is never changed.

### Panes, Notes, and Tracking

Traces To: R-PEER-DRAFT-011

- Herdr: the herdr name of a peer is its lowercase agent name, such as `builder2`, and the launch and rename commands use it, so each peer has its own pane.
  Names are per server, so a lane's peers stay on one host as the fleet does.
- Notes: the sender name in a note or notification is the agent name, and a limit that is per sender, such as the urgent note interval of Agent Notes to the Operator, counts each peer separately.
- Decision log: `recorded_by.agent` is the agent name, and never a name outside the `agents` map.
- Budget and backend capacity (Backend Capacity, `docs/specs/backend-capacity.md`, pending): each peer counts as its own agent under its own `backend`.
- Hang watch: the daemon tracks herdr names, so each peer is its own entry and a stall in one peer does not mark the others stalled.
- Wakes are batched per captain as before, so peers of one lane add reasons to one wake and do not add wakes.
- A relaunch brings back a peer by its own name, with its own session, in its own folder.
- The idle and no-work checks count todos by lane, so a lane with ready work and an idle peer is a missed dispatch for that peer.

### Example Fleet

A representative fleet with a captain, two peers in one lane, a reviewer, and an envoy is in the [example fleet](meta-repos/examples/fleet-example.md), which is rewritten to this layout when the draft is promoted.
The envoy role is defined in [Envoy Agents](envoy-agents.md).

## Changes Elsewhere

A promotion also changes these, in the same change:

- The shared reader `fleet_config` and the schema file gain the `lane` key and the lane folder walk.
- Kickoff drops the option that names the agent and finds the agent from the folder.
- The send tool, the audit, the hang watch writer, and the decision log use the lane folder walk.
- Task management gains lane assignees, `claimed_by`, and the start refusal, with tests.
- The fleet specification and requirements describe lanes and peers.
- The example fleet moves to the lane layout.

## Open Questions

1. What happens when a lane name equals an agent name, such as a lane `builders` and an agent `builders`.
   - A: refuse at the configuration check, because an assignee or an address would be ambiguous (recommended).
   - B: let the agent win and refuse to assign to the lane by that name.
   Answered by the owner: A; the configuration check refuses it, and the error names both the lane and the agent.
2. What happens to a claim when its peer dies or is replaced.
   - A: the captain releases it by setting the todo back to `pending` (recommended; one rule, no new logic).
   - B: any peer may take a claim whose holder's pane is gone, found through the hang watch.
   Answered by the owner: A; the captain releases it by setting the todo back to `pending`.
3. Whether a peer may be moved between lanes by editing its `lane` key alone.
   - A: no; the folder must move too, and the check errors until it does (recommended; the folder is the truth).
   - B: yes; a tool moves the folder when the key changes.
   Answered by the owner: A; the folder must move too, and the check errors until it does.

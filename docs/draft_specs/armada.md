# Armada

## Status and Scope

Draft; nothing in it is implemented.
This proposal names the levels of a group of agents and says how today's lead and coordinator map onto them.
The other drafts in this change already use these terms: the captain is the role the shipped specs call the lead, and the quartermaster and the admiral take over the duties of the shipped coordinator role of [Agent Fleet Coordination](../specs/agent-fleet.md#coordinator-role).
Renaming the shipped specifications, skills, and tools is a separate later change, after the pending batch change lands; see Changes Elsewhere.

Requirement IDs in this draft carry `DRAFT` (`R-ARMADA-DRAFT-NNN`) and are not allocated.
On promotion they receive real IDs in the requirements document.

## Terms

The terms, each defined once here:

- Agent: an individual worker.
- Fleet: agents working toward shared objectives.
- Captain: an optional coordinator for one fleet.
- Armada: cooperating fleets.
- Quartermaster: the role that manages and distributes shared finite resources across fleets: compute, API rate limits and quotas, tokens, coding subscription budgets, model availability, and concurrent execution capacity.
  It may allocate, reserve, reclaim, and redistribute them by configured policy and the admiral's priorities.
- Admiral: the role that gives strategic direction.
  It sets cross-fleet priorities, assigns objectives, resolves competing priorities, sets resource policy, monitors progress, and forms and dissolves task forces.
- Task force: a temporary group of agents from several fleets for one objective.

The envoy, defined in [Envoy Agents](envoy-agents.md), stays an agent role; it is not a level.

## Requirements

These requirements say how the levels relate.

### R-ARMADA-DRAFT-001: Fleet Autonomy

Each fleet SHALL be able to run its own work without any other fleet, the quartermaster, or the admiral directing its day-to-day steps.

### R-ARMADA-DRAFT-002: Direct Fleet Messaging

Fleets SHALL be able to message each other directly, and SHALL NOT need the quartermaster in order to talk.
Across hosts, agent-fleet ships no messaging of its own; fleets use a native channel, an issue board, webhooks, or another method the user sets up.

### R-ARMADA-DRAFT-003: Quartermaster Governs Shared Resources

The quartermaster SHALL be the one role that allocates, reserves, reclaims, and redistributes the resources shared across fleets, by configured policy and the admiral's priorities.

### R-ARMADA-DRAFT-004: Strategy and Resources Stay Separate

The admiral SHALL set priorities and policy and SHALL NOT hold or move shared resources, and the quartermaster SHALL move resources and SHALL NOT set priorities.

### R-ARMADA-DRAFT-005: Optional Hierarchy

An armada SHALL be able to run with no admiral, and a fleet SHALL be able to run with no captain.

## Specification

This section says how the levels fit together.

### Principles

Traces To: R-ARMADA-DRAFT-001, R-ARMADA-DRAFT-002, R-ARMADA-DRAFT-003, R-ARMADA-DRAFT-004, R-ARMADA-DRAFT-005

- Fleet autonomy: a fleet plans, dispatches, lands, and reviews its own work.
- Peer-to-peer messaging: fleets message each other directly, by the channel order of [Channels](fleet-roles.md#channels) (native first, then the send tool) and its usual rules, and no quartermaster is needed to talk.
- The quartermaster governs shared resources: a fleet asks the quartermaster for shared capacity and returns what it does not use.
- Strategy and resources stay separate: the admiral decides what matters most, the quartermaster decides how finite things are split to serve it, and neither does the other's job.
- Optional hierarchy: every level above the fleet is optional, so an armada can run with no admiral, and the quartermaster then works from configured policy alone.

### Mapping Today's Terms

Traces To: R-ARMADA-DRAFT-003, R-ARMADA-DRAFT-004

- The lead becomes the captain.
  The shipped specs require a lead for each fleet, while a captain is optional; what runs a fleet with no captain is Open Question 1.
- The coordinator role splits.
  Its resource duties go to the quartermaster: backend capacity, budget pacing, thread limits, the heavy-run lock, model hosts, and the reallocation of shares between fleets in R-FLEET-125.
  Its priority duties go to the admiral: setting priorities, resolving competing ones, the operator-facing status notes, and routing denials and refusals to the operator.
  The duties that fit neither cleanly are Open Question 6.
- Ephemeral seats drawn from several fleets for one objective form a task force; an ephemeral seat from one fleet stays that fleet's seat, as [Fleet Roles](fleet-roles.md#ephemeral-agents) says.
- The envoy stays an agent role, and works with the owner inside one fleet.

### Example

Traces To: R-ARMADA-DRAFT-001, R-ARMADA-DRAFT-002, R-ARMADA-DRAFT-003, R-ARMADA-DRAFT-004

Three fleets, `atlas`, `beacon`, and `cobalt`, each in its own herdr workspace by the default of [Fleet Roles](fleet-roles.md#fleet-identity), share one coding subscription.
The admiral gives them the priorities that split the subscription window 60, 30, and 10 percent.
The quartermaster holds the policy that turns those shares into caps and enforces them.

1. The admiral sets the priorities, 60 for atlas, 30 for beacon, and 10 for cobalt, and the quartermaster applies them as caps on the window.
2. The fleets work.
   When beacon's captain needs a change in atlas's library, it messages atlas's captain directly, as `<name>@atlas`, since across fleets the full identity of [Fleet Roles](fleet-roles.md#fleet-identity) is required, and neither the quartermaster nor the admiral is involved in the conversation.
3. Atlas finishes its phase after using 40 of its 60 points.
   The quartermaster reclaims the 20 points atlas will not use.
4. The quartermaster redistributes the 20 points by the admiral's priorities among the fleets still working, in their 30 to 10 ratio: 15 to beacon and 5 to cobalt.
   The caps are now atlas 40, beacon 45, and cobalt 15.
5. When the next phase starts, the admiral sets new priorities, and the quartermaster resets the caps from them.

With no admiral, the quartermaster applies the last configured shares and redistributes by the ratio of those shares.
With no quartermaster, the fleets keep the shares as configured, nothing is redistributed, and they still talk.

### Task Forces

Traces To: R-ARMADA-DRAFT-004

The admiral forms a task force for one objective, names its members from several fleets, and dissolves it when the objective is met.
Its members are ephemeral seats, not in any fleet's `agents` map, so no tool records the task force; the admiral's brief names the objective and its members, and the fleets' captains read their seats' results as for any ephemeral seat.
How a task force is named, and how it is dissolved, is Open Question 5.

## Changes Elsewhere

This proposal edits no shipped specification, skill, or tool.
The renames below are a separate later change, made after the pending batch change lands, so it does not conflict with that change:

- Lead to captain, in these places:
  - [Agent Fleet Coordination](../specs/agent-fleet.md) and its requirements wherever the lead is named, including the kickoff `evergreen` block, the lead wake procedure, and the `--lead-name` option.
  - The fleet-monitor policy's `leads` entries and `lead` keys.
  - The `agents` map's `lead` field and the `lead/` folder of the decision log default path.
  - The agent-fleet, decision-log, and task-management skills and their references.
  - The scripts, tests, and generated files that name the lead.
- Coordinator to quartermaster plus admiral: the Coordinator Role section and requirements R-FLEET-030 to R-FLEET-041 and R-FLEET-125 split by duty as Mapping Today's Terms says; the `coordinator` policy keys, the coordinator state folders, the coordinator interfaces reference, and the coordinator wake instance follow.
- Flags: every `--lead` flag gains a `--captain` alias.
  The two are permanent aliases of each other, not a deprecation, so both keep working.
  Whether aliasing goes beyond flags is Open Question 7.
- Backend Capacity and Fleet Budget: the resource duties are the quartermaster's, in wording only.
- The other drafts: [Fleet Roles](fleet-roles.md), [Envoy Agents](envoy-agents.md), [Meta Repositories](meta-repos.md), [Numbered Peer Agents](peer-agents.md), [Work Log](work-log.md), and [Fleet Setup Check](fleet-setup-check.md) already use the new terms, and the cites of shipped text in them stay as the shipped specs word them until this later change.

## Open Questions

1. What runs a fleet with no captain.
   Answered by the owner: the admiral acts as the fleet's captain.
2. Whether one agent can hold both the admiral and quartermaster roles in a small armada.
   Answered by the owner: one role per agent still holds; when an armada has no quartermaster, the admiral covers the quartermaster's duties, keeping priorities and resource moves in separate records, as it acts as captain for a fleet with no captain.
3. Whether the admiral is the human owner or an agent by default.
   Answered by the owner: an agent by default, directed by the owner, usually through an envoy.
4. How the envoy relates to the admiral.
   Answered by the owner: either works; the owner talks to the admiral directly or through any envoy, and the admiral treats both as the owner's direction.
   The admiral may also have its own envoy, which makes the admiral's seat a small fleet of its own.
   The admiral may direct its own workers for small jobs or notifications, and may form a small temporary task force.
5. How task forces are named and dissolved.
   Answered by the owner: named for the objective in lowercase by the admiral, formed by a brief that lists members, and dissolved by the admiral's message when the objective is met, after which each captain closes its member seats.
6. Where the duties that fit neither role go: repository hygiene counts, seat watching, cross-host messaging, and the shared repository update relay.
   Answered by the owner: the quartermaster, as shared infrastructure, or the admiral when there is no quartermaster.
7. Whether aliasing applies beyond flags: config keys (`leads` and `captains`, `lead` and `captain` role values), environment variables, and tool output wording.
   Answered by the owner: aliases for every input name (flags, config keys, role values, environment variables), with one canonical spelling, `captain`, in output and in the files the tools write.
8. How fleets on different hosts message each other without the quartermaster, since a fleet stays on one host.
   Answered by the owner: agent-fleet ships no cross-host messaging.
   Fleets on different hosts use a native channel where the agent has one (for example Claude sessions messaging each other), an issue board the user configures (GitHub, GitLab, or another), webhooks, or any other method the user sets up.
   Setting that up is the user's choice.

# Armada

## Promotion and Terms

Traces To: R-ARMADA-001 through R-ARMADA-013 in [Armada Requirements](armada-requirements.md)

This specification promotes the armada draft and its eight owner answers from revision `f6e44ee`.
The captain brief authorizes the shipped renames now, superseding the draft's earlier instruction to wait for the pending batch change.
The existing [fleet specification](agent-fleet.md) defines individual fleet tools and procedures.

- Agent: an individual worker.
- Fleet: agents working toward shared objectives.
- Captain: an optional coordinator for one fleet.
- Armada: cooperating fleets.
- Quartermaster: an optional seat that takes from the admiral the duty of managing shared finite resources across fleets: compute, API rate limits and quotas, tokens, coding subscription budgets, model availability, and concurrent execution capacity.
- Admiral: the standing role giving strategic direction: cross-fleet priorities, objectives, competing-priority resolution, resource policy, progress monitoring, and task-force formation and dissolution; it also performs the quartermaster duties unless a separate quartermaster is configured.
- Grand admiral: an optional role above the admirals of several fleets; see [Grand Admiral](#grand-admiral).
- Task force: a temporary group of agents from several fleets for one objective.

The envoy stays an agent role, not a hierarchy level, and works with the owner inside one fleet.
One role per agent still holds; the quartermaster duties are part of the admiral role unless a separate quartermaster is configured, and acting as captain for a fleet with none follows the procedures below.

## Operation

Traces To: R-ARMADA-001, R-ARMADA-003, R-ARMADA-004, R-ARMADA-005, R-ARMADA-006, R-ARMADA-007, R-ARMADA-012

A fleet independently plans, dispatches, lands, and reviews its work.
For shared capacity it asks the admiral (or a configured quartermaster) and returns unused capacity.
The admiral decides what matters most and sets policy, and divides finite resources to serve those priorities unless a separate quartermaster is configured.
When one is configured, the quartermaster takes the resource duties, the admiral does not hold or move shared resources, and the quartermaster does not set priorities.

An armada with no admiral uses configured policy alone.
A fleet with no captain is directed by the admiral acting as its captain.
With no quartermaster configured, the common case, the admiral performs the quartermaster duties itself, keeping priority decisions and resource moves in separate records.
With neither an admiral nor a quartermaster, fleets keep configured shares and no redistribution occurs.

Repository hygiene counts, seat watching, cross-host messaging support, and the shared repository update relay belong to the admiral as shared infrastructure, or to a configured quartermaster.
This assigns operational responsibility without adding a cross-host transport.

## Grand Admiral

Traces To: R-ARMADA-013

A grand admiral directs the admirals of several fleets.
Where its instructions and another admiral's differ, the grand admiral's win.
A fleet with a different owner follows the grand admiral only after its own owner agrees, and its owner may decline.
A grand admiral grants no escalation and has no authority over another owner's agents, budgets, or machines; each owner's direction wins for their own fleet.

## Messaging

Traces To: R-ARMADA-002

Fleets communicate directly under [Safe-Send Integration](agent-fleet.md#safe-send-integration): native channels first, then the send tool where it can deliver.
Neither quartermaster nor admiral mediates a fleet-to-fleet conversation.
Across fleets, use the full identity `<name>@<fleet>`; individual fleet identity and role metadata are maintained separately from this hierarchy.

Agent-fleet ships no cross-host messaging.
Across hosts use a native channel available to the agent, such as Claude session messaging, an issue board configured by the user (GitHub, GitLab, or another), webhooks, or any other method the user sets up.
The transport and its setup are the user's choice.

## Owner Direction

Traces To: R-ARMADA-008, R-ARMADA-009

The admiral is an agent by default, directed by the owner, usually through an envoy.
The owner can also speak to the admiral directly or through any envoy.
The admiral may have its own envoy, making its seat a small fleet of its own.
It may direct its own workers for small jobs or notifications and may form a small temporary task force.

## Example

Traces To: R-ARMADA-001, R-ARMADA-002, R-ARMADA-003, R-ARMADA-004, R-ARMADA-005

Three fleets, `atlas`, `beacon`, and `cobalt`, each in its own herdr workspace by default, share one coding subscription.
The admiral gives them priorities splitting the subscription window 60, 30, and 10 percent.
The admiral (or a configured quartermaster) holds the policy turning those shares into caps and enforces them; this example shows a configured quartermaster.

1. The admiral sets priorities of 60 for atlas, 30 for beacon, and 10 for cobalt; the quartermaster applies the window caps.
2. The fleets work.
   When beacon's captain needs a change in atlas's library, it messages atlas's captain directly as `<name>@atlas`.
3. Atlas finishes its phase after using 40 of its 60 points.
   The quartermaster reclaims the unused 20 points.
4. The quartermaster redistributes those 20 points among the working fleets in their priority ratio, 30 to 10: 15 to beacon and 5 to cobalt.
   The caps become atlas 40, beacon 45, and cobalt 15.
5. At the next phase, the admiral sets new priorities and the quartermaster resets caps from them.

With no admiral, the quartermaster applies the last configured shares and redistributes by their ratio.
With neither admiral nor quartermaster, fleets retain configured shares, nothing is redistributed, and they still talk.

## Task Forces

Traces To: R-ARMADA-010

The admiral forms a task force for one objective by a brief listing its objective and members from several fleets.
It names the task force for that objective in lowercase.
Members are ephemeral seats outside every fleet's `agents` map; no tool records the task force.
Each captain reads its seats' results as for other ephemeral seats.
An ephemeral seat drawn from one fleet remains that fleet's seat and does not form a task force.
When the objective is met, the admiral sends the dissolution message and each captain closes its member seats.

## Migration

Traces To: R-ARMADA-003, R-ARMADA-004, R-ARMADA-011

The former lead is the captain throughout the shipped specifications, requirements, skills, tools, tests, and generated output.
This includes kickoff's `evergreen` block, the captain wake procedure, `--captain-name`, policy `captains` entries and `captain` keys, the `agents` map's `captain` field, and any former `lead/` default folder spelling, now `captain/`.
The current decision log's shared default remains [its storage contract](decision-log.md#storage).

The former coordinator duties split by responsibility:

- Resource duties go to the quartermaster: backend capacity, budget pacing, thread limits, the heavy-run lock, model hosts, and reallocating inter-fleet shares under R-FLEET-125.
- Priority duties go to the admiral: priorities, competing-priority resolution, operator-facing status notes, and routing denials and refusals to the operator.
- Shared infrastructure follows Operation above.

The existing R-FLEET-030 through R-FLEET-041 and R-FLEET-125 identities remain stable as their duty wording changes.
The policy keys, state fields, interfaces reference, wake instance, and backend and budget wording use the new roles.

Every old input name remains a permanent alias, including `--lead` and `--lead-name`, `leads` and `lead` keys and role values, coordinator inputs, and environment-variable spellings containing the old names.
The corresponding new forms use `captain`, `captains`, and `quartermaster`; strategy uses `admiral`.
Tools normalize accepted inputs before processing and write canonical names in output and maintained files; aliases are not deprecated.
The fleet-role catalog, role lifetimes, sender headers, and `--from` contract are specified separately in [Fleet Roles](fleet-roles.md).
Related proposals already use the new terms; their references to shipped text now point to its canonical names.

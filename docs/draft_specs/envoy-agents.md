# Envoy Agents

## Status and Scope

Draft; nothing in it is implemented.
This proposal adds one agent role, the envoy, beside the captain (the shipped specs' lead) and the worker roles, and the quartermaster and admiral roles of [Armada](armada.md), which split the shipped coordinator role of [Agent Fleet Coordination](../specs/agent-fleet.md#coordinator-role).
It does not change them.

Requirement IDs in this draft carry `DRAFT` (`R-ENVOY-DRAFT-NNN`) and are not allocated.
On promotion they receive real IDs in the requirements document.

An envoy is a coordination agent that works with the user or project owner, and the owner talks to it directly to direct the work.
A representative fleet with an envoy is in the [example fleet](meta-repos/examples/fleet-example.md).

## Why an Envoy

In a fleet where agents message each other with the send tool, their chatter fills the threads the user is watching.
The envoy gives the user one clean thread, free of that noise, to give direction and to work with the fleet directly.
It is a good idea for many fleets, so first-time setup asks about it.

## Requirements

These requirements say what an envoy is and is not.

### R-ENVOY-DRAFT-001: Owner-Facing Role

A fleet MAY have an envoy, an agent that works directly with the owner and that the owner directs.
It SHALL post todos and decision-log cards, and SHALL bring forward issues that need the owner's review.

### R-ENVOY-DRAFT-002: One Question at a Time

An envoy SHALL put each owner decision as one question at a time with lettered options and a recommendation.

### R-ENVOY-DRAFT-003: No Dispatch to Envoys

A captain SHALL NOT dispatch work to an envoy, except when the owner directs it or when the envoy has asked for a response.
The agent instructions SHALL state this rule, and code SHALL NOT enforce it.

### R-ENVOY-DRAFT-004: Envoy is a Meta Agent by Default

In a meta repository fleet, the envoy SHALL be a meta agent by default, able to make the meta changes the user asks for.
No meta work SHALL be dispatched to it unless the user approves, by adjusting the envoy's shipped `AGENTS.md`.

### R-ENVOY-DRAFT-005: Messages to an Envoy

Other agents SHALL message an envoy only when something needs the owner, such as an item for the owner's review, an escalation, or a decision-log card, or to answer the envoy's own request.
They SHALL NOT send it routine status, and the envoy SHALL pull status when the user asks.

### R-ENVOY-DRAFT-006: Onboarding Asks About an Envoy

Fleet onboarding SHALL ask the user specifically whether they want an envoy, and SHALL explain why one is a good idea for many fleets.

## Specification

This section says how an envoy fits the fleet.

### Role and Duties

Traces To: R-ENVOY-DRAFT-001, R-ENVOY-DRAFT-002

The envoy has an entry in the `agents` map like any agent, with `role: envoy` from the shipped list of [Fleet Roles](fleet-roles.md), a `purpose`, a `kind`, and no `captain`, since no captain dispatches to it.
Its default name is `Envoy`, and setup asks the user what to name it; a map without `role` keys finds it by the default name.
Its home `AGENTS.md` follows the per-agent structure in [Agent Fleet Coordination](../specs/agent-fleet.md#per-agent-agentsmd-structure).
Its duties are:

- Post todos on the task board with `todos.py`, and tell the captain where to find them.
- Record decision cards and answers with the `decision-log` skill, as [Decision Log](../specs/decision-log.md) defines; the card's `recorded_by.agent` is the envoy.
- Find issues that need the owner: open cards, questions agents left in the owner question folder, and findings a captain or reviewer reported.
- Grill the owner on each with the `grill-me` skill: one question at a time, lettered options, a recommendation, and a silent default, and record the owner's own words as the evidence of the answer.

### Dispatch Rule

Traces To: R-ENVOY-DRAFT-003

The rule is prose in the captain's `AGENTS.md` and in the envoy's own, as the [example fleet](meta-repos/examples/fleet-example.md) shows, and no tool refuses a dispatch.
A captain may dispatch to an envoy in two cases only: the owner told the captain to, or the envoy asked for a response, and the dispatch answers that request.
The daemon's hang and wake tracking treat an envoy like any other seat; the wake rules of [Agent Fleet Coordination](../specs/agent-fleet.md#fleet-monitor-daemon) do not make a captain dispatch to it.

### Messages and Status

Traces To: R-ENVOY-DRAFT-005

Other agents, the captain, the quartermaster, and the admiral included, message the envoy only for these:

- An item for the owner's review.
- An escalation that needs the owner.
- A decision-log card the owner must answer, which the message names by citation.
- An answer to a request the envoy made, sent after the envoy said it wants a response.

Routine status never goes to the envoy, so its thread stays clean.
The envoy pulls status itself when the user asks, from live sources: the task board, the decision log, the work log of [Work Log](work-log.md) once built, and `herdr agent list` for liveness.
An envoy that asks another agent for information says in the message that it wants a response, which tells that agent an answer is welcome.
The rule holds on every channel, native agent-to-agent messages and `herdr_send` alike, as [Channels](fleet-roles.md#channels) orders them, and it is prose in each agent's `AGENTS.md`; no tool refuses a message.

### Relation to the Admiral and the Quartermaster

The admiral sets strategy across fleets, and the quartermaster manages the resources fleets share; neither owns project work, as [Armada](armada.md) defines.
The envoy works inside one fleet, with the owner, and owns no shared resource and no cross-fleet priority.
Neither does the other's job.
The admiral and the quartermaster may message the envoy for the same reasons any agent may: an item for the owner's review, an escalation, a decision card, or an answer to the envoy's request, such as a shared-resource decision that needs the owner.
They send no routine status notes to the envoy; the operator status notes of the shipped coordinator duties go to their new owners as Armada says.
A fleet with no admiral or quartermaster can still have an envoy, and the envoy needs neither to work.
Whether the envoy speaks for the owner as the admiral is Open Question 1 of [Armada](armada.md#open-questions).

### Relation to the Decision Log

Traces To: R-ENVOY-DRAFT-001

The envoy is the usual writer of cards for owner decisions and the usual recorder of the owner's answers, but the log's rules are unchanged: any agent may add a card, and an answer carries the owner's words as evidence.
Captains read the log and apply answers, as [Decision Log](../specs/decision-log.md) and the fleet requirements say.
The envoy does not apply an answer to the work; it tells the captain.

### Commits to Meta

Traces To: R-ENVOY-DRAFT-004

In a fleet with a meta repository, the envoy is a meta agent by default.
It may commit to the meta repository whatever its `AGENTS.md` allows, such as the user's todos, notes, decision records, and configuration changes, by the rules of Meta Writes in [Meta Repositories](meta-repos.md#meta-writes).
The shipped envoy `AGENTS.md` does not allow pin commits, and `pin_owner` stays the captain unless the user changes both.
No captain dispatches meta work to the envoy.
The user may approve that by adjusting the shipped `AGENTS.md`, and the envoy then takes the work like any agent.

### Onboarding

Traces To: R-ENVOY-DRAFT-006

The envoy question is the `envoy` step of the one setup flow in [Fleet Setup Check](fleet-setup-check.md#the-setup-flow), asked for every fleet, with or without a meta repository.
It has lettered options: A yes (recommended for most fleets), B no.
Before the options it says why, from [Why an Envoy](#why-an-envoy): agents that message each other fill the threads the user is watching, and the envoy gives one clean thread for direction, todos, decisions, and owner reviews.
A yes answer adds the envoy to the `agents` map without a `captain`, creates its home and inbox from the example, and adds the dispatch rule to the captain's `AGENTS.md`.
A no answer changes nothing; whether the check asks again is Open Question 2 of [Fleet Setup Check](fleet-setup-check.md#open-questions).

## Open Questions

1. Whether an envoy may be a meta agent that commits to the meta repository.
   Answered by the owner: yes, and that is the default; no meta work is dispatched to it unless the user approves by adjusting its shipped `AGENTS.md`.
2. Whether the quartermaster or admiral may message an envoy directly.
   Answered by the owner: other agents, the quartermaster and admiral included, message the envoy only for items needing the owner or to answer its request, never routine status, and the envoy pulls status when asked.

# Envoy Agents

## Overview

This specification defines how an envoy fits the fleet, against the [Envoy Agents Requirements](envoy-agents-requirements.md).
The envoy is one agent role beside the captain and worker roles, and beside the quartermaster and admiral roles of [Armada](armada.md), which split the former coordinator duties of [Agent Fleet Coordination](agent-fleet.md#quartermaster-role).
It does not change them.
An envoy is a coordination agent that works with the user or project owner, and the owner talks to it directly to direct the work.
A representative fleet with an envoy is in the [example fleet](../../skills/agent-fleet/references/meta-repo-examples/fleet-example.md).

Traces To: R-ENVOY-001 through R-ENVOY-006

## Implementation Status

Nothing of this specification is implemented.
The envoy exists as agent instructions in the shipped examples, and the onboarding question belongs to the setup flow in [Fleet Setup Check](fleet-setup-check.md).
The example fleet writes the dispatch-free envoy entry with no `captain` key.

## Why an Envoy

Traces To: R-ENVOY-001, R-ENVOY-006

In a fleet where agents message each other with the send tool, their chatter fills the threads the user is watching.
The envoy gives the user one clean thread, free of that noise, to give direction and to work with the fleet directly.
It is a good idea for many fleets, so first-time setup asks about it.

## Role and Duties

Traces To: R-ENVOY-001, R-ENVOY-002

The envoy has an entry in the `agents` map like any agent, with `role: envoy` from the shipped list of [Fleet Roles](fleet-roles.md), a `purpose`, a `kind`, and no `captain`, since no captain dispatches to it.
Its default name is `Envoy`, and setup asks the user what to name it; a map without `role` keys finds it by the default name.
Its home `AGENTS.md` follows the per-agent structure in [Agent Fleet Coordination](agent-fleet.md#per-agent-agentsmd-structure).
Its duties are:

- Post todos on the task board with `todos.py`, and tell the captain where to find them.
- Record decision cards and answers with the `decision-log` skill, as [Decision Log](decision-log.md) defines; the card's `recorded_by.agent` is the envoy.
- Find issues that need the owner: open cards, questions agents left in the owner question folder, and findings a captain or reviewer reported.
- Grill the owner on each with the `grill-me` skill: one question at a time, lettered options, a recommendation, and a silent default, and record the owner's own words as the evidence of the answer.

## Dispatch Rule

Traces To: R-ENVOY-003

The rule is prose in the captain's `AGENTS.md` and in the envoy's own, as the [example fleet](../../skills/agent-fleet/references/meta-repo-examples/fleet-example.md) shows, and no tool refuses a dispatch.
A captain may dispatch to an envoy in two cases only: the owner told the captain to, or the envoy asked for a response, and the dispatch answers that request.
The daemon's hang and wake tracking treat an envoy like any other seat; the wake rules of [Agent Fleet Coordination](agent-fleet.md#fleet-monitor-daemon) do not make a captain dispatch to it.

## Messages and Status

Traces To: R-ENVOY-005

Other agents, the captain, the quartermaster, and the admiral included, message the envoy only for these:

- An item for the owner's review.
- An escalation that needs the owner.
- A decision-log card the owner must answer, which the message names by citation.
- An answer to a request the envoy made, sent after the envoy said it wants a response.

Routine status never goes to the envoy, so its thread stays clean.
The envoy pulls status itself when the user asks, from live sources: the task board, the decision log, the work log of [Work Log](../specs/work-log.md), and `herdr agent list` for liveness.
An envoy that asks another agent for information says in the message that it wants a response, which tells that agent an answer is welcome.
The rule holds on every channel, native agent-to-agent messages and `herdr_send` alike, as [Channels](fleet-roles.md#channels) orders them, and it is prose in each agent's `AGENTS.md`; no tool refuses a message.

## Relation to the Admiral and the Quartermaster

Traces To: R-ENVOY-005

The admiral sets strategy across fleets and manages the resources fleets share unless a separate quartermaster is configured; their ownership follows [Armada](armada.md).
The envoy works inside one fleet, with the owner, and owns no shared resource and no cross-fleet priority.
Neither does the other's job.
The admiral and the quartermaster may message the envoy for the same reasons any agent may: an item for the owner's review, an escalation, a decision card, or an answer to the envoy's request, such as a shared-resource decision that needs the owner.
They send no routine status notes to the envoy; the admiral sends operator status notes under Armada.
A fleet with no admiral or quartermaster can still have an envoy, and the envoy needs neither to work.
The owner may direct the admiral directly or through any envoy under [Owner Direction](../specs/armada.md#owner-direction).

## Relation to the Decision Log

Traces To: R-ENVOY-001

The envoy is the usual writer of cards for owner decisions and the usual recorder of the owner's answers, but the log's rules are unchanged: any agent may add a card, and an answer carries the owner's words as evidence.
Captains read the log and apply answers, as [Decision Log](decision-log.md) and the fleet requirements say.
The envoy does not apply an answer to the work; it tells the captain.

## Commits to Meta

Traces To: R-ENVOY-004

In a fleet with a meta repository, the envoy is a meta agent by default.
It may commit to the meta repository whatever its `AGENTS.md` allows, such as the user's todos, notes, decision records, and configuration changes, by the rules of [Meta Writes](meta-repos.md#meta-writes) in [Meta Repositories](meta-repos.md).
The shipped envoy `AGENTS.md` does not allow pin commits, and `pin_owner` stays the captain unless the user changes both.
No captain dispatches meta work to the envoy.
The user may approve that by adjusting the shipped `AGENTS.md`, and the envoy then takes the work like any agent.

## Onboarding

Traces To: R-ENVOY-006

The envoy question is the `envoy` step of the one setup flow in [Fleet Setup Check](fleet-setup-check.md#the-setup-flow), asked for every fleet, with or without a meta repository.
It has lettered options: A yes (recommended for most fleets), B no.
Before the options it says why, from [Why an Envoy](#why-an-envoy): agents that message each other fill the threads the user is watching, and the envoy gives one clean thread for direction, todos, decisions, and owner reviews.
A yes answer adds the envoy to the `agents` map without a `captain`, creates its home and inbox from the example, and adds the dispatch rule to the captain's `AGENTS.md`.
A no answer changes nothing; whether the check asks again is Open Question 2 of [Fleet Setup Check](fleet-setup-check.md#decisions).

## Decisions

The owner answered both questions the draft left open.

1. Whether an envoy may be a meta agent that commits to the meta repository.
   Answered by the owner: yes, and that is the default; no meta work is dispatched to it unless the user approves by adjusting its shipped `AGENTS.md`.
2. Whether the quartermaster or admiral may message an envoy directly.
   Answered by the owner: other agents, the quartermaster and admiral included, message the envoy only for items needing the owner or to answer its request, never routine status, and the envoy pulls status when asked.

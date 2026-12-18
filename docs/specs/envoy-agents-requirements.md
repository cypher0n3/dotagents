# Envoy Agents Requirements

## Overview

This document defines the requirements for the envoy, an owner-facing agent that gives the user one clean thread to direct the fleet.
The [Envoy Agents](envoy-agents.md) specification describes how these requirements are met.
An envoy is a coordination agent that works with the user or project owner, and the owner talks to it directly to direct the work.
The role is one agent role beside the captain and the worker roles; it does not change them.

## Requirements

Each requirement preserves its number from the approved envoy draft, with `DRAFT` removed.
Nothing of this document is implemented yet; the envoy rules live in agent instructions and in the onboarding question of the setup flow, which is also not built.

### R-ENVOY-001: Owner-Facing Role

A fleet MAY have an envoy, an agent that works directly with the owner and that the owner directs.
It SHALL post todos and decision-log cards, and SHALL bring forward issues that need the owner's review.

### R-ENVOY-002: One Question at a Time

An envoy SHALL put each owner decision as one question at a time with lettered options and a recommendation.

### R-ENVOY-003: No Dispatch to Envoys

A captain SHALL NOT dispatch work to an envoy, except when the owner directs it or when the envoy has asked for a response.
The agent instructions SHALL state this rule, and code SHALL NOT enforce it.

### R-ENVOY-004: Envoy is a Meta Agent by Default

In a meta repository fleet, the envoy SHALL be a meta agent by default, able to make the meta changes the user asks for.
No meta work SHALL be dispatched to it unless the user approves, by adjusting the envoy's shipped `AGENTS.md`.

### R-ENVOY-005: Messages to an Envoy

Other agents SHALL message an envoy only when something needs the owner, such as an item for the owner's review, an escalation, or a decision-log card, or to answer the envoy's own request.
They SHALL NOT send it routine status, and the envoy SHALL pull status when the user asks.

### R-ENVOY-006: Onboarding Asks About an Envoy

Fleet onboarding SHALL ask the user specifically whether they want an envoy, and SHALL explain why one is a good idea for many fleets.

# Agent Kinds Requirements

## Overview

These requirements define the optional seat-setting commands of an agent kind.
[Task Delivery](agent-fleet.md#task-delivery) describes the kind fields and [Generated Commands](fleet-config.md#generated-commands) the launch templates.

## Requirements

Each requirement below carries the next free `R-FLEET` number, continuing the [Decision Log Requirements](decision-log-requirements.md), whose last requirement is R-FLEET-251.

### R-FLEET-252: Seat Model and Effort Commands

A kind MAY define `model_command` and `effort_command`, slash-command templates that change a running seat's model and effort.
The agent-kinds schema SHALL accept each as an optional string, and SHALL require `model_command` to start with `/` and contain `{model}`, and `effort_command` to start with `/` and contain `{effort}`.
The send that carries one SHALL follow the slash-command rule of Safe-Send Integration.

Rationale: A seat's model or effort changes through its own command, and a mistyped or merged send changes nothing or the wrong thing.

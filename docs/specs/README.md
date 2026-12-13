# Specifications

## Overview

This directory holds specifications for designs this repository implements.
A proposal starts in [Draft Specifications](../draft_specs/README.md) and moves here when it is built.

## Implemented Designs

- [Shared Agent Templates](shared-agent-templates.md) - one source file per agent in `agent_sources/`, generated into Claude Code, Codex, and Cursor agents and Hermes personalities, read directly by Xorc, and installed by both installers.
- [Agent Fleet Coordination](agent-fleet.md) - a lead agent coordinating worker agents in herdr panes through file-based state, enforced safe-send gates, the leader-wake daemon, and the coordinator role, against the [Agent Fleet Coordination Requirements](agent-fleet-requirements.md).
- [YAML Lite and Schema Lite](yaml-lite.md) - the standard-library round-trip YAML subset library, JSON Schema subset validator, and locked file writes under `skills/_lib/`.
- [Fleet Configuration and Agent File Layout](fleet-config.md) - the `fleet-config.yaml` file that places agent homes, inboxes, and the decision log, with its discovery, precedence, and legacy fallback, shared by the `agent-fleet` and `decision-log` skills, against the [Agent Fleet Coordination Requirements](agent-fleet-requirements.md).
- [Decision Log](decision-log.md) - the standalone `decision-log` skill, a CLI over one YAML file of lettered decision and question cards with cited operator rulings.
- [Tolerant CLI](cli-tolerance.md) - the tolerant command-line rules every skill tool follows (position-independent switches, closed synonym tables, case-insensitive letters and enums, derived defaults, corrected usage examples), the shared `skills/_lib/cli_tolerance` helper, and each tool's table, against the [Tolerant CLI Requirements](agent-fleet-requirements.md#tolerant-cli-requirements).

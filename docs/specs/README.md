# Specifications

## Overview

This directory holds specifications for designs this repository implements.
A proposal starts in [Draft Specifications](../draft_specs/README.md) and moves here when it is built.

## Implemented Designs

- [Shared Agent Templates](shared-agent-templates.md) - one source file per agent in `agent_sources/`, generated into Claude Code, Codex, and Cursor agents and Hermes personalities, read directly by Xorc, and installed by both installers.
- [Agent Fleet Coordination](agent-fleet.md) - a lead agent coordinating worker agents in herdr panes through file-based state, enforced safe-send gates, the daemon and the coordinator role, with fleet-monitor and the canonical messaging contract, against the [Agent Fleet Coordination Requirements](agent-fleet-requirements.md).
- [YAML Lite and Schema Lite](yaml-lite.md) - the standard-library round-trip YAML subset library, JSON Schema subset validator, and locked file writes under `skills/_lib/`.
- [Fleet Configuration and Agent File Layout](fleet-config.md) - the `fleet-config.yaml` file that places agent homes, inboxes, and the decision log, with agent and lane folders, instruction order, whole-file selection, and the selected file's `agents` map and the tool that edits it and launches agents from it, shared by the `agent-fleet` and `decision-log` skills, against the [Agent Fleet Coordination Requirements](agent-fleet-requirements.md).
- [Desktop Notifications](fleet-notifications.md) - the desktop notifications the daemon and the outside watchdog send, the notifier module, the notify policy, and failure handling, against the [Agent Fleet Coordination Requirements](agent-fleet-requirements.md), with agent notes to the operator and detailed notification text against the [Agent Note Requirements](agent-notes-requirements.md).
- [Decision Log](decision-log.md) - the standalone `decision-log` skill, a CLI over one YAML file of lettered decision and question cards with cited operator rulings.
- [Tolerant CLI](cli-tolerance.md) - the tolerant command-line rules every skill tool follows (position-independent switches, closed synonym tables, case-insensitive letters and enums, derived defaults, corrected usage examples), the shared `skills/_lib/cli_tolerance` helper, and each tool's table, against the [Tolerant CLI Requirements](agent-fleet-requirements.md#tolerant-cli-requirements), with command input from a YAML or JSON document against the [Command Input Requirements](cli-input-requirements.md).
- [Tool-Maintained File Repair](file-repair.md) - how a tool repairs unambiguous hand-edit drift in the files it maintains, with a copy in the temporary directory first, through the shared `skills/_lib/file_repair` helper, against the [Tool-Maintained File Repair Requirements](agent-fleet-requirements.md#tool-maintained-file-repair-requirements).
- [External Skills](external-skills.md) - user-configured skill folders, listed in an untracked configuration file and installed into `skills/` for every tool through `path:` sources, against the [External Skills Requirements](external-skills-requirements.md).
- [Private Forks](private-forks.md) - a private copy that follows public `main` by fast-forward or merge, adds only private-only files and skills, guards against publishing private commits, and syncs through one script run by a GitLab job or, with `just private-fork-sync`, on the user's own machine, against the [Private Forks Requirements](private-forks-requirements.md).
- [Fleet Budget](fleet-budget.md) - the append-only budget record store, per-pool windows with drift alarms, day lines and step-aware projections, the five-minute budget watch with STOP, BREACH, jump, floor, and amount alerts, and cost hints, against the [Budget Records and Watch Requirements](agent-fleet-requirements.md#budget-records-and-watch-requirements).
- [Task Management](task-management.md) - the `todos.py` command-line tool and its `todos_lib` package over one YAML task file: commands and flags, file format and its validation on load and write, task IDs and subtasks, dependencies, dry runs, locking and atomic writes, output formats, and exit codes, against the [Task Management Requirements](task-management-requirements.md).
- [Fleet Configuration Folder](config-paths.md) - fleet configuration under `~/.config/agent-fleet/`, shared CLI and external skill settings under `~/.config/dotagents/`, and old fleet folders moved by explicit operational adoption with installed launchd jobs kept in their state, against the [Configuration Folder Requirements](config-paths-requirements.md).
- [Backend Capacity](backend-capacity.md) - the host-wide local and cloud backend registry, `fleet_backends.py` management tool, agent classification, review-wake backend lines, cross-fleet `usage` capacity view, and host-scoped single-fleet coordinator role, against the [Backend Capacity Requirements](agent-fleet-requirements.md#backend-capacity-requirements).

## Lane Contracts

[Peer Agents in Lanes Requirements](peer-agents-requirements.md) is implemented across the fleet layout, coordination, and task-management specifications.

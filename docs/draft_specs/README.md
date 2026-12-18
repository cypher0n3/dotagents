# Draft Specifications

## Overview

This directory contains proposals that are not yet promoted to specifications.
Drafts do not change the [agent authoring contract](../docs_standards/agent_authoring.md).

## Proposals

This section lists each draft and what of it is implemented.

- [External Skills: Git Sources](external-skills-git-sources.md) - `url:` sources that the installer clones and updates, the unbuilt second step of [External Skills](../specs/external-skills.md).
  Nothing of it is implemented, and the installer rejects a `url:` entry until it is.
- [Meta Repositories](meta-repos.md) - fleets over a meta repository whose child repositories are submodules: worktree layout, pin commits, and first-time setup with the user.
  Nothing of it is implemented.
- [Peer Agents in Lanes](peer-agents.md) - peers that work one lane in a lane folder, `agents/+<lane>/`, with free names, a shared lane `AGENTS.md`, and separate inboxes.
  Nothing of it is implemented.
- [Envoy Agents](envoy-agents.md) - an owner-facing agent that gives the user one clean thread to direct the fleet, post todos and decisions, and review issues, and that other agents message only for owner items.
  Nothing of it is implemented.
- [Work Log](work-log.md) - a stable, append-only log of what was done and learned, one file per day in month folders, with create, append, read, and forced-delete commands, as a sister to the decision log and the task board.
  Nothing of it is implemented.
- [Armada](armada.md) - the levels of a group of agents (agent, fleet, captain, armada, quartermaster, admiral, task force), how today's lead and coordinator map onto them, and a worked example of three fleets sharing one subscription.
- [Agents Folder Layout](agents-folder-layout.md) - one `agents/` folder per repository holding the fleet config, shared records in `_data/`, and one folder per agent with its own inbox and `AGENTS.md`.
  Nothing of it is implemented.
- [Fleet Roles](fleet-roles.md) - a shipped role list (captain, envoy, quartermaster, admiral, builder, reviewer, and more) that names each role's subagents, agent names kept apart from roles, and herdr senders identified by name instead of role.
  Nothing of it is implemented.
- [Fleet Setup Check](fleet-setup-check.md) - a read-only setup check script for the `agent-fleet` skill that reports what is present, missing, or wrong, and the one setup flow an agent runs with the user from its output.
  The check script is implemented; the setup flow is not.

External Skills (its `path:` sources) and Private Forks have been promoted into [External Skills](../specs/external-skills.md) and [Private Forks](../specs/private-forks.md), each with its requirements.
The agent notes proposal has been promoted into [Desktop Notifications](../specs/fleet-notifications.md#agent-notes) and [Agent Note Requirements](../specs/agent-notes-requirements.md).
The fleet no-idle proposal has been promoted into [Agent Fleet Coordination Requirements](../specs/agent-fleet-requirements.md) and [Agent Fleet Coordination](../specs/agent-fleet.md).
The fleet agents proposal has been promoted into [Fleet Configuration and Agent File Layout](../specs/fleet-config.md) and [Agent Fleet Coordination Requirements](../specs/agent-fleet-requirements.md), and it is implemented.
The configuration folder proposal has been promoted into [Fleet Configuration Folder](../specs/config-paths.md) and [Configuration Folder Requirements](../specs/config-paths-requirements.md).
The command input proposal has been promoted into [Tolerant CLI](../specs/cli-tolerance.md#command-input) and [Command Input Requirements](../specs/cli-input-requirements.md).
The backend capacity proposal has been promoted into [Backend Capacity](../specs/backend-capacity.md) and [Agent Fleet Coordination Requirements](../specs/agent-fleet-requirements.md).

An implemented draft moves to [Specifications](../specs/README.md), as [Shared Agent Templates](../specs/shared-agent-templates.md) did, and a proposal for another project belongs in that project.

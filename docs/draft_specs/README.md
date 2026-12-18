# Draft Specifications

## Overview

This directory contains proposals that are not yet promoted to specifications.
Drafts do not change the [agent authoring contract](../docs_standards/agent_authoring.md).

## Proposals

This section lists each draft and what of it is implemented.

- [External Skills: Git Sources](external-skills-git-sources.md) - `url:` sources that the installer clones and updates, the unbuilt second step of [External Skills](../specs/external-skills.md).
  Nothing of it is implemented, and the installer rejects a `url:` entry until it is.

External Skills (its `path:` sources) and Private Forks have been promoted into [External Skills](../specs/external-skills.md) and [Private Forks](../specs/private-forks.md), each with its requirements.
The agent notes proposal has been promoted into [Desktop Notifications](../specs/fleet-notifications.md#agent-notes) and [Agent Note Requirements](../specs/agent-notes-requirements.md).
The fleet no-idle proposal has been promoted into [Agent Fleet Coordination Requirements](../specs/agent-fleet-requirements.md) and [Agent Fleet Coordination](../specs/agent-fleet.md).
The fleet agents proposal has been promoted into [Fleet Configuration and Agent File Layout](../specs/fleet-config.md) and [Agent Fleet Coordination Requirements](../specs/agent-fleet-requirements.md), and it is implemented.
The configuration folder proposal has been promoted into [Fleet Configuration Folder](../specs/config-paths.md) and [Configuration Folder Requirements](../specs/config-paths-requirements.md).
The command input proposal has been promoted into [Tolerant CLI](../specs/cli-tolerance.md#command-input) and [Command Input Requirements](../specs/cli-input-requirements.md).
The backend capacity proposal has been promoted into [Backend Capacity](../specs/backend-capacity.md) and [Agent Fleet Coordination Requirements](../specs/agent-fleet-requirements.md).
The work log proposal has been promoted into [Work Log](../specs/work-log.md) and [Work Log Requirements](../specs/work-log-requirements.md).
The meta repositories proposal has been promoted into [Meta Repositories](../specs/meta-repos.md) and [Meta Repositories Requirements](../specs/meta-repos-requirements.md); its worktree, pin, and check tool `fleet_meta.py` is implemented, and the parts still unbuilt are listed in [Not Yet Implemented](../specs/meta-repos.md#not-yet-implemented).
The envoy agents proposal has been promoted into [Envoy Agents](../specs/envoy-agents.md) and [Envoy Agents Requirements](../specs/envoy-agents-requirements.md); its onboarding question follows the setup flow of [Fleet Setup Check](../specs/fleet-setup-check.md).
The agent mail proposal has been promoted into [Agent Mail](../specs/agent-mail.md) and [Agent Mail Requirements](../specs/agent-mail-requirements.md), and it is implemented.

An implemented draft moves to [Specifications](../specs/README.md), as [Shared Agent Templates](../specs/shared-agent-templates.md) did, and a proposal for another project belongs in that project.

## Promoted Roles and Setup

[Fleet Roles](../specs/fleet-roles.md) and [Fleet Setup Check](../specs/fleet-setup-check.md) are implemented and promoted with their requirements.
Detected-agent registration remains governed by [Detected Agents](../specs/fleet-config.md#detected-agents), including the ephemeral exclusion.

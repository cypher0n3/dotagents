# Draft Specifications

## Overview

This directory contains proposals that are not yet promoted to specifications.
Each draft below states what is implemented.
Drafts do not change the [agent authoring contract](../docs_standards/agent_authoring.md).

## Proposals

This section lists each draft and what is implemented.

- [External Skills: Git Sources](external-skills-git-sources.md) - `url:` sources that the installer clones and updates, the unbuilt second step of [External Skills](../specs/external-skills.md).
  Nothing of it is implemented, and the installer rejects a `url:` entry until it is.

External Skills (its `path:` sources) and Private Forks have been promoted into [External Skills](../specs/external-skills.md) and [Private Forks](../specs/private-forks.md), each with its requirements.
The fleet no-idle proposal has been promoted into [Agent Fleet Coordination Requirements](../specs/agent-fleet-requirements.md) and [Agent Fleet Coordination](../specs/agent-fleet.md).

An implemented draft moves to [Specifications](../specs/README.md), as [Shared Agent Templates](../specs/shared-agent-templates.md) did, and a proposal for another project belongs in that project.

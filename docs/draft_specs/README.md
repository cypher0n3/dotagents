# Draft Specifications

## Overview

This directory contains proposals that are not yet promoted to specifications.
Each draft below states what is implemented.
Drafts do not change the [agent authoring contract](../docs_standards/agent_authoring.md).

## Proposals

This section lists each draft and what is implemented.

- [External Skills](external-skills.md) - user-configured skill folders and git repositories, listed in an untracked configuration file and installed into `skills/` for every tool.
  Its first step, `path:` sources, is implemented.

- [Private Forks](private-forks.md) - a supported pattern for a private copy that follows public `main` by fast-forward or merge, adds only private-only files, installs private skills from a built-in `private-skills/` folder, scaffolded by `just private-skill-new`, and guards against publishing private commits.
  It is implemented, with generic templates and `just private-fork-setup`.

- [Agent Notes to the Operator](agent-notes.md) - a fleet lead or coordinator sends the operator an urgent or FYI desktop note with real detail, recorded as a card, and every fleet notification carries detail.
  Nothing is implemented.

- [Command Input From YAML](cli-input.md) - every tolerant agent CLI takes its subcommands and options, or several operations at once, from a YAML or JSON file or piped stdin.
  Nothing is implemented.

- [One Configuration Folder](config-paths.md) - every dotagents configuration file under `~/.config/dotagents/`, one file per area and one folder per fleet, with old paths moved on first use.
  Nothing is implemented.

The fleet no-idle proposal has been promoted into [Agent Fleet Coordination Requirements](../specs/agent-fleet-requirements.md) and [Agent Fleet Coordination](../specs/agent-fleet.md).

An implemented draft moves to [Specifications](../specs/README.md), as [Shared Agent Templates](../specs/shared-agent-templates.md) did, and a proposal for another project belongs in that project.

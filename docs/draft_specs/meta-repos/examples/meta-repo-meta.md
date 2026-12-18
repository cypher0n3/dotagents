# Example Meta Repository `meta.md`

## Overview

This is a starting point for the `meta.md` of a meta repository.
Setup copies it and adjusts it with the user.
It orients an agent quickly, and it does not repeat the README or the rules in `AGENTS.md`.

## Project Summary

`example-meta` is the workspace repository for the example project.
It holds the work tracking and tooling for the project, and it records which commit of each child is current.
The product code lives in the children.

## Children

- `app`: the application.
- `lib`: the library the application uses.

The list comes from `.gitmodules`; keep the descriptions here to one line each.

## Repository Boundaries

Belongs here:

- Work queues, briefs, and reports.
- Fleet configuration and agent homes.
- Host-independent tooling and recipes.

Belongs in a child, never here:

- Code, tests, and fixtures.
- Requirements, specifications, and user documentation.

Never committed:

- Logs, raw session dumps, build outputs, and secrets.
- Host-specific rules and settings; these stay in the untracked `local/` folder.

## Layout

- `app/` and `lib/`: the children, as submodules.
- `app_worktrees/` and `lib_worktrees/`: the only place for child worktrees; Git ignores their contents.
- `docs/owner/open_questions/`: where agents leave questions for the owner.
- `local/`: untracked host-specific files.
- `AGENTS.md`: rules for every agent working here.
- `justfile`: recipes for `setup`, `sync`, `status`, `wt-add`, and `lint`.

## Where to Look

- Agent rules: `AGENTS.md`
- Product overview: `app/README.md`

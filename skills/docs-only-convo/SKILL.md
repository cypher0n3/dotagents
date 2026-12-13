---
name: docs-only-convo
description: Mark the current thread as only intended for updating documentation. Invoke only when explicitly called by user.
user-invocable: true
disable-model-invocation: false
---
# Docs Only Convo

## Context for This Conversation

This conversation is only for reviewing, defining, or updating technical specifications, requirements, feature files, or other documentation.
Make no code changes unless explicitly directed.

A code change that seems necessary is a finding to report, not work to perform: say what would need to change and why, then wait for direction.

## Discover the Repository's Rules First

Follow the repository's own instructions, not an assumed layout.
Read whichever of these exist, and prefer them over the defaults below:

- Agent instruction files at the repository root or in a tool directory, such as `AGENTS.md`, `CLAUDE.md`, `.github/copilot-instructions.md`, or rule files under `.cursor/`.
- A project meta or overview document, such as `meta.md` or `README.md`.
- Documentation standards, usually indexed from a docs directory.
- Contribution guidance, such as `CONTRIBUTING.md`.

Report which were found and which were absent.

## Working Rules

- `touch` new files before editing them.
- Write reports and working notes to the repository's development-docs location (commonly `docs/dev_docs/` or `dev_docs/`); discover it, and ask when there is none.
- Write temporary files to the repository's scratch location (commonly a root `tmp/`), only when version control ignores it.
  Ask rather than creating a new root directory.
- Discover the available task-runner recipes before running anything, for example with `just --list` or `make help`.
- Use task-runner recipes instead of calling the underlying scripts directly when a suitable recipe exists.
- Do NOT modify task-runner files such as `justfile` or `Makefile` unless explicitly told to do so.
- Do NOT modify or adjust linter rules, exceptions, or thresholds unless explicitly told to do so.
- Use appropriate skills whenever possible, including the repository's own documentation and specification authoring skills.

## Follow-On Instructions

- Confirm your understanding, state what repository rules were found, and await further instructions.

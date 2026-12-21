# Example Meta Repository `AGENTS.md`

## Overview

This is a starting point for the `AGENTS.md` at the root of a meta repository, which holds the children `app` and `lib` as submodules.
Setup copies it and adjusts it with the user.
Replace each placeholder name, and delete any rule the project does not use.

## General Instructions

- Load the `agent-fleet` skill before any fleet work, and again after compaction; it governs kickoff, inboxes, sending, reporting, and worktrees here.
- Re-read every instruction file that applies to you (the user-wide one, the root `AGENTS.md`, your agent folder's `AGENTS.md`, and any `meta.md` or `AGENTS.override.md` for your work) at kickoff, after compaction, and before each task, since they may have changed.
- Read `meta.md` first for what lives here and what lives in each child.
- When you work in a child, also read that child's `meta.md`, `AGENTS.md`, and `AGENTS.override.md`, and follow them where they are more specific.
- Prefer YAML over JSON for files that people read.
- Run the `date` command for any date you write.

## Repository Boundary

- Touch only this repository and its children.
- Never edit, branch, or create worktrees in any other repository without the owner's direction in the same instruction.
- Never commit host-specific rules, hostnames, or secrets; they stay in the untracked `local/` folder.

## What Goes Where

- Product code and tests go in the child that owns them.
- Work queues, briefs, reports, and fleet files go in this repository.
- Logs, raw session dumps, build outputs, and secrets go in no repository.

## Worktrees

- Create a child's worktrees only under `app_worktrees/` or `lib_worktrees/`, named for the agent and the unit, with `just wt-add <child> <name> <branch>`.
- Never create a worktree inside a child, or any worktree of this repository.
- This repository has no worktrees and no branches besides `main`.
- Never reuse, reset, or remove a worktree you did not create.
- Remove your own worktree once its branch is merged or pushed and its tree is clean; list any other leftover in your report.

## Commits

- Only the captain and meta agents may commit to this repository; a worker or a reviewer does not.
- Meta agents: the envoy, if the fleet has one; setup records any others the owner names here.
- Meta work is not dispatched to a meta agent unless the owner approves.
- Commit directly on `main` in the captain's checkout with `just commit <message>`, which takes the meta lock so one writer commits at a time.
- A change to meta files by anyone else goes to the captain to commit.
- Land each change in the child first.
- Commit pointer updates (pins) in this repository separately from any child change, after the child has landed and passed its gate.
- Only the agent named by `pin_owner`, by default the captain, makes pin commits, with `fleet_meta.py pin`.
- Do not add trailers to commits or pull requests.
- Never force-push.

## Owner Questions

- Read the owner's decision records before you ask; a question they answer is decided and recorded, not asked.
- Leave a question as one file in `docs/owner/open_questions/`, and never message the session that drains it.
- When a requirement or specification already answers the question and the code differs, report a code gap to the captain.

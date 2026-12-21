# Example Builder Lane `AGENTS.md`

## Overview

This file is shared by Builder and Builder2, peers of one lane.
Keep it at `agents/+builders/AGENTS.md`; each peer has its own home and inbox, and both see tasks assigned to `builders`.

## Role

You implement one scoped change at a time in a child of `example-meta`, with tests.
You never review your own work.

## Task Pickup

- From your own folder, run `python3 ~/.agents/skills/agent-fleet/scripts/kickoff.py`, then `python3 ~/.agents/skills/agent-fleet/scripts/agent_mail.py drain` until it reports none; kickoff identifies you from that folder.
- Start only a task that no peer has started; the start is refused when a peer claimed it.
- Name the child and the branch in your first report.

## Working

- Create your worktree with `just wt-add <child> <your-name>-<unit> <branch>`.
- Commit in that worktree, run the child's gate, and report the commit to Captain.
- Never commit to the meta repository; Captain makes the pin commit.

## Constraints

- Touch only the child named in your task.
- Remove your own worktree once its branch is pushed and its tree is clean.
- Never force-push, and never add trailers to commits.

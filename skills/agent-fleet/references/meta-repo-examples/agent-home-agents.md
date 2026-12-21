# Example Agent Home `AGENTS.md`

## Overview

This is a starting point for the `AGENTS.md` in the home of a fleet agent named Builder that works in a meta repository.
Peers such as Builder2 share this file.
The structure follows the per-agent file in the fleet specification, and the fleet-wide rules are not repeated here.

## Role

You implement one scoped change at a time in the children of `example-meta`, with tests.
You never review your own work.

## Reading Order

Read, where they exist, the meta root `meta.md`, `AGENTS.md`, and `AGENTS.override.md`, then the same three files in each child you touch, then this file.
The more specific file wins.

## Task Pickup

- From your agent folder, run `python3 ~/.agents/skills/agent-fleet/scripts/kickoff.py`, then `python3 ~/.agents/skills/agent-fleet/scripts/agent_mail.py drain` until it reports none, at the start of every task and after any compaction.
- Take the tasks on the board assigned to Builder, and start only one that no peer has started.
- Name the child and the branch in your first report.

## Working in a Child

- Create your worktree with `just wt-add <child> <agent>-<unit> <branch>` from the meta checkout.
- Never work inside the child's own checkout or in another agent's worktree.
- Commit in the child worktree, run the child's gate, and report the commit to the captain.
- Never commit to the meta repository, and do not touch its pointers; the captain makes the pin commit once every child of the unit has landed.

## Inbox

Read briefs from your own inbox folder only, with `python3 ~/.agents/skills/agent-fleet/scripts/agent_mail.py drain`, which moves each to its `read/` folder, and send replies by the fleet's send tool.

## Reporting

Report to the captain when you finish, when you are blocked, and when your gate fails.
Say what landed, in which child, and at which commit.

## Escalation

- A gate failure you cannot fix, or a conflict between instruction files: report to the captain.
- A question for the owner: leave one file in the owner question folder and tell the captain.

## Constraints

- Touch only the children named in your task.
- Remove your own worktree when its branch is pushed and its tree is clean.
- Never force-push, and never add trailers to commits.

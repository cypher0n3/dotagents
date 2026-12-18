# Example Fleet in a Meta Repository

## Overview

This is a representative fleet for a meta repository: one captain, two numbered workers that share a home, one reviewer, and one envoy.
Setup copies it and adjusts it with the user.
Names, repositories, and commands are placeholders.
The role homes are [Captain](fleet-example/captain-agents.md), [Builder](fleet-example/builder-agents.md), [Reviewer](fleet-example/reviewer-agents.md), and [Envoy](fleet-example/envoy-agents.md), and the root file is [`meta-repo-agents.md`](meta-repo-agents.md), which says who may commit to the meta repository.
The rules come from [Meta Repositories](../../meta-repos.md), [Numbered Peer Agents](../../peer-agents.md), and [Envoy Agents](../../envoy-agents.md).

## Configuration

The fleet configuration, kept at the work root or tracked at the meta root as [Tracked Fleet File](../../meta-repos.md#tracked-fleet-file) describes:

```yaml
fleet: example
peers:
  first_index: 1
meta:
  path: repos/example-meta
  worktree_layout: child-worktrees-in-meta
  pin_owner: captain
  owner_questions: docs/owner/open_questions
  gates:
    app: just ci
    lib: just ci
agents:
  Captain:
    role: captain
    purpose: Plans the work, dispatches it, lands children, and makes pin commits.
    kind: claude
  Builder:
    purpose: Implements one scoped change at a time in a child, with tests.
    captain: Captain
    kind: codex
  Builder2:
    purpose: Implements one scoped change at a time in a child, with tests.
    captain: Captain
    kind: codex
  Reviewer:
    purpose: Reviews landed and pending changes and reports findings; never edits code.
    captain: Captain
    kind: claude
  Envoy:
    role: envoy
    purpose: Works with the owner, posts todos and decision cards, and grills the owner on open issues.
    kind: claude
```

Builder and Builder2 are peers of one lane, so they share one home and one `AGENTS.md`, with an inbox each.
The envoy has no `captain`, because no captain dispatches to it.
The fleet is `example`, set by the `fleet` key, so the agents are `Captain@example`, `Builder@example`, and so on; inside the fleet a bare name works, and the fleet name otherwise defaults to the lowercased herdr workspace name.
`role` marks the captain and the envoy, and the names are the user's choice at setup, with `captain` and `Envoy` as the defaults.

## Folder Layout

```text
example/                          work root
  fleet-config.yaml
  agent_files/
    Captain/AGENTS.md
    lead/decisions.yaml           the decision log
    Builder/AGENTS.md             shared by Builder and Builder2
    Reviewer/AGENTS.md
    Envoy/AGENTS.md
    _inbox/captain/
    _inbox/builder/
    _inbox/builder2/              one inbox per peer
    _inbox/reviewer/
    _inbox/envoy/
    _todos/todos.yaml
  repos/
    example-meta/                 the captain's meta checkout, on main
      AGENTS.md
      meta.md
      justfile
      .gitmodules
      app/                        child submodule
      lib/                        child submodule
      app_worktrees/              ignored; child worktrees named agent-unit
      lib_worktrees/              ignored
      docs/owner/open_questions/
      local/                      untracked host-specific files
```

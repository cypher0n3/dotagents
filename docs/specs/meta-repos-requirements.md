# Meta Repositories Requirements

## Overview

This document defines the requirements for fleets over a meta repository.
A meta repository is a Git repository whose children are Git submodules.
It holds the project's own instructions, work tracking, and tooling, and it records which commit of each child is current.
The meta repository pattern is the default way the owner runs a project, so a fleet that does not say otherwise follows these requirements.
A fleet with plain declared checkouts under `repos/<name>/` and no meta repository keeps working as [R-FLEET-028](agent-fleet-requirements.md#r-fleet-028-declared-repository-checkouts) says.
The [Meta Repositories](meta-repos.md) specification describes how these requirements are met.

## Requirements

Each requirement preserves its number from the approved meta repository draft, with `DRAFT` removed.
These requirements say what a meta fleet must do.

### R-META-001: Inventory From Submodules

When a fleet names a meta repository, the system SHALL take the list of child repositories from that repository's `.gitmodules`, and SHALL NOT require a second hand-written list.

Rationale: Two lists drift apart; the submodule file is already the truth.

### R-META-002: Children Land Before Pins

A change SHALL land in each affected child repository first, and the meta repository's pointer update (the pin commit) SHALL land afterward as its own commit that holds no child change and no other meta change.

### R-META-003: Captain Owns the Pin

The agent named by `pin_owner`, by default the fleet captain, SHALL own the pin commit, and SHALL make it only after every child commit of the unit has landed and passed that child's gate.

### R-META-004: Pin Tool and Message

The system SHALL provide a tool that makes the pin commit, and the commit message SHALL name each child, the commit it now points at, and the unit that landed.

### R-META-005: Lands-Together Order and Failure

A unit that needs changes in several interdependent children SHALL carry `lands_together: true`, SHALL state the order the children land in, and SHALL make no pin commit until every child has landed.
No child of such a unit SHALL land until every child of the unit is green on its own gate; a child that is green first SHALL be held, not landed.
If a child still fails while landing, after all were green, the unit SHALL stay open and visibly blocked, the landed children SHALL NOT be rewritten, and recovery SHALL be a fix-forward commit on the failed child; a revert SHALL need an owner ruling.

### R-META-006: Configurable Worktree Layout

The worktree layout of a meta fleet SHALL be a setting in the fleet configuration with two values, `child-worktrees-in-meta` (the default) and `siblings`.
No layout SHALL put a worktree inside a child submodule.
`wt-add` SHALL lower-case the name with a Note and SHALL succeed with no change when the path already is a worktree of the child on the given branch.

### R-META-007: Layout-Aware Hygiene

The hygiene checks SHALL read the layout setting, scan the places that layout allows, and flag every worktree or worktree folder that sits anywhere else, including inside the meta checkout.

### R-META-008: Instruction File Order

An agent in a meta fleet SHALL read `meta.md`, `AGENTS.md`, and `AGENTS.override.md`, where they exist, at the meta root and in each child it touches, and the most specific file SHALL win a conflict.

### R-META-009: Meta Repository Setup

The system SHALL document and check what a meta repository needs for a fleet: an ignored worktree folder per child, setup, submodule sync, and worktree-creation recipes, a lint that also catches nested worktrees, and a place for owner questions.

### R-META-010: Interactive First-Time Setup

On first setup, the agent SHALL work with the user through questions asked one at a time with lettered options, SHALL assume no answer, and SHALL record each answer in the fleet configuration before writing any file.

### R-META-011: Example Files

The system SHALL ship an example meta repository `AGENTS.md`, an example `meta.md`, and an example agent-home `AGENTS.md` for a fleet agent working in a meta repository.

### R-META-012: Meta Checks Run on Worktrees

A meta-level lint, check, or test that covers a child's main submodule checkout SHALL also run on each of that child's worktrees in the configured worktree folders, and SHALL report each result per worktree, naming the worktree and its branch.

Rationale: The captain and the user can then see how the checks the meta repository keeps on child content fare in a worktree, before a pin.

### R-META-013: Report Every Error

Meta repository lint, check, and test tooling SHALL run every check without stopping at the first error, collect every error, and print them all at the end.
The last line of output SHALL be a summary with the total error count and the number of error lines printed above it, and the exit status SHALL be nonzero when any error occurred.

### R-META-014: Missing Inboxes Are Created

The fleet tooling SHALL create a missing inbox folder for each known agent and print a note naming the path, and SHALL NOT create an inbox for a name that is not known.
Known agents and peers follow [R-PEER-008](peer-agents-requirements.md#r-peer-008-one-entry-per-peer) and [R-PEER-010](peer-agents-requirements.md#r-peer-010-known-agents-get-inboxes).

### R-META-015: Tracked Fleet File

A meta repository MAY track its own fleet's configuration at `agents/fleet-config.yaml`, with the same schema as the per-user fleet configuration file, or several fleets' configuration at `agents/fleets.yaml`, holding one such configuration per fleet name.
A meta repository SHALL NOT track both files.
Setup SHALL recommend the per-user `fleets.yaml` over a tracked one.
That file SHALL hold configuration only and never live state.
When the per-user configuration file for the same fleet also exists, the system SHALL use the per-user file whole and ignore the tracked file.
The system SHALL NOT create the per-user file when the tracked file exists, and SHALL NOT create the tracked file when the per-user file exists.
A tracked file that names a different fleet SHALL be an error.

### R-META-016: One Linear Meta History

A meta repository SHALL keep a single linear history on its main branch, with no long-lived or feature branches, so the decision log, task boards, fleet configuration, and other shared records never drift between branches.
Meta files that belong to a unit SHALL land in their own commit, before or after the pin commit, never inside it.
The meta repository SHALL have no branches besides main and no worktrees, and its changes SHALL be committed directly on main in one meta checkout, by one writer at a time.

### R-META-017: Who May Commit to Meta

Only captains, and meta agents (agents whose files allow meta commits, the envoy by default), SHALL commit to it, and the meta repository's `AGENTS.md` SHALL say so.
This rule SHALL be kept by the agent instructions and SHALL NOT be enforced by code.

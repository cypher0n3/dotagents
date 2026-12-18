# Meta Repositories

## Status and Scope

Draft; only the library of Reporting Every Error and its template check script are implemented.
This proposal extends the multi-repo rules of [Agent Fleet Coordination](../specs/agent-fleet.md#multi-repo-fleets) and requirement [R-FLEET-028](../specs/agent-fleet-requirements.md#r-fleet-028-declared-repository-checkouts) for projects that keep their child repositories in a meta repository.
The meta repository pattern is the default way the owner runs a project, so a fleet that does not say otherwise follows this draft.
A fleet with plain declared checkouts under `repos/<name>/` keeps working as R-FLEET-028 says.

This draft builds on work in progress that is not on `main` yet: the pending `agents` map addition to [Fleet Configuration and Agent File Layout](../specs/fleet-config.md).
It adds one top-level key, `meta`, to `fleet-config.yaml`.

In this draft, the captain is the role the shipped specs call the lead, and the quartermaster and the admiral take over the shipped coordinator's duties; see [Armada](armada.md).

Requirement IDs in this draft carry `DRAFT` (`R-META-DRAFT-NNN`) and are not allocated.
On promotion they receive real IDs in the requirements document, and the section citations here are updated in the same change.

A meta repository is a Git repository whose children are Git submodules.
It holds the project's own instructions, work tracking, and tooling, and it records which commit of each child is current.
The examples in [`meta-repos/examples/`](meta-repos/examples/) show the files this draft asks for.
One part, the error-collecting library of Reporting Every Error with its template script, is implemented; the rest is not.

## Requirements

These requirements say what a meta fleet must do.

### R-META-DRAFT-001: Inventory From Submodules

When a fleet names a meta repository, the system SHALL take the list of child repositories from that repository's `.gitmodules`, and SHALL NOT require a second hand-written list.

Rationale: Two lists drift apart; the submodule file is already the truth.

### R-META-DRAFT-002: Children Land Before Pins

A change SHALL land in each affected child repository first, and the meta repository's pointer update (the pin commit) SHALL land afterward as its own commit that holds no child change and no other meta change.

### R-META-DRAFT-003: Captain Owns the Pin

The agent named by `pin_owner`, by default the fleet captain, SHALL own the pin commit, and SHALL make it only after every child commit of the unit has landed and passed that child's gate.

### R-META-DRAFT-004: Pin Tool and Message

The system SHALL provide a tool that makes the pin commit, and the commit message SHALL name each child, the commit it now points at, and the unit that landed.

### R-META-DRAFT-005: Lands-Together Order and Failure

A unit that needs changes in several interdependent children SHALL carry `lands_together: true`, SHALL state the order the children land in, and SHALL make no pin commit until every child has landed.
No child of such a unit SHALL land until every child of the unit is green on its own gate; a child that is green first SHALL be held, not landed.
If a child still fails while landing, after all were green, the unit SHALL stay open and visibly blocked, the landed children SHALL NOT be rewritten, and recovery SHALL be a fix-forward commit on the failed child; a revert SHALL need an owner ruling.

### R-META-DRAFT-006: Configurable Worktree Layout

The worktree layout of a meta fleet SHALL be a setting in the fleet configuration with two values, `child-worktrees-in-meta` (the default) and `siblings`.
No layout SHALL put a worktree inside a child submodule.

### R-META-DRAFT-007: Layout-Aware Hygiene

The hygiene checks SHALL read the layout setting, scan the places that layout allows, and flag every worktree or worktree folder that sits anywhere else, including inside the meta checkout.

### R-META-DRAFT-008: Instruction File Order

An agent in a meta fleet SHALL read `meta.md`, `AGENTS.md`, and `AGENTS.override.md`, where they exist, at the meta root and in each child it touches, and the most specific file SHALL win a conflict.

### R-META-DRAFT-009: Meta Repository Setup

The system SHALL document and check what a meta repository needs for a fleet: an ignored worktree folder per child, setup, submodule sync, and worktree-creation recipes, a lint that also catches nested worktrees, and a place for owner questions.

### R-META-DRAFT-010: Interactive First-Time Setup

On first setup, the agent SHALL work with the user through questions asked one at a time with lettered options, SHALL assume no answer, and SHALL record each answer in the fleet configuration before writing any file.

### R-META-DRAFT-011: Example Files

The system SHALL ship an example meta repository `AGENTS.md`, an example `meta.md`, and an example agent-home `AGENTS.md` for a fleet agent working in a meta repository.

### R-META-DRAFT-012: Meta Checks Run on Worktrees

A meta-level lint, check, or test that covers a child's main submodule checkout SHALL also run on each of that child's worktrees in the configured worktree folders, and SHALL report each result per worktree, naming the worktree and its branch.

Rationale: The captain and the user can then see how the checks the meta repository keeps on child content fare in a worktree, before a pin.

### R-META-DRAFT-013: Report Every Error

Meta repository lint, check, and test tooling SHALL run every check without stopping at the first error, collect every error, and print them all at the end.
The last line of output SHALL be a summary with the total error count and the number of error lines printed above it, and the exit status SHALL be nonzero when any error occurred.

### R-META-DRAFT-014: Missing Inboxes Are Created

The fleet tooling SHALL create a missing inbox folder for each known agent and print a note naming the path, and SHALL NOT create an inbox for a name that is not known.
Known agents and peers follow R-PEER-DRAFT-008.

### R-META-DRAFT-015: Tracked Fleet File

A meta repository MAY track its own fleet's configuration at `agents/fleet-config.yaml`, with the same schema as the per-user fleet configuration file, or several fleets' configuration at `agents/fleets.yaml`, holding one such configuration per fleet name.
A meta repository SHALL NOT track both files.
Setup SHALL recommend the per-user `fleets.yaml` over a tracked one.
That file SHALL hold configuration only and never live state.
When the per-user configuration file for the same fleet also exists, the system SHALL use the per-user file whole and ignore the tracked file.
The system SHALL NOT create the per-user file when the tracked file exists, and SHALL NOT create the tracked file when the per-user file exists.
A tracked file that names a different fleet SHALL be an error.

### R-META-DRAFT-016: One Linear Meta History

A meta repository SHALL keep a single linear history on its main branch, with no long-lived or feature branches, so the decision log, task boards, fleet configuration, and other shared records never drift between branches.
Meta files that belong to a unit SHALL land in their own commit, before or after the pin commit, never inside it.
The meta repository SHALL have no branches besides main and no worktrees, and its changes SHALL be committed directly on main in one meta checkout, by one writer at a time.

### R-META-DRAFT-017: Who May Commit to Meta

Only captains, and meta agents (agents whose files allow meta commits, the envoy by default), SHALL commit to it, and the meta repository's `AGENTS.md` SHALL say so.
This rule SHALL be kept by the agent instructions and SHALL NOT be enforced by code.

## Specification

This section says how a meta fleet does it.

### Fleet and Workspace

A meta repository fleet follows the default of [Fleet Roles](fleet-roles.md#fleet-identity): one meta repository, one fleet, one workspace.
The children are the related projects of that fleet, worked in the one herdr workspace, and the fleet is named for the workspace unless the `fleet` key says otherwise.
Several workspaces for one fleet is the exception.

### Fleet Configuration Key

Traces To: R-META-DRAFT-001, R-META-DRAFT-003, R-META-DRAFT-006, R-META-DRAFT-010

`fleet-config.yaml` gains an optional top-level key `meta`.
Without it the fleet is not a meta fleet, and nothing below applies.
The block shows an example of each key:

```yaml
meta:
  path: repos/example-meta
  worktree_layout: child-worktrees-in-meta
  pin_owner: captain
  owner_questions: docs/owner/open_questions
  gates:
    app: just ci
    lib: just ci
```

- `path`: the meta checkout, relative to the work root.
  It is required.
  It is the meta repository's checkout, and it is never nested inside another checkout.
- `worktree_layout`: `child-worktrees-in-meta` or `siblings`; see Worktree Layout.
  It defaults to `child-worktrees-in-meta`.
- `pin_owner`: the agent name that makes pin commits; `captain` means the fleet's captain.
  It may name a meta agent, such as the envoy, whose `AGENTS.md` allows pin commits.
  It defaults to `captain`, and setup confirms it (see Setup Flow).
- `owner_questions`: the folder, relative to the meta checkout, where agents leave questions for the owner.
  It is a required setup answer with no default, and `docs/owner/open_questions` above is only an example value.
- `gates`: the command that is the landing gate of each child, keyed by the child's name as defined in Inventory, run in the child's worktree.
  It defaults to an empty map.
  A child with no entry has no gate the tool knows, and a pin that needs it stops with an error that names the child.

An unknown key under `meta`, a `worktree_layout` outside the two values, or an absolute `path` is a configuration error that names the key.
The schema file for `fleet-config.yaml` and the shared reader gain the key in the same change.

### Inventory

Traces To: R-META-DRAFT-001

The children are the `[submodule "<name>"]` entries of `<meta.path>/.gitmodules`, each with its `path`.
The child's name is the last component of its `path`.
Two children whose paths end in the same component are a configuration error that names both.
The inventory is read live each time and never stored.
An entry that is missing from the working tree, because the submodule is not initialized, is listed with `initialized: false`, and the tools that need it stop with a pointer to the `sync` recipe.
A task's `repos` may name the meta repository, and every other name must be a child name; any other name is an error from the pin and hygiene tools.
Declared checkouts under `repos/<name>/` stay the inventory only for a fleet with no `meta` key, so the two never mix in one work root.

### Landing and Pin Order

Traces To: R-META-DRAFT-002, R-META-DRAFT-003, R-META-DRAFT-005

For each child of a unit, in the unit's landing order:

1. The worker commits in a child worktree and reports the commit.
2. The captain runs the child's gate in that worktree, together with the meta-level checks of Checks on Worktrees for that worktree; a failure in either sends the unit back to the worker.
3. The child's commit lands on its target branch by that child's own rules, normally a reviewed merge.
4. The captain confirms the landed commit is reachable from the target branch's tip.

The captain then makes one pin commit with the Pin Tool, in the captain's meta checkout under the meta lock of Meta Writes, once every child of the unit has finished step 4.
The pin commit changes only submodule pointers.
Meta files that belong with the change, such as a tracking note, land in their own commit, before or after the pin and never inside it.
Children are always committed before the meta repository, in the same order as the `make-meta-commit` skill.
A unit that touches one child follows the same steps with a single pin.

A unit that touches only meta files has no children and no pin.

### Pin Tool

Traces To: R-META-DRAFT-003, R-META-DRAFT-004

The tool is `fleet_meta.py pin`, in `skills/agent-fleet/scripts/`, and follows the tolerant CLI rules of [Tolerant CLI](../specs/cli-tolerance.md):

```text
fleet_meta.py pin --unit <task-id> [--child <name>=<sha> ...] [--dry-run]
```

It is an ordered decision:

1. Read `meta` and the inventory; stop with an error if the caller is not `pin_owner`, as the caller check of the other captain-only tools identifies it.
2. Read the unit from the task board.
   Its `repos` list is the landing order; skip the meta repository's own name, and every other name must be a child.
   Without `--child`, the SHA of each child is the tip of that child's target branch after a fetch; with it, the given SHA is used.
3. For each child, check the SHA is reachable from the child's target branch, and that the unit's task holds gate evidence for exactly that SHA, as Gate Evidence says; stop with an error naming the child otherwise.
4. Check the meta checkout is on `main`, clean, and holds no staged change, and stop otherwise.
5. Stage only the changed submodule pointers.
6. Commit with a message in the next paragraph, never with a trailer.
7. Print YAML with the commit, each child and SHA, and `result: pinned`.
   `--dry-run` prints the same without committing.

The message subject is `pin: <child>[, <child>] for <unit title>`.
The body has one line per child, `<child> <short sha> <child commit subject>`, and a final line `unit: <task-id>`.
It exits 0 on a commit or a dry run, 3 on any refusal in steps 1 to 4, and 1 on a usage error, so a captain can tell a refusal from a bad call.

### Gate Evidence

Traces To: R-META-DRAFT-003, R-META-DRAFT-004

Before a pin, each child commit needs evidence that it passed, in one of two forms, as the child project's own rules require.
Either form is a note the captain records on the unit's task, and the pin tool checks that the commit in the note equals the SHA being pinned.

- Gate run: the note gives the child, the commit, the gate command, its exit status, and the time.
  The exit status must be 0.
- Passing request: for a child whose project lands changes through a pull or merge request, the note gives the child, the commit, and the request's address, and says the request passed.
  The tool does not query the forge; the captain checks the request before recording it.

A note whose commit differs from the pinned SHA is not evidence, and the tool stops with an error that names the child and both commits.
The meta-level checks of Checks on Worktrees count in the first form, in the gate run of that child's worktree.

### Lands-Together Failure

Traces To: R-META-DRAFT-005

The unit's `repos` order is the landing order, and the captain states the reason for it in the task notes when it is not obvious, for example a library before the app that uses it.
Every child is held until all are green: the captain lands nothing while any child of the unit is still red on its own gate, and a child that goes green first waits.
Once every child is green, the captain lands them one at a time in that order, each rebased or re-gated only as its own repository requires.
This gate-then-land order keeps a half-landed unit rare; it remains possible only when a merge fails after all children were green.
If child N lands and child N+1 then fails its merge or its gate:

- The tool makes no pin, so the meta repository never points at half of a unit.
- The task stays `in_progress` and gets `blocked` set with a note that names the landed children and the failed one.
- The captain files a decision-log card ([Decision Log](../specs/decision-log.md)) and tells the owner.
- Landed children are not reverted or force-pushed.
  Recovery is a fix-forward commit on the failed child until it lands, then one pin for the whole unit; a revert is a new commit and needs an owner ruling.

### Checks on Worktrees

Traces To: R-META-DRAFT-012

Worktrees are not exempt from the checks the meta repository keeps on child content.
Any meta-level lint, check, or test whose scope includes the child's main submodule checkout also runs on each worktree of that child in the configured worktree folder: `<meta checkout>/<child>_worktrees/` under `child-worktrees-in-meta`, and the sibling folders `../<child>_wt-*` under `siblings`.
The list of worktrees comes from the same scan as the hygiene checks, so only allowed worktrees are checked.
A flagged or nested worktree is reported by the hygiene check and is not checked as content.

- The meta-level check recipes take the checked root as a parameter, and the runner calls each recipe once for the main checkout and once for each worktree.
- A check that globs the meta checkout itself skips every `<child>_worktrees/` folder, so a worktree is never checked twice or as part of the meta tree.
- Each result is reported per root as YAML-shaped lines naming the child, the worktree path, and its branch, for example `app app_worktrees/builder2-u12 (feat/u12)`; the main checkout is named by its branch too.
- The landing gate uses the result: the worker's worktree must pass these checks before the captain lands the child commit, and the pin tool's step 3 reads that result as gate evidence.
- A failing result in one worktree never stops the checks of another, as Reporting Every Error requires.

This does not change the layout rules or the hygiene scan.
Hygiene says where a worktree may be, this section says that an allowed worktree is checked, and a worktree that fails hygiene is not checked.

### Reporting Every Error

Traces To: R-META-DRAFT-013

Every lint, check, and test recipe of a meta repository runs all its checks and keeps going after a failure.
Each error goes to a collector instead of ending the run, and the recipe prints all errors at its end.
The output ends with errors, in order, then exactly one summary line:

```text
Summary: <errors> errors in <checks> checks; <lines> error lines above
```

- `<errors>` is the number of errors collected, each of one message.
- `<checks>` is the number of distinct checks that reported at least one error; an error with no check name counts under one check named `(unnamed)`.
- `<lines>` is the number of lines printed for errors, which are the lines directly above the summary, so `tail -n <lines + 1>` shows every error and the summary and nothing else.
  A multi-line error prints its first line as `error: [<check>] <text>` and each further line indented by two spaces, and every one of those lines counts.
- The words `errors`, `checks`, and `lines` are always plural, so the line has one form, and a clean run prints `Summary: 0 errors in 0 checks; 0 error lines above`.
- Warnings print before the error lines, never count, and never change the exit status.
- The exit status is 0 without errors and 1 with any; a usage error of the runner is 2.

This part, the library and its template script, is implemented, unlike the rest of this draft.
The library is `skills/_lib/check_report/`, a standard-library package laid out and tested like `skills/_lib/cli_tolerance/`, with its tests in `.ci_scripts/test_check_report.py`.
The reference [Check Report Usage](../../skills/agent-fleet/references/check-report-usage.md) tells agents how to use it and how to read the tail.

- Library: `Collector` with `error(message, check="")`, `warning(message)`, an `error_lines` count, and `finish()`, which prints the warnings, each error line once, and the summary, and returns the exit status; `run_command` runs one command and records a failure.
- Command line: `python3 -m check_report run -- "<command>" ["<command>" ...]` or `python3 -m check_report run --file <list>`, where the file is a YAML list read with `yaml_lite`, or a JSON list, of `name` and `command` entries.
  It runs each command without a shell, with no input and a time limit (600 seconds by default, set by `--timeout` or per entry), records each failing or timed-out command with its output lines, keeps going, and ends with the same summary line.
  A Python check that raises is recorded by `run_check` and does not end the run.
- Template: `skills/agent-fleet/scripts/meta_check_template.py` is the check script an agent copies into a meta repository.
  It runs each check on the meta checkout, each child's main checkout, and each child's allowed worktrees, as Checks on Worktrees requires.

Tooling the meta repository writes in other languages prints the same summary line, so a reader needs one rule.
A tool that cannot use the helper, such as a recipe that calls a third-party linter, is run through the command-line form, which reports the linter's output as the error lines of its check.

### Worktree Layout

Traces To: R-META-DRAFT-006

The meta repository has no worktrees in either layout; see Meta Writes.

`child-worktrees-in-meta` (default):

- A child's worktrees go in the folder `<meta checkout>/<child>_worktrees/`, one folder per child.
- Each worktree is named `<agent>-<unit>`, with the lowercase agent name and the task ID, for example `builder2-u12`.
- The meta repository's `.gitignore` lists each `<child>_worktrees/` folder, and a worktree there is never committed.
- No worktree is created inside the child submodule itself, including under its `.claude/worktrees/`.

`siblings`:

- A child's worktree is a sibling of the meta checkout, `../<child>_wt-<agent>-<unit>`.
- No worktree of any kind sits inside the meta checkout.

Both layouts share these rules:

- A worker creates its worktrees with the meta repository's `wt-add` recipe, which reads the layout and refuses any other path.
- A worker removes only its own worktrees, once their branch is pushed or merged and the tree is clean; leftovers of others are reported to the captain.
- The captain's task brief names the child, the branch, and the worktree path.

### Meta Writes

Traces To: R-META-DRAFT-016, R-META-DRAFT-017

The meta repository has one checkout, `meta.path`, which is the captain's.
It has no worktrees and no branches besides `main`, so meta changes never wait on a merge and the shared records never drift between branches.
Every meta change, whether a pin, a decision-log card, a task-board edit, or a tracking note, is committed directly on `main` in that checkout.

- Lock: one writer at a time.
  A meta commit takes an exclusive lock on `<meta checkout>/.git/fleet-meta.lock`, using the repository's shared locked-file library, and holds it from staging to commit.
  `fleet_meta.py pin` takes it, and so does the meta repository's `commit` recipe, which an agent uses for every other meta commit.
  A second writer waits up to a bounded time, then stops with an error that names the lock; it never commits without the lock.
- Writers: only captains, and meta agents, commit to it.
  A meta agent may make any change to the meta repository that its agent files allow, which includes pointer-update (pin) commits when its `AGENTS.md` allows them.
  The envoy is a meta agent by default, as [Envoy Agents](envoy-agents.md) says; it gets no meta work dispatched unless the user approves, by adjusting its shipped `AGENTS.md`.
  The meta repository's `AGENTS.md` names them, as the [example](meta-repos/examples/meta-repo-agents.md) shows, and every other agent's home `AGENTS.md` says not to commit.
  Code does not enforce this; the pin tool checks only the `pin_owner` of the Fleet Configuration Key.
- Pushing: the writer pushes `main` after each commit or batch, and never force-pushes.
- Hygiene: a branch other than `main`, or any worktree of the meta repository, is flagged by the hygiene check.
  A worker's change to meta files, if any, goes to a captain or meta agent to commit and is not made in a branch.

### Hygiene Checks

Traces To: R-META-DRAFT-007

`repo-hygiene` and the meta repository's lint read `meta.worktree_layout`.
They collect every worktree from `git worktree list` in the meta repository and in each child, and every folder whose name matches `*_wt*`, `*_worktrees`, or `worktrees` inside the meta checkout, at any depth outside submodule `.git` data.
Each is allowed or flagged by the layout:

- Allowed with `child-worktrees-in-meta`: a worktree of child `C` directly inside `<meta>/C_worktrees/`.
- Allowed with `siblings`: a worktree of child `C` at `../C_wt-<agent>-<unit>`.
- Flagged in both:
  - a worktree of any repository inside a child submodule;
  - a worktree of the meta repository anywhere, inside the meta checkout or beside it, such as `../<meta>_wt-<name>`, and a branch of the meta repository other than `main`;
  - a child worktree inside the meta checkout but outside its `<child>_worktrees/` folder, or at any depth below it;
  - a registered worktree whose folder is missing;
  - a folder in `<child>_worktrees/` that no repository lists as a worktree;
  - a `<child>_worktrees/` folder that `.gitignore` does not list.

Each finding is a YAML entry with the path, the repository, and the rule broken.
The check exits 3 when it flags anything, as `repo-hygiene` does for a cap.
It reads, and never removes, so the captain or the worktree's owner deletes.
The meta repository's own lint runs the same check, so a nested worktree fails the gate and is not swept into other lint tools.

### Instruction Files

Traces To: R-META-DRAFT-008

An agent reads, least specific first, each file that exists:

1. The user-wide `AGENTS.md`.
2. The meta root's `meta.md`, `AGENTS.md`, and `AGENTS.override.md`.
3. For each child it touches, that child's `meta.md`, `AGENTS.md`, and `AGENTS.override.md`, read from the child's worktree.
4. Its own agent-home `AGENTS.md`.

Within one level the order is `meta.md`, then `AGENTS.md`, then `AGENTS.override.md`, and an override wins over the `AGENTS.md` beside it.
Across levels, the more specific wins: the agent home over a child, a child over the meta root, the meta root over the user-wide file.
A conflict that the order does not settle is reported to the captain and not resolved by the agent.
The kickoff output lists each file it found, with its path, in this order, as an `instructions` key, so an agent that skipped one can see it.
The child files are the child's own; the meta root's files never restate them (DRY), and point to them.

### Meta Repository Needs

Traces To: R-META-DRAFT-009

A meta repository set up for a fleet has:

- An ignored `<child>_worktrees/` folder entry in `.gitignore` for each child, or no such entry when the layout is `siblings`.
- Recipes in its `justfile`, each named below and kept short:
  - `setup`: sync the submodules, run each child's own setup, and create any untracked local folders.
  - `sync`: `git submodule sync --recursive` and `git submodule update --init --recursive`.
  - `status`: each child's recorded commit, checked-out commit, and branch.
  - `wt-add <child> <name> <branch>`: create a worktree in the place the layout allows, for the calling agent and unit, and refuse any other path.
  - `commit <message>`: commit the staged meta changes directly on `main` under the meta lock, and refuse any other branch.
  - `lint`: documentation and code checks that also run the hygiene check, so a nested worktree is a lint failure.
- An owner question inbox, the folder named by `meta.owner_questions`, where agents leave one file per question; the session that records the owner's decisions drains it, and agents do not message that session directly.
- Untracked host-specific rules in a git-ignored `local/` folder; nothing host-specific is committed.
- The three instruction files at the meta root, and the same in each child where the child's project uses them.

The `agent-fleet` skill's Fleet Setup guide (`skills/agent-fleet/references/fleet-setup.md`) points here instead of repeating the list.
A check, `fleet_meta.py check`, reports each need that is missing as a YAML entry and exits 3 when any is missing.
It creates nothing except the missing inbox folders described next.

### Missing Inboxes

Traces To: R-META-DRAFT-014

`fleet_meta.py check` finds the known agents as [Missing Inboxes](peer-agents.md#missing-inboxes) defines them, resolves each one's inbox with the fleet layout, and creates each missing inbox folder, with its parents and its `read/` subfolder.
For each folder it creates it prints `Note: created <path>`, and it lists the path in the YAML result under `created`.
With `--dry-run` it creates nothing, prints `Note: would create <path>`, and lists the paths under `would_create`.
A missing inbox is therefore not an error and does not change the exit status.
A folder that cannot be created, for example from a read-only parent, is an error line for that agent, and the check keeps going, as Reporting Every Error requires.
The check never creates an inbox for a name that is not known, and it never removes or changes an existing inbox.
Kickoff and the send tool apply the same rule when they need an inbox that is missing.

### Tracked Fleet File

Traces To: R-META-DRAFT-015

A meta repository may track its own fleet's configuration at `<meta checkout>/agents/fleet-config.yaml` (see [Agents Folder Layout](agents-folder-layout.md)).
For several fleets it may instead track `<meta checkout>/agents/fleets.yaml`, a map from fleet name to that fleet's configuration; the map key names the fleet, so a value needs no `fleet` key, and one that has it must match.
That is supported but not preferred: multi-fleet configuration and cross-fleet settings belong in the per-user `${XDG_CONFIG_HOME:-~/.config}/agent-fleet/fleets.yaml`, and setup recommends it.
Both tracked files in one repository is a configuration error that names both.
In the rest of this section, the tracked file means `agents/fleet-config.yaml` or the fleet's entry in `agents/fleets.yaml`.

It is the same file, with the same schema, as the per-user file at `${XDG_CONFIG_HOME:-~/.config}/agent-fleet/fleets/<fleet>/fleet-config.yaml`, so the meta repository can keep the fleet's layout, `agents` map, and `meta` block under version control.
The file holds configuration only.
Panes, sessions, status, and any other live state never go in it, so the ban on status mirror files in R-FLEET-019 still holds.

- Fleet name: the file carries a top-level `fleet` key naming the fleet it belongs to; the schema gains the key, optional in the per-user file, where the folder names the fleet, and required in the tracked file.
  A tracked file whose `fleet` differs from the fleet being run, or has none, is a configuration error that names both and the file.
- Which file wins: when the per-user file for that fleet exists, it is read whole, and the tracked file is not merged or read for any key.
  The tool writes one `Note: <tracked path> is ignored; <per-user path> is used` per run, naming both paths.
- No second copy: a tool that would create the per-user file, such as a setup step or a move from an old path, does nothing when the tracked file exists and prints a Note naming it.
  A tool that would create the tracked file does nothing when the per-user file exists and prints a Note naming it.
- Precedence of the other layers is unchanged: the flag, the environment variable, the project file, the user-wide file at `${XDG_CONFIG_HOME:-~/.config}/agent-fleet/fleet-config.yaml`, and the built-in defaults.
  The tracked file takes the place of the project file for its fleet.

### Setup Flow

Traces To: R-META-DRAFT-010

First-time setup of a meta fleet is the meta part of the one flow defined in [Fleet Setup Check](fleet-setup-check.md#the-setup-flow): the check runs, the agent explains the setup, asks one question at a time with lettered options, a recommendation, and room for another answer, sets the system up, and reruns the check until it is clean.
This section lists only the questions of the `meta` area, which that flow asks in this order, and it does not repeat the flow:

1. Children: show the inventory read from `.gitmodules` and ask the user to confirm it or name changes.
2. Worktree layout: A `child-worktrees-in-meta` (recommended), B `siblings`.
3. Gates: for each child, show the command found in its `justfile` or `AGENTS.md`, and ask the user to confirm or give another.
4. Owner questions: where agents leave questions, with a folder under the meta repository as the first option.
5. Pin owner: A the captain, the default (recommended), B another named agent.
6. Existing files: which of the three instruction files exist, and whether to extend or replace each, never overwriting without showing the change.

The envoy question and the configuration home question belong to the `envoy` and `config` areas, which [Fleet Setup Check](fleet-setup-check.md#areas) asks once for every fleet, with or without a meta repository.
For a meta fleet the configuration home options are the per-user file at `${XDG_CONFIG_HOME:-~/.config}/agent-fleet/fleets/<fleet>/fleet-config.yaml` and the tracked `fleet-config.yaml` at the meta root, which holds no secrets or host-specific values, as [Tracked Fleet File](#tracked-fleet-file) says; when either file already exists the other is not offered.

After the last answer the agent writes, in this order: the `meta` block of `fleet-config.yaml`, the `.gitignore` entries, the `justfile` recipes, the three instruction files from the examples, and the agent homes.
It then runs `fleet_meta.py check`, which the setup check of [Fleet Setup Check](fleet-setup-check.md) also runs, and reports the result.
Answers live only in the configuration and the files they produced, so a later run reads those first, asks only about what is missing or changed, and shows what it would change before writing.
An agent that cannot ask, because no user is present, stops and records a decision-log card instead of guessing.

### Examples

Traces To: R-META-DRAFT-011

The examples use the placeholder names `example-meta`, `app`, and `lib`, and are plain starting points that setup copies and adjusts with the user:

- [`meta-repos/examples/meta-repo-agents.md`](meta-repos/examples/meta-repo-agents.md): the `AGENTS.md` at a meta repository root.
- [`meta-repos/examples/meta-repo-meta.md`](meta-repos/examples/meta-repo-meta.md): the `meta.md` of a meta repository.
- [`meta-repos/examples/agent-home-agents.md`](meta-repos/examples/agent-home-agents.md): the agent-home `AGENTS.md` of a fleet agent that works in a meta repository, following the structure of the per-agent file in [Agent Fleet Coordination](../specs/agent-fleet.md#per-agent-agentsmd-structure).
- [`meta-repos/examples/fleet-example.md`](meta-repos/examples/fleet-example.md): a representative fleet in a meta repository with one captain, two numbered workers, a reviewer, and an envoy, with its `fleet-config.yaml`, folder tree, and an `AGENTS.md` for each role home.
  The envoy role is defined in [Envoy Agents](envoy-agents.md).

On promotion they move to the `agent-fleet` skill's references, beside its existing example, and Fleet Setup links them.

## Changes Elsewhere

A promotion also changes these, in the same change:

- R-FLEET-028 and the Multi-Repo Fleets section of the fleet specification are reworded for meta fleets.
  They allow `<child>_worktrees/` folders inside the meta checkout, and replace "land under one gate" with each child's gate, then the pin.
  They stop calling the meta checkout a plain declared checkout, and point to the meta rules instead of repeating the pinned-SHA wording.
- Fleet Configuration and Agent File Layout (`docs/specs/fleet-config.md`) and its schema file gain the `meta` key.
- `kickoff.py` gains the `instructions` key and reads children from the inventory; `repo-hygiene` gains the layout-aware scan.
- Fleet Setup points to the setup flow of [Fleet Setup Check](fleet-setup-check.md), which asks the meta questions and whether the user wants an envoy, and links this draft's examples.
- R-FLEET-019 is reworded to allow the tracked fleet configuration file explicitly: the ban on `fleet.yaml`, roster files, and cached pane maps stays, and a configuration-only fleet file at a meta repository's root, as the Tracked Fleet File section defines, is not a status mirror.
- The `fleet` key is added to the schema file, and the shared reader gains the tracked file and the rule for which file wins.

## Open Questions

1. Recovery after a partial lands-together failure.
   Answered by the owner: fix forward, and hold every child until all are green so the case stays rare (see [Lands-Together Failure](#lands-together-failure)).
2. Meta files that belong to a unit, such as a tracking note.
   Answered by the owner: their own commit, before or after the pin, never inside it.
3. Where the recorded gate result for step 3 of the Pin Tool comes from.
   Answered by the owner: a note the captain records on the task (child, commit, gate command, exit status, time) that the tool checks against the pinned commit, or the passing pull or merge request for that commit where the project's own rules require one (see [Gate Evidence](#gate-evidence)).
4. Whether the check treats a missing `gates` entry as an error or a warning.
   Answered by the owner: an error when a pin needs it, a warning otherwise.
5. The name of the tracked fleet file.
   Answered by the owner: `fleet-config.yaml` for a meta repository with one fleet, and `fleets.yaml` for one with several (see [Tracked Fleet File](#tracked-fleet-file)).
   Refined by the owner: both files move under `agents/`, and the per-user `fleets.yaml` is preferred over a tracked one (see [Agents Folder Layout](agents-folder-layout.md)).
6. Whether an envoy may be a meta agent that commits to the meta repository.
   Answered by the owner: yes, and that is the default (see [Envoy Agents](envoy-agents.md#open-questions)).
7. How a meta agent differs from a captain in the pin.
   Answered by the owner: a meta agent may make any change its agent files allow, which includes pin commits when its `AGENTS.md` allows them, and `pin_owner` may name it.

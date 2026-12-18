# Meta Repositories

## Overview

This specification defines how a fleet works over a meta repository, against the [Meta Repositories Requirements](meta-repos-requirements.md).
It extends the multi-repo rules of [Agent Fleet Coordination](agent-fleet.md#multi-repo-fleets) and requirement [R-FLEET-028](agent-fleet-requirements.md#r-fleet-028-declared-repository-checkouts) for projects that keep their child repositories in a meta repository.
The meta repository pattern is the default way the owner runs a project, so a fleet that does not say otherwise follows this specification.
A fleet with plain declared checkouts under `repos/<name>/` keeps working as R-FLEET-028 says.

The captain, quartermaster, and admiral follow [Armada](armada.md).

A meta repository is a Git repository whose children are Git submodules.
It holds the project's own instructions, work tracking, and tooling, and it records which commit of each child is current.
The [example files](../../skills/agent-fleet/references/meta-repo-examples/fleet-example.md) in the `agent-fleet` skill's references show the files this specification asks for.

The specification adds one top-level key, `meta`, and the `fleet` key to `fleet-config.yaml`, as [Fleet Configuration and Agent File Layout](fleet-config.md#meta-and-fleet-keys) records.
The tool is `skills/agent-fleet/scripts/fleet_meta.py`.

Traces To: R-META-001 through R-META-017

## Implementation Status

The error-collecting library of [Reporting Every Error](#reporting-every-error) with its template script, `fleet_meta.py` with the subcommands of [Meta Tool](#meta-tool), the `meta` and `fleet` keys of the schema and shared reader, and the setup check's `meta` area are implemented.
The pieces listed in [Not Yet Implemented](#not-yet-implemented) are not, and each stays specified here so the contract is kept.

## Fleet and Workspace

A meta repository fleet follows the default of [Fleet Roles](fleet-roles.md#fleet-identity): one meta repository, one fleet, one workspace.
The children are the related projects of that fleet, worked in the one herdr workspace, and the fleet is named for the workspace unless the `fleet` key says otherwise.
Several workspaces for one fleet is the exception.

## Fleet Configuration Key

Traces To: R-META-001, R-META-003, R-META-006, R-META-010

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
- `worktree_layout`: `child-worktrees-in-meta` or `siblings`; see [Worktree Layout](#worktree-layout).
  It defaults to `child-worktrees-in-meta`.
- `pin_owner`: the agent name that makes pin commits; `captain` means the fleet's captain.
  It may name a meta agent, such as the envoy, whose `AGENTS.md` allows pin commits.
  It defaults to `captain`, and setup confirms it (see [Setup Flow](#setup-flow)).
- `owner_questions`: the folder, relative to the meta checkout, where agents leave questions for the owner.
  It is a required setup answer with no default, and `docs/owner/open_questions` above is only an example value.
- `gates`: the command that is the landing gate of each child, keyed by the child's name as defined in [Inventory](#inventory), run in the child's worktree.
  It defaults to an empty map.
  A child with no entry has no gate the tool knows, and a pin that needs it stops with an error that names the child.

An unknown key under `meta`, a `worktree_layout` outside the two values, or an absolute `path` is a configuration error that names the key.
The schema file for `fleet-config.yaml` and the shared reader carry the key, and the shared reader `skills/_lib/fleet_config` validates it, so every tool that reads the configuration reports these errors the same way.

## Meta Tool

Traces To: R-META-001, R-META-003, R-META-004, R-META-007, R-META-009, R-META-012

The tool is `skills/agent-fleet/scripts/fleet_meta.py`.
It follows the tolerant CLI rules of [Tolerant CLI](cli-tolerance.md) and has these subcommands, each described in the section named after it:

- `inventory`: list the children; see [Inventory](#inventory).
- `hygiene`: scan for worktrees and branches that the layout does not allow; see [Hygiene Checks](#hygiene-checks).
- `wt-add CHILD NAME BRANCH`: create a worktree; see [Worktree Layout](#worktree-layout).
- `evidence`: record gate evidence on a unit's task; see [Gate Evidence](#gate-evidence).
- `landing`: report where a unit stands in its landing order; see [Lands-Together Failure](#lands-together-failure).
- `pin`: make the pin commit; see [Pin Tool](#pin-tool).
- `check`: report each missing need of a meta repository; see [Meta Repository Needs](#meta-repository-needs).

Each subcommand takes `--config` and `--fleet` and reads the configuration through `skills/_lib/fleet_config`, which carries the `meta` block and validates it against the schema, so an unknown key, a bad `worktree_layout`, or an absolute `path` is an error that names the key.
The exit status is the same for every subcommand:

- 0: success.
- 1: a usage error or any other error.
- 3: a refusal (a refusal in steps 1 to 4 of the pin, or a `wt-add` refusal) or any finding (a `hygiene` or `check` finding, or a `landing` result of hold or blocked).

A caller can therefore tell a refusal or a finding from a bad call.

## Inventory

Traces To: R-META-001

The children are the `[submodule "<name>"]` entries of `<meta.path>/.gitmodules`, each with its `path`.
The child's name is the last component of its `path`.
Two children whose paths end in the same component are a configuration error that names both.
The inventory is read live each time and never stored.
An entry that is missing from the working tree, because the submodule is not initialized, is listed with `initialized: false`, and the tools that need it stop with a pointer to the `sync` recipe.
A task's `repos` may name the meta repository, and every other name must be a child name; any other name is an error from the pin and hygiene tools.
Declared checkouts under `repos/<name>/` stay the inventory only for a fleet with no `meta` key, so the two never mix in one work root.
`repo-hygiene` counts branches and worktrees for these children, as [Agent Fleet](agent-fleet.md) defines for the hygiene counter.

`fleet_meta.py inventory` prints YAML: each child's name, path, initialized flag, and target branch.
The target branch of a child is the `branch` value of its `.gitmodules` entry, else `main`.
When the child has an `origin` remote, the tools fetch it and use `origin/<branch>` as the tip of the target branch.
A `branch` value that starts with `-` or that `git check-ref-format --branch` rejects is refused, with exit 3, before any git call uses it, and the fetch names an explicit refspec after `--`, so a `.gitmodules` value can never become a git option.

## Landing and Pin Order

Traces To: R-META-002, R-META-003, R-META-005

For each child of a unit, in the unit's landing order:

1. The worker commits in a child worktree and reports the commit.
2. The captain runs the child's gate in that worktree, together with the meta-level checks of [Checks on Worktrees](#checks-on-worktrees) for that worktree; a failure in either sends the unit back to the worker.
3. The child's commit lands on its target branch by that child's own rules, normally a reviewed merge.
4. The captain confirms the landed commit is reachable from the target branch's tip.

The captain then makes one pin commit with the [Pin Tool](#pin-tool), in the captain's meta checkout under the meta lock of [Meta Writes](#meta-writes), once every child of the unit has finished step 4.
The pin commit changes only submodule pointers.
Meta files that belong with the change, such as a tracking note, land in their own commit, before or after the pin and never inside it.
Children are always committed before the meta repository, in the same order as the `make-meta-commit` skill.
A unit that touches one child follows the same steps with a single pin.

A unit that touches only meta files has no children and no pin.

## Pin Tool

Traces To: R-META-003, R-META-004

The tool is `fleet_meta.py pin`, in `skills/agent-fleet/scripts/`, and follows the tolerant CLI rules of [Tolerant CLI](cli-tolerance.md):

```text
fleet_meta.py pin --unit <task-id> [--child <name>=<sha> ...] [--dry-run]
```

It is an ordered decision:

1. Read `meta` and the inventory; stop with an error if the caller is not `pin_owner`, as the caller check below identifies it.
2. Read the unit from the task board.
   Its `repos` list is the landing order; skip the meta repository's own name, and every other name must be a child.
   Without `--child`, the SHA of each child is the tip of that child's target branch after a fetch; with it, the given SHA is used.
3. For each child, check the SHA is reachable from the child's target branch, and that the unit's task holds gate evidence for exactly that SHA, as [Gate Evidence](#gate-evidence) says; stop with an error naming the child otherwise.
4. Check the meta checkout is on `main`, clean, and holds no staged change, and stop otherwise.
   The staged check counts submodule pointers too, even for a submodule that sets `ignore = all`.
5. Stage only the changed submodule pointers, and stop if the index then holds any other path.
6. Commit with a message in the next paragraph, never with a trailer.
7. Print YAML with the commit, each child and SHA, and `result: pinned`.
   `--dry-run` prints the same without committing.

The message subject is `pin: <child>[, <child>] for <unit title>`.
The body has one line per child, `<child> <short sha> <child commit subject>`, and a final line `unit: <task-id>`.
It exits 0 on a commit or a dry run, 3 on any refusal in steps 1 to 4, and 1 on a usage error, so a captain can tell a refusal from a bad call.

The caller check of step 1 reads `HERDR_PANE_ID`.
When it is unset, the caller is the operator and is allowed.
Otherwise the live seat on that pane, from `herdr agent list`, must be `pin_owner`, where `captain` means the `agents` entry with `role: captain`, else the entry named `captain` in any case.
With no matching captain, use the entry with `role: admiral` for the coverage defined by [Armada](armada.md#operation).
A seat named `<agent>@<fleet>` must also name this fleet, the configuration's fleet name; a fleet suffix with no fleet name configured is refused.
When a commit fails after the pointers were staged, the tool unstages them, and a failed unstage is added to the error it reports.
The pin takes the meta lock of [Meta Writes](#meta-writes) around steps 4 to 6.

## Gate Evidence

Traces To: R-META-003, R-META-004

Before a pin, each child commit needs evidence that it passed, in one of two forms, as the child project's own rules require.
Either form is a note the captain records on the unit's task, and the pin tool checks that the commit in the note equals the SHA being pinned.

- Gate run: the note gives the child, the commit, the gate command, its exit status, and the time.
  The exit status must be 0.
- Passing request: for a child whose project lands changes through a pull or merge request, the note gives the child, the commit, and the request's address, and says the request passed.
  The tool does not query the forge; the captain checks the request before recording it.

A note whose commit differs from the pinned SHA is not evidence, and the tool stops with an error that names the child and both commits.
The meta-level checks of [Checks on Worktrees](#checks-on-worktrees) count in the first form, in the gate run of that child's worktree.

The note is recorded with `fleet_meta.py evidence`:

```text
fleet_meta.py evidence --unit <task-id> --child <name> --commit <sha> (--gate-command <cmd> --exit-status <n> | --request <url>)
```

It appends one mapping to a `gate_evidence` list on that task in the board (`agents/_data/todos.yaml`), under the board lock and through the checked writer.
A gate entry holds `child`, `commit`, `command`, `exit_status`, and `time`.
A request entry holds `child`, `commit`, `request`, `passed: true`, and `time`.
The pin reads the latest entry for each child.
A gate entry's `command` must equal `meta.gates[child]`.
A child with no `gates` entry stops a pin that needs a gate entry, with an error naming the child, and `check` lists a missing `gates` entry as a warning.

## Lands-Together Failure

Traces To: R-META-005

The unit's `repos` order is the landing order, and the captain states the reason for it in the task notes when it is not obvious, for example a library before the app that uses it.
Every child is held until all are green: the captain lands nothing while any child of the unit is still red on its own gate, and a child that goes green first waits.
Once every child is green, the captain lands them one at a time in that order, each rebased or re-gated only as its own repository requires.
This gate-then-land order keeps a half-landed unit rare; it remains possible only when a merge fails after all children were green.
If child N lands and child N+1 then fails its merge or its gate:

- The tool makes no pin, so the meta repository never points at half of a unit.
- The task stays `in_progress` and gets `blocked` set with a note that names the landed children and the failed one.
- The captain files a decision-log card ([Decision Log](decision-log.md)) and tells the owner.
- Landed children are not reverted or force-pushed.
  Recovery is a fix-forward commit on the failed child until it lands, then one pin for the whole unit; a revert is a new commit and needs an owner ruling.

`fleet_meta.py landing --unit <task-id>` is read-only and tells the captain which of these cases a unit is in.
The unit's `repos` order, with the meta repository's name skipped, is the landing order.
Each child is in one state, from the latest gate evidence of [Gate Evidence](#gate-evidence):

- `landed`: the latest evidence commit is reachable from the child's target tip.
- `green`: passing evidence that has not landed.
- `red`: failing gate evidence, or passing evidence the pin would refuse for any reason other than where its commit is, such as a gate command that is not `meta.gates[child]` or a child with no gate; such an entry carries a `problem` that says why.
- `pending`: no evidence.

The result is one of these:

- `hold`: some child is red or pending and none has landed; exit 3.
- `land` with `next: <child>`: every child is green or landed, and `next` is the first child in landing order that has not landed; exit 0.
- `ready-to-pin`: every child has landed; exit 0.
- `blocked`: some child has landed and another is red; exit 3.
  The note text names the landed and the failed children, for the captain to set `blocked` with `todos.py` and file a decision card.

A unit without `lands_together` uses the same rules.

## Checks on Worktrees

Traces To: R-META-012

Worktrees are not exempt from the checks the meta repository keeps on child content.
Any meta-level lint, check, or test whose scope includes the child's main submodule checkout also runs on each worktree of that child in the configured worktree folder: `<meta checkout>/<child>_worktrees/` under `child-worktrees-in-meta`, and the sibling folders `../<child>_wt-*` under `siblings`.
The list of worktrees comes from the same scan as the hygiene checks, so only allowed worktrees are checked.
A flagged or nested worktree is reported by the hygiene check and is not checked as content.

- The meta-level check recipes take the checked root as a parameter, and the runner calls each recipe once for the main checkout and once for each worktree.
- A check that globs the meta checkout itself skips every `<child>_worktrees/` folder, so a worktree is never checked twice or as part of the meta tree.
- Each result is reported per root as YAML-shaped lines naming the child, the worktree path, and its branch, for example `app app_worktrees/builder2-u12 (feat/u12)`; the main checkout is named by its branch too.
- The landing gate uses the result: the worker's worktree must pass these checks before the captain lands the child commit, and the pin tool's step 3 reads that result as gate evidence.
- A failing result in one worktree never stops the checks of another, as [Reporting Every Error](#reporting-every-error) requires.

This does not change the layout rules or the hygiene scan.
Hygiene says where a worktree may be, this section says that an allowed worktree is checked, and a worktree that fails hygiene is not checked.

`fleet_meta.py check --command <cmd>` runs this: each `--command` runs once per root, which is the meta checkout, each child's main checkout, and each allowed worktree, with that root as its working directory and `{root}` in the command replaced by the root's path.
It runs through `check_report.run_command`, labelled `<child> <relative path> (<branch>)`, as [Meta Repository Needs](#meta-repository-needs) says.

## Reporting Every Error

Traces To: R-META-013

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

This part, the library and its template script, is implemented.
The library is `skills/_lib/check_report/`, a standard-library package laid out and tested like `skills/_lib/cli_tolerance/`, with its tests in `.ci_scripts/test_check_report.py`.
The reference [Check Report Usage](../../skills/agent-fleet/references/check-report-usage.md) tells agents how to use it and how to read the tail.

- Library: `Collector` with `error(message, check="")`, `warning(message)`, an `error_lines` count, and `finish()`, which prints the warnings, each error line once, and the summary, and returns the exit status; `run_command` runs one command and records a failure.
- Command line: `python3 -m check_report run -- "<command>" ["<command>" ...]` or `python3 -m check_report run --file <list>`, where the file is a YAML list read with `yaml_lite`, or a JSON list, of `name` and `command` entries.
  It runs each command without a shell, with no input and a time limit (600 seconds by default, set by `--timeout` or per entry), records each failing or timed-out command with its output lines, keeps going, and ends with the same summary line.
  A Python check that raises is recorded by `run_check` and does not end the run.
- Template: `skills/agent-fleet/scripts/meta_check_template.py` is the check script an agent copies into a meta repository.
  It runs each check on the meta checkout, each child's main checkout, and each child's allowed worktrees, as [Checks on Worktrees](#checks-on-worktrees) requires.

Tooling the meta repository writes in other languages prints the same summary line, so a reader needs one rule.
A tool that cannot use the helper, such as a recipe that calls a third-party linter, is run through the command-line form, which reports the linter's output as the error lines of its check.

## Worktree Layout

Traces To: R-META-006

The meta repository has no worktrees in either layout; see [Meta Writes](#meta-writes).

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

The recipe calls `fleet_meta.py wt-add CHILD NAME BRANCH`.
`NAME` is `<agent>-<unit>`, a lowercase safe name with a hyphen.
The path is `<meta>/<child>_worktrees/<name>` under `child-worktrees-in-meta` and `../<child>_wt-<name>` under `siblings`.
The tool refuses, with exit 3, an existing path, an uninitialized child, and, under `child-worktrees-in-meta`, a `<child>_worktrees/` folder that git does not ignore.
It creates the branch from the child checkout's `HEAD` when the branch does not exist.

## Meta Writes

Traces To: R-META-016, R-META-017

The meta repository has one checkout, `meta.path`, which is the captain's.
It has no worktrees and no branches besides `main`, so meta changes never wait on a merge and the shared records never drift between branches.
Every meta change, whether a pin, a decision-log card, a task-board edit, or a tracking note, is committed directly on `main` in that checkout.

- Lock: one writer at a time.
  A meta commit takes an exclusive lock on `<meta checkout>/.git/fleet-meta.lock`, using the repository's shared locked-file library `skills/_lib/locked_file`, and holds it from staging to commit.
  `fleet_meta.py pin` takes it, and so does the meta repository's `commit` recipe, which an agent uses for every other meta commit.
  A second writer waits up to 30 seconds, then stops with an error that names the lock; it never commits without the lock.
- Writers: only captains, and meta agents, commit to it.
  A meta agent may make any change to the meta repository that its agent files allow, which includes pointer-update (pin) commits when its `AGENTS.md` allows them.
  The envoy is a meta agent by default, as [Envoy Agents](envoy-agents.md) says; it gets no meta work dispatched unless the user approves, by adjusting its shipped `AGENTS.md`.
  The meta repository's `AGENTS.md` names them, as the [example](../../skills/agent-fleet/references/meta-repo-examples/meta-repo-agents.md) shows, and every other agent's home `AGENTS.md` says not to commit.
  Code does not enforce this; the pin tool checks only the `pin_owner` of the [Fleet Configuration Key](#fleet-configuration-key).
- Pushing: the writer pushes `main` after each commit or batch, and never force-pushes.
- Hygiene: a branch other than `main`, or any worktree of the meta repository, is flagged by the hygiene check.
  A worker's change to meta files, if any, goes to a captain or meta agent to commit and is not made in a branch.

Only the pin takes the lock in code today; the `commit` recipe and its helper are listed in [Not Yet Implemented](#not-yet-implemented).

## Hygiene Checks

Traces To: R-META-007

`fleet_meta.py hygiene` and the meta repository's lint read `meta.worktree_layout`.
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
  - a `<child>_worktrees/` folder that `.gitignore` does not list;
  - a child whose worktrees git cannot list, for example a `.git` file that points at a missing folder, as one `child-<name>` finding with status `wrong`; the scan of the other children goes on, and the checks on worktrees skip that child.

Each finding is a YAML entry with the path, the repository, and the rule broken.
The check exits 3 when it flags anything, as `repo-hygiene` does for a cap.
It reads, and never removes, so the captain or the worktree's owner deletes.
The meta repository's own lint runs the same check, so a nested worktree fails the gate and is not swept into other lint tools.

The scan is `fleet_meta.py hygiene`; the layout-aware scan inside `repo_hygiene.py` is listed in [Not Yet Implemented](#not-yet-implemented), though `repo_hygiene.py` already counts the children's branches and worktrees against its caps.

## Instruction Files

Traces To: R-META-008

An agent reads, least specific first, each file that exists:

1. The user-wide `AGENTS.md`.
2. The meta root's `meta.md`, `AGENTS.md`, and `AGENTS.override.md`.
3. For each child it touches, that child's `meta.md`, `AGENTS.md`, and `AGENTS.override.md`, read from the child's worktree.
4. Its own agent-home `AGENTS.md`.

Within one level the order is `meta.md`, then `AGENTS.md`, then `AGENTS.override.md`, and an override wins over the `AGENTS.md` beside it.
Across levels, the more specific wins: the agent home over a child, a child over the meta root, the meta root over the user-wide file.
A conflict that the order does not settle is reported to the captain and not resolved by the agent.
The kickoff output lists each file it found, with its path, in this order, as an `instructions` key, so an agent that skipped one can see it; this kickoff output is listed in [Not Yet Implemented](#not-yet-implemented).
The child files are the child's own; the meta root's files never restate them (DRY), and point to them.

## Meta Repository Needs

Traces To: R-META-009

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
It creates nothing except the known-agent paths of [Missing Inboxes](#missing-inboxes).

`fleet_meta.py check [--command CMD ...] [--dry-run]` reports each missing need as a finding, a YAML entry with `id`, `status` (`missing` or `wrong`), `path`, and `detail`.
The needs it checks are:

- The meta checkout is missing or is not a git repository.
- `owner_questions` is unset, or its folder is missing.
- A child is uninitialized.
- The `.gitignore` entries for `<child>_worktrees/` (under `child-worktrees-in-meta`) and for `local/`.
- The `justfile` recipes `setup`, `sync`, `status`, `wt-add`, `commit`, and `lint`.
- The root `meta.md` and `AGENTS.md`; a missing `AGENTS.override.md` is a warning, not a finding.
- Every finding of the hygiene scan of [Hygiene Checks](#hygiene-checks).
- A missing `meta.gates` entry for a child, which is a warning (see [Gate Evidence](#gate-evidence)).

It also creates the missing inboxes as [Missing Inboxes](#missing-inboxes) says, and runs each `--command` on every root as [Checks on Worktrees](#checks-on-worktrees) says.
The output is the YAML, then the `check_report` error lines and the summary line of [Reporting Every Error](#reporting-every-error).

The `meta` area of the setup check, `fleet_setup_check.py`, calls this same check in process and lists each finding as an item with the same `id`.
It skips the meta check's inbox step, because the `inboxes` area already creates them, so a created inbox is reported once.
When the configuration has no `meta` block but the work root holds a `.gitmodules` file, the area has one `meta-block` item that is `missing`, with a step that asks whether this is a meta repository fleet.
A clean check is one `meta-check` item that is `present`, and each warning of the check is an `info` item with the id `warning`.

## Missing Inboxes

Traces To: R-META-014

`fleet_meta.py check` creates whatever is missing of each known agent's folder, `_inbox/`, `read/`, and `.gitignore` through the shared reader's helper, by the rule of [Missing Inboxes](fleet-config.md#missing-inboxes), so a missing agent folder is created and is not a finding.
For each path it creates it prints `Note: created <path>`, and it lists the path in the YAML result under `created`.
With `--dry-run` it creates nothing, prints `Note: would create <path>`, and lists the paths under `would_create`.
A missing inbox is therefore not an error and does not change the exit status.
A folder that cannot be created, for example from a read-only parent, or a file where the inbox or its `read/` folder belongs, is a `wrong` finding `inbox-<name>` for that agent, and the check keeps going, as [Reporting Every Error](#reporting-every-error) requires.
The check never creates an inbox for a name that is not known, and it never removes or changes an existing inbox.
Kickoff, setup, `herdr_send.py`, and `agent_mail.py` use the same helper.

The draft this section came from cited R-PEER-DRAFT-008 for known agents and peers.
That draft was promoted with its numbers kept, so R-PEER-008 (one entry per peer) defines what a known agent and a peer are, and R-PEER-010 (known agents get inboxes) is the inbox rule this section applies.

## Tracked Fleet File

Traces To: R-META-015

A meta repository may track its own fleet's configuration at `<meta checkout>/agents/fleet-config.yaml` (see [Fleet Configuration and Agent File Layout](fleet-config.md#discovery-and-precedence)).
For several fleets it may instead track `<meta checkout>/agents/fleets.yaml`, a map from fleet name to that fleet's configuration; the map key names the fleet, so a value needs no `fleet` key, and one that has it must match.
The shared reader reads that map under the top-level `fleets` key.
That is supported but not preferred: multi-fleet configuration and cross-fleet settings belong in the per-user `${XDG_CONFIG_HOME:-~/.config}/agent-fleet/fleets.yaml`, and setup recommends it.
Both tracked files in one repository is a configuration error that names both.
In the rest of this section, the tracked file means `agents/fleet-config.yaml` or the fleet's entry in `agents/fleets.yaml`.

It is the same file, with the same schema, as the per-user file at `${XDG_CONFIG_HOME:-~/.config}/agent-fleet/fleet-config.yaml`, so the meta repository can keep the fleet's layout, `agents` map, and `meta` block under version control.
The file holds configuration only.
Panes, sessions, status, and any other live state never go in it, so the ban on status mirror files in [R-FLEET-019](agent-fleet-requirements.md#r-fleet-019-no-status-mirror-files) still holds.

- Fleet name: the file carries a top-level `fleet` key naming the fleet it belongs to; the schema gains the key, optional in a multi-fleet map, where the map key names the fleet, and required in a single-fleet tracked file.
  A tracked file whose `fleet` differs from the fleet being run, or has none, is a configuration error that names both and the file.
- Which file wins: when the per-user file for that fleet exists, it is read whole, and the tracked file is not merged or read for any key.
  The tool writes one `Note: <tracked path> is ignored; <per-user path> is used` per run, naming both paths.
- No second copy: a tool that would create the per-user file, such as a setup step, does nothing when the tracked file exists and prints a Note naming it.
  A tool that would create the tracked file does nothing when the per-user file exists and prints a Note naming it.
- File selection follows [Discovery and Precedence](fleet-config.md#discovery-and-precedence), including whole-file precedence.

## Setup Flow

Traces To: R-META-010

First-time setup of a meta fleet is the meta part of the one flow defined in [Fleet Setup Check](fleet-setup-check.md#the-setup-flow): the check runs, the agent explains the setup, asks one question at a time with lettered options, a recommendation, and room for another answer, sets the system up, and reruns the check until it is clean.
This section lists only the questions of the `meta` area, which that flow asks in this order, and it does not repeat the flow:

1. Children: show the inventory read from `.gitmodules` and ask the user to confirm it or name changes.
2. Worktree layout: A `child-worktrees-in-meta` (recommended), B `siblings`.
3. Gates: for each child, show the command found in its `justfile` or `AGENTS.md`, and ask the user to confirm or give another.
4. Owner questions: where agents leave questions, with a folder under the meta repository as the first option.
5. Pin owner: A the captain, the default (recommended), B another named agent.
6. Existing files: which of the three instruction files exist, and whether to extend or replace each, never overwriting without showing the change.

The envoy question and the configuration home question belong to the `envoy` and `config` areas, which [Fleet Setup Check](fleet-setup-check.md#areas) asks once for every fleet, with or without a meta repository.
For a meta fleet the configuration home options are the per-user file at `${XDG_CONFIG_HOME:-~/.config}/agent-fleet/fleet-config.yaml` and the tracked `agents/fleet-config.yaml` at the meta root, which holds no secrets or host-specific values, as [Tracked Fleet File](#tracked-fleet-file) says; when either file already exists the other is not offered.

After the last answer the agent writes, in this order: the `meta` block of `fleet-config.yaml`, the `.gitignore` entries, the `justfile` recipes, the three instruction files from the examples, and the agent homes.
It then runs `fleet_meta.py check`, which the setup check of [Fleet Setup Check](fleet-setup-check.md) also runs, and reports the result.
Answers live only in the configuration and the files they produced, so a later run reads those first, asks only about what is missing or changed, and shows what it would change before writing.
An agent that cannot ask, because no user is present, stops and records a decision-log card instead of guessing.

The interactive flow itself is not built; it remains the proposal of the [Fleet Setup Check](fleet-setup-check.md) draft, and the check it runs, `fleet_meta.py check`, is built.

## Examples

Traces To: R-META-011

The examples use the placeholder names `example-meta`, `app`, and `lib`, and are plain starting points that setup copies and adjusts with the user.
They live in the `agent-fleet` skill's references, beside its existing example, in [`meta-repo-examples/`](../../skills/agent-fleet/references/meta-repo-examples/fleet-example.md), and Fleet Setup links them:

- [`meta-repo-agents.md`](../../skills/agent-fleet/references/meta-repo-examples/meta-repo-agents.md): the `AGENTS.md` at a meta repository root.
- [`meta-repo-meta.md`](../../skills/agent-fleet/references/meta-repo-examples/meta-repo-meta.md): the `meta.md` of a meta repository.
- [`agent-home-agents.md`](../../skills/agent-fleet/references/meta-repo-examples/agent-home-agents.md): the agent-home `AGENTS.md` of a fleet agent that works in a meta repository, following the structure of the per-agent file in [Agent Fleet Coordination](agent-fleet.md#per-agent-agentsmd-structure).
- [`fleet-example.md`](../../skills/agent-fleet/references/meta-repo-examples/fleet-example.md): a representative fleet in a meta repository with one captain, two peers in one lane, a reviewer, and an envoy, with its `fleet-config.yaml`, folder tree, and an `AGENTS.md` for each role home.
  The envoy role is defined in [Envoy Agents](envoy-agents.md).
  Its configuration uses `captain:` for the dispatching agent.

## Changes Elsewhere

These changes were made in the same change that promoted this specification:

- R-FLEET-028 and the Multi-Repo Fleets section of the fleet specification are reworded for meta fleets.
  They allow `<child>_worktrees/` folders inside the meta checkout, and replace "land under one gate" with each child's gate, then the pin.
  They stop calling the meta checkout a plain declared checkout, and point to the meta rules instead of repeating the pinned-SHA wording.
- Fleet Configuration and Agent File Layout ([`fleet-config.md`](fleet-config.md#meta-and-fleet-keys)) and its schema file gain the `meta` key.
- Fleet Setup points to the setup flow of [Fleet Setup Check](fleet-setup-check.md), which asks the meta questions and whether the user wants an envoy, and links the examples above.
  The line of Fleet Setup that told the reader to declare the meta repository as one of the checkouts is corrected.
- R-FLEET-019 is reworded to allow the tracked fleet configuration file explicitly: the ban on `fleet.yaml`, roster files, and cached pane maps stays, and a configuration-only fleet file under a meta repository's `agents/`, as [Tracked Fleet File](#tracked-fleet-file) defines, is not a status mirror.
- The `fleet` key is added to the schema file, and the shared reader gains the tracked file and the rule for which file wins.

The kickoff and `repo-hygiene` changes of the same list are not built; see [Not Yet Implemented](#not-yet-implemented).

## Not yet Implemented

These parts of the contract above are not built; each stays specified in its section.

- `kickoff.py` gains the `instructions` key of [Instruction Files](#instruction-files) and reads children from the inventory of [Inventory](#inventory).
- `repo_hygiene.py` gains the layout-aware scan of [Hygiene Checks](#hygiene-checks); `fleet_meta.py hygiene` does that scan instead.
- The `commit` subcommand or recipe helper that takes the meta lock for every other meta commit, as [Meta Writes](#meta-writes) says; only the pin takes the lock in code.
- The interactive setup flow of [Setup Flow](#setup-flow), which remains the [Fleet Setup Check](fleet-setup-check.md) draft's.

## Decisions

The owner answered every question the draft left open.

1. Recovery after a partial lands-together failure.
   Answered by the owner: fix forward, and hold every child until all are green so the case stays rare (see [Lands-Together Failure](#lands-together-failure)).
2. Meta files that belong to a unit, such as a tracking note.
   Answered by the owner: their own commit, before or after the pin, never inside it.
3. Where the recorded gate result for step 3 of the [Pin Tool](#pin-tool) comes from.
   Answered by the owner: a note the captain records on the task (child, commit, gate command, exit status, time) that the tool checks against the pinned commit, or the passing pull or merge request for that commit where the project's own rules require one (see [Gate Evidence](#gate-evidence)).
4. Whether the check treats a missing `gates` entry as an error or a warning.
   Answered by the owner: an error when a pin needs it, a warning otherwise.
5. The name of the tracked fleet file.
   Answered by the owner: `fleet-config.yaml` for a meta repository with one fleet, and `fleets.yaml` for one with several (see [Tracked Fleet File](#tracked-fleet-file)).
   Refined by the owner: both files move under `agents/`, and the per-user `fleets.yaml` is preferred over a tracked one (see [Fleet Configuration and Agent File Layout](fleet-config.md#discovery-and-precedence)).
6. Whether an envoy may be a meta agent that commits to the meta repository.
   Answered by the owner: yes, and that is the default (see [Envoy Agents](envoy-agents.md#decisions)).
7. How a meta agent differs from a captain in the pin.
   Answered by the owner: a meta agent may make any change its agent files allow, which includes pin commits when its `AGENTS.md` allows them, and `pin_owner` may name it.

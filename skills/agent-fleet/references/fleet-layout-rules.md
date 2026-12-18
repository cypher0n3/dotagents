# Fleet Layout Rules

Derived from docs/specs/fleet-config.md, docs/specs/meta-repos.md, and docs/specs/envoy-agents.md, which stay the source of truth.

## Discovery and Precedence

Find the work root, then select one configuration file.

1. The work root is `AGENT_WORK_ROOT` when set.
   Otherwise walk up from the working directory to the nearest directory holding `agents/fleet-config.yaml`, `agents/fleets.yaml`, or the configured agent root (`agents` by default).
   The agent root itself is not a candidate, so running inside `agents/` finds its parent.
   With a directly named configuration and no such ancestor, infer the root from the file's place.
   With no root found, report an error naming `AGENT_WORK_ROOT` and the expected agent root.
2. Select the file in this order: `--config <path>`, `AGENT_FLEET_CONFIG`, the per-user file, the tracked file, then built-in defaults.
   The per-user directory is `${XDG_CONFIG_HOME:-~/.config}/agent-fleet/`, holding `fleet-config.yaml` for one fleet or `fleets.yaml` for several.
   The tracked files are `agents/fleet-config.yaml` and `agents/fleets.yaml`.
3. A selected file wins whole; never merge it with a lower-priority file.
   An omitted key takes its built-in default, and `kinds` merges over the built-in kinds only.
4. A named file that does not exist, or a configuration that fails validation, prints an `Error:` line and exits nonzero.
5. Both filenames in one directory are an error naming both paths.

## Agent Folders and Lanes

A lane groups peers doing the same kind of work, such as `builders`; a peer is one agent in it, such as `builder1`.

```text
<repo root>/
  AGENTS.md
  agents/
    AGENTS.md                    # optional, shared by every fleet agent
    fleet-config.yaml            # or fleets.yaml, never both
    _data/                       # todos.yaml, decisions.yaml, worklog/
    captain/
      AGENTS.md                  # optional, this agent only
      _inbox/read/
    +builders/
      AGENTS.md                  # optional, shared by this lane
      builder1/
        AGENTS.md                # optional, this peer only
        _inbox/read/
```

- Every configured persistent or on-call agent has its own home and inbox; peers never share one.
  An ephemeral seat has no map entry, home, instruction file, inbox, or tracking record; its brief names a result file, and its captain reads that file after the fixed `RESULT WRITTEN <path> <verdict>` line.
  Follow [Fleet Lifetimes](fleet-lifetimes.md) for role definitions, lifetimes, setup, and clean close.
- A direct folder under the agent root is an agent folder unless its name starts with `+` or `_`.
  `+<lane>` is a lane folder holding shared instructions and one folder per peer, never another lane.
  `_` is reserved for data such as `_data` and `_inbox`.
  A leading `-` is refused.
- Agent and lane names match `[a-z][a-z0-9_-]{0,31}` in any case; the folder uses the lowercase name, matched without regard to case.
  Names are free within that set; `builder1` is an ordinary name, not a count.
  A lane name may not equal any agent name.
  `fleet-monitor` and any name starting with `operator` are reserved, compared without regard to case; no agent can take them.
  Name and role stay separate: identify a sender as `<name>@<fleet>`, with role metadata separate, and require the full form across fleets.
  Old lead/coordinator input names remain permanent aliases; write canonical captain/quartermaster/admiral names.
- An agent resolves to `agents/<name>/` and a peer to `agents/+<lane>/<name>/`.
- To discover agents, walk the agent root one level, and one level more inside each `+<lane>/`; skip `_` folders.
  Never infer names, numbers, or lanes from an agent name.
- Each peer has its own `agents` entry with its own purpose, kind, and settings; there is no `count` shorthand.
  Peers of one lane do the same role and name the same captain.
  A `lane` key must match the containing folder's lane.
  Report a peer folder with no entry.
  Before reporting a known entry's home missing, create its missing home, inbox, `read/`, and `.gitignore` through the shared reader, validating all paths first and printing each creation Note.
  Unknown names get no paths; dry runs print would-create Notes and retain missing findings.
  Existing files remain intact, symlink escapes are refused, and a missing peer's paths use its configured lane folder.

## Instruction Order

Read these from least to most specific; skip missing files; the later file wins a conflict.

1. User-wide `AGENTS.md`.
2. Repo-root `AGENTS.md`.
3. `agents/AGENTS.md`.
4. `agents/+<lane>/AGENTS.md`, for a peer only.
5. The agent's own `AGENTS.md`.

Use the configured agent root in place of `agents` when it differs.

## Meta Repositories

A meta repository is a Git repository whose children are submodules.
It holds the project's own instructions, work tracking, and tooling, and records which commit of each child is current.
A fleet with plain declared checkouts under `repos/<name>/` works without it.
Do not declare the meta repository as one of the checkouts.

A meta repository set up for a fleet has:

- An ignored `<child>_worktrees/` entry in `.gitignore` per child, or none when the layout is `siblings`, plus an ignored `local/` folder.
- `justfile` recipes `setup`, `sync`, `status`, `wt-add <child> <name> <branch>`, `commit <message>` (on `main`, under the meta lock), and `lint` (which also runs the hygiene check).
- An owner question inbox, the folder named by `meta.owner_questions`: agents leave one file per question there and never message the session that drains it.
- Untracked host-specific rules in `local/`.
- The root `meta.md` and `AGENTS.md`, and `AGENTS.override.md` where used.

`fleet_meta.py check` reports each missing need as a YAML finding and exits 3 when any is missing.

A meta repository may track its fleet at `agents/fleet-config.yaml` (or `agents/fleets.yaml`, a map from fleet name to configuration).
It carries a top-level `fleet` key naming its fleet, and it holds configuration only, never live state.
When the per-user file for that fleet exists, it is read whole, and the tracked file is ignored with a `Note:`.
A setup step that would create one file does nothing when the other exists.

### Reporting Every Error

Meta repository lint, check, and test recipes run every check, keep going after a failure, and print all errors at the end.
The output ends with the errors, then exactly one line:

```text
Summary: <errors> errors in <checks> checks; <lines> error lines above
```

- A multi-line error prints `error: [<check>] <text>` and each further line indented two spaces; every such line counts in `<lines>`.
- Warnings print before the errors and never change the exit status.
- The exit status is 0 without errors, 1 with any, and 2 for a usage error of the runner.

## Envoy

An envoy is a coordination agent that works with the owner directly, beside the captain and the workers.
It gives one clean thread for direction, todos, decisions, and owner reviews, so agents messaging each other do not fill the threads the owner watches.
Ask whether the owner wants one when setting up a fleet.
A yes adds the envoy to the `agents` map without a `captain`, creates its home and inbox, and adds the dispatch rule to the captain's `AGENTS.md`.
A no records `setup.envoy: declined`, so later setup checks do not ask again until the user removes it.
The former proposed setup question is now part of the shipped setup flow below.

## Fleet Setup

Run `fleet_setup_check.py` before first kickoff; it reports known-agent path repairs and remaining findings and drives the one setup session, including names, roles, meta repository questions, and the optional envoy.
Explain the setup and findings before asking, then use `grill-me` to ask its questions one at a time with lettered options and a recommendation, naming first.
Apply the answers using the configuration and instruction templates, showing changes before overwriting an existing file; rerun the check until it exits 0.
The check reads the merged role catalog, registers detected persistent seats with workspace scope and the ephemeral exclusion, and reports an unlisted ephemeral seat informationally without creating a tracking entry.

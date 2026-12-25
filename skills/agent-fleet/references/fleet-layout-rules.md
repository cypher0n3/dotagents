# Fleet Layout Rules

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
- An agent resolves to `agents/<name>/` and a peer to `agents/+<lane>/<name>/`.
- To discover agents, walk the agent root one level, and one level more inside each `+<lane>/`; skip `_` folders.
  Never infer names, numbers, or lanes from an agent name.
- Each peer has its own `agents` entry with its own purpose, kind, and settings; there is no `count` shorthand.
  Peers of one lane do the same role and name the same captain.
  A `lane` key must match the containing folder's lane.
  Report a peer folder with no entry.
  Setup and the fleet tools create a known agent's missing home, inbox, `read/`, and `.gitignore` with a `Note:`; they refuse symlink escapes and give an unknown name no paths.
- To turn a stopped agent into a peer, run `fleet_agents.py entry lane --from <agent> --lane <lane> [--peer <name>] [--add N]`, with `--dry-run` first.
  It moves the folder and inbox whole, sets `lane`, and with `--peer` renames the agent on the board's open tasks and the hang watch list.
  It refuses a running agent, a lane named like an agent, and a rename that would move an `in_progress` claim; release that claim first.
  Put shared lane instructions in `+<lane>/AGENTS.md` by hand.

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

Meta repository lint, check, and test recipes run every check and report all errors at the end with the `check_report` library; see [Check Report Usage](check-report-usage.md).

## Envoy

An envoy is a coordination agent that works with the owner directly, beside the captain and the workers.
Ask whether the owner wants one when setting up a fleet.
A yes adds the envoy to the `agents` map without a `captain`, creates its home and inbox, and adds the dispatch rule to the captain's `AGENTS.md`.
Agents message an envoy only to answer a request it made.
Owner questions go in the decision log as open items, which the envoy reads, never in an inbox.
An agent may leave one inbox note for the envoy, updated while unread, with its count of decision-log items awaiting direction and their context or priority; no notice or prompt is sent about it.
Any agent may record a decision the owner gives it directly.
A no records `setup.envoy: declined`, so later setup checks do not ask again until the user removes it.

## Fleet Setup

`fleet_setup_check.py` drives the one setup session, including names, roles, meta repository questions, and the optional envoy.
It reads the merged role catalog, registers detected persistent seats with workspace scope and the ephemeral exclusion, and reports an unlisted ephemeral seat informationally without creating a tracking entry.
Show changes before overwriting an existing file.

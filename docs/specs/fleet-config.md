# Fleet Configuration and Agent File Layout

## Overview

This specification defines the fleet configuration file `fleet-config.yaml` and the configurable file layout it holds, shared by the `agent-fleet` and `decision-log` skills and the fleet-monitor tooling.
It moved out of [Agent Fleet Coordination](agent-fleet.md#fleet-configuration-and-agent-file-layout) to keep that document within the line limit.
The fleet requirements stay in [Agent Fleet Coordination Requirements](agent-fleet-requirements.md); lane outcomes are in [Peer Agents in Lanes Requirements](peer-agents-requirements.md).

Traces To: R-FLEET-003, R-FLEET-004, R-FLEET-006, R-FLEET-013, R-FLEET-019, R-FLEET-020, R-FLEET-052, R-FLEET-067 through R-FLEET-076, R-FLEET-124, R-FLEET-126 through R-FLEET-139, R-FLEET-184 through R-FLEET-187, R-FLEET-221, R-FLEET-224, R-FLEET-226 through R-FLEET-229, R-FLEET-241 through R-FLEET-243, R-FLEET-253 through R-FLEET-255, R-META-006, R-META-010, R-META-015

## Purpose

`fleet-config.yaml` holds every setting that places files, defines kinds, and records each agent's intended setup.
It replaces the former kinds-only override.
The built-in agent kinds stay in `skills/agent-fleet/references/agent-kinds.yaml`.

## Configuration Schema

Traces To: R-FLEET-067, R-FLEET-068, R-FLEET-126, R-PEER-008, R-ROLE-002, R-ROLE-011, R-ROLE-019, R-ROLE-027, R-ROLE-028

The file is a YAML mapping.
Every key is optional, and the block shows each default, for every fleet:

```yaml
root: agents
layout:
  agents_file: "{root}/{name}/AGENTS.md"
  inbox: "{root}/{name}/_inbox/"
kinds: {}
```

- `root`: the agent root directory, relative to the work root.
- `layout.agents_file`: the path template of an agent's `AGENTS.md`, relative to the work root.
- `layout.inbox`: the path template of an agent's inbox directory, relative to the work root.
- `kinds`: the agent-kinds map, in the form the former override's `agent_kinds` section had, merged key by key over the built-in kinds.
- `roles`: project role definitions merged over the [shipped role catalog](fleet-roles.md#project-roles).
- `workspaces`: the herdr workspaces of the fleet, by label, under [Fleet Workspaces](#fleet-workspaces).
- `fleet`: an optional fleet identity override, separate from agent names, under [Fleet Identity](fleet-roles.md#fleet-identity).
- `setup`: setup answers, including `envoy: declined` and `fleet_monitor: declined` under [Fleet Setup Check](fleet-setup-check.md), and `skills_sync` with `skills_sync_at` under [Skills Sync](fleet-setup-check.md#skills-sync).
- `agents`: the optional map of intended agent setup, defined in [Agents Map](#agents-map).
  It is read from the selected file.
- `relays` and `routine_work`: who may hand the fleet's captains routine work and what that work may be, defined in [Trusted Relays and Routine Work](fleet-roles.md#trusted-relays-and-routine-work).
- `meta`: the optional block that makes the fleet a meta fleet, defined in [Meta and Fleet Keys](#meta-and-fleet-keys).
- `mail`: the optional block of [Agent Mail](agent-mail.md) settings; its one key, `drain_limit`, an integer of at least 1, is how many messages `agent_mail.py drain` prints at most, 10 when unset.
- `work_log`: the optional block of [Work Log](work-log.md#storage) settings; its one key, `root`, an absolute path or a path starting with `~/`, is the work log root, the default root when unset.

An unknown top-level key, an unknown `layout` key, or an unknown key inside an agent entry is a configuration error.
The schema `skills/agent-fleet/references/agent-kinds.schema.json` keeps validating the merged `kinds` map.

The lane placement in [Agent Folders and Lanes](#agent-folders-and-lanes) applies to these templates.

## Meta and Fleet Keys

Traces To: R-META-006, R-META-010, R-META-015

Two optional top-level keys serve a fleet over a meta repository.
[Meta Repositories](meta-repos.md) owns their meaning; this section records only where they sit in the file.

- `meta`: a block with the required key `path` and the optional keys `worktree_layout`, `pin_owner`, `owner_questions`, and `gates`.
  The block, each key, and its defaults are defined in [Fleet Configuration Key](meta-repos.md#fleet-configuration-key).
  An unknown key under `meta`, a `worktree_layout` other than `child-worktrees-in-meta` or `siblings`, or an absolute `path` is a configuration error that names the key.
  Without the key the fleet is not a meta fleet.
- `fleet`: the name of the fleet the file belongs to, a non-empty string.
  A tracked file names its fleet with it, as [Tracked Fleet File](meta-repos.md#tracked-fleet-file) defines; in a multi-fleet `fleets.yaml` the map key names the fleet and the key is optional.

The schema file and the shared reader carry both keys.
Each `fleet_meta.py` subcommand reads the block through the shared reader.

## Placeholders

A template accepts a closed set of placeholders:

- `{Name}`: the agent name exactly as written in the configuration, case-sensitive, such as `FleetLead`.
- `{name}`: the lowercase form of the name.
- `{root}`: the value of `root`.

Validation errors:

- Any other braced token is a configuration error that names the template and the token.
- An absolute path, or a path with a `..` component that escapes the work root, in `root` or in a template is a configuration error that names the key (`root`, `layout.agents_file`, or `layout.inbox`).
- `layout.agents_file` must hold exactly one name placeholder, filling a whole path component of the directory part, so the agent home identifies the agent.

The final component of `layout.agents_file` is the file name, normally `AGENTS.md`.
The inbox keeps a fixed `read/` subfolder of the resolved inbox directory, which the template cannot change.

## Name Matching

Traces To: R-PEER-012

Match agent and lane names case-insensitively across map keys, folders, Herdr names, todo assignees, message addresses, and sender filters.
Preserve the configured or detected display spelling; do not change message bodies, pane IDs, or workspace IDs to match names.
Reject names differing only in case before selecting an identity, and name both conflicting spellings in the error.
Kickoff uses the same comparison for its live caller marker and captain-only sections.

## Resolving Paths

Traces To: R-FLEET-068, R-FLEET-069, R-PEER-001, R-PEER-009

To resolve a path for an agent name:

1. Resolve the agent's folder and lane through the shared folder walk and map, as [Lane Validation](#lane-validation) defines.
2. Expand the placeholders of the template, substituting `{root}` first; insert the containing `+<lane>/` before the agent-name component for a peer.
3. Join the result to the work root.
4. Walk the joined path one component at a time, matching each component case-insensitively against the existing directory entries and using the entry as found.
5. When no entry matches a component, keep that component and the rest as expanded, because the path may not exist yet.
6. When more than one entry matches a component, because two folders differ only in case, stop with a hard error that names both.

The home directory is the directory part of the resolved agents file path.

## Inferring the Agent From the Working Directory

Traces To: R-FLEET-069, R-PEER-004

Kickoff identifies the agent from cwd, with no `--as` or other option naming an agent:

1. Walk from cwd to the nearest ancestor matching an agent home from `layout.agents_file`, allowing a lane folder immediately before the name component.
   In the default layout this is a direct agent folder under the configured root or a peer folder inside one of its lane folders.
2. Match that folder name case-insensitively to the `agents` map.
3. When cwd is outside all agent folders, or its folder names no configured agent, fail and list the known agents.

A subdirectory of an agent home identifies that same agent.
A lane or data folder is not an agent home.
A caller in `repos/<name>/` must run kickoff from its own agent folder.

## Agent Discovery

Traces To: R-FLEET-072, R-PEER-001, R-PEER-002

With the default templates, walk the configured agent root one level for agent folders and one further level inside each `+<lane>/` for peer folders.
For a custom agents-file template, match its directory components under the work root, allowing the name component alone or a `+<lane>/` followed by that component.
This keeps custom path templates supported without adding a lane placeholder or another path resolver.
Skip data folders beginning with `_`.
Do not infer base names, numbers, or lanes from an agent name.
Case-insensitive ambiguity is the hard error of [Resolving Paths](#resolving-paths).

## Discovery and Precedence

Traces To: R-FLEET-004, R-FLEET-070

Find the work root separately from selecting configuration:

1. Use `AGENT_WORK_ROOT` when set.
2. Otherwise walk upward from cwd to the nearest directory holding `agents/fleet-config.yaml`, `agents/fleets.yaml`, or the configured agent root directory (`agents` by default).
3. With a directly named configuration and no such ancestor, infer `W` from `<W>/agents/fleet-config.yaml` or `<W>/agents/fleets.yaml`; a named file directly in `W` also gives `W`.
4. If no work root can be found, report an error naming `AGENT_WORK_ROOT` and the expected agent root.

The agent root itself is not a work-root candidate: running inside `agents/` finds its parent.
Select one file in this order: `--config <path>`, `AGENT_FLEET_CONFIG`, the per-user file, the tracked file, then built-in defaults.
The per-user directory is `${XDG_CONFIG_HOME:-~/.config}/agent-fleet/`, as [Fleet Configuration Folder](config-paths.md) defines.
It holds `fleet-config.yaml` for one fleet or `fleets.yaml` for several; the tracked equivalents are `agents/fleet-config.yaml` and `agents/fleets.yaml`.
The per-user file is preferred, and setup suggests it for several fleets.
A selected file wins whole, including `agents`; do not merge it with the lower-priority file.
An omitted key uses its built-in default; `kinds` still merges over built-in kinds, not over another configuration file.
A named file that does not exist, or a selected configuration that fails validation, prints an `Error:` line and exits nonzero.
A removed `agent-kinds.yaml` at the work root, under the configured agent root, or selected explicitly is refused with an `Error:` directing the user to move its kinds into `fleet-config.yaml`; no legacy kinds or identities are inferred.

A repository must not track both filenames, and setup never creates either when the other exists.
The same exclusivity holds in the per-user directory; report both paths when both exist.
There is no fallback to `agent_files/`, no discovery of a root-level tracked fleet file, and no move tool.
The owner migrates the old personal layout by hand.

## Fleet Name

Traces To: R-FLEET-218

A fleet tool that needs a fleet name and is not given one takes it from, highest first, `--fleet`, `FLEET_MONITOR_FLEET`, and the `fleet` key of the configuration that [Discovery and Precedence](#discovery-and-precedence) selects.
A tool that has loaded its configuration, such as one with `--config`, reads the key from that loaded configuration and does not look the file up again from cwd.
Kickoff reports an unusable name as `fleet name or configuration unusable`, and goes on with the defaults.
A `fleets.yaml` that holds several fleets and no `fleet` key names no fleet.
A defaulted name is reported with `note_default`; one from the configuration also names the file it came from.
With none of the three, the tool fails as before, naming `--fleet` and `FLEET_MONITOR_FLEET`; a configuration that fails to load is reported as its own error.
The lookup is the shared reader's, and `agent_mail.py` keeps its own order, which [Agent Mail](agent-mail.md) defines.

## Unchanged Paths

- The board path stays the fleet policy's `work.todos`, which wins when set, and the layout has no board key.
  When unset, it defaults to `{root}/_data/todos.yaml` under the work root, which is `agents/_data/todos.yaml` with the default `root`.
- An explicit captain inbox in a fleet-monitor policy stays an absolute path, and the layout does not change it.
- The backend registry path stays the fleet policy's `backends.registry`, resolved as [Backend Capacity](backend-capacity.md#backend-registry) defines.

## Shared Reader

The reader lives in a shared library under `skills/_lib/`, as `fleet_config`, so the `agent-fleet` and `decision-log` skills resolve the layout the same way and neither imports the other.
It takes the flag value, the environment, cwd, and the work root, and returns the work root, the effective `root`, `layout.agents_file`, `layout.inbox`, `kinds`, and the selected file's `agents` map.
Every tool that needs an agent's home, lane, identity, or inbox gets it from this reader; there is no second path resolver.
`decision-log` reads shared paths and agent identity, including the map and lane folders, and ignores kinds and launch settings.

### Tool Context

`ToolContext` is the part of the reader that a tool keeping its own file, such as `decision-log` and `work-log`, builds from the environment, cwd, the strict-fleet flag, and the `--config` value.
It loads the configuration once, on first use, and reports a configuration error as the tool's own error class.
`locate` resolves the tool's file or folder from, highest first, the tool's flag, its environment variable, its path inside the fleet, and its path under `${XDG_DATA_HOME:-~/.local/share}`; strict fleet mode refuses the last.
`FleetConfig.entry_key(name)` returns the configured agent key that matches a name in any case, and `FleetConfig.agent_at(cwd)` the configured agent whose home holds a folder.

## Consumers

These paths follow the configured layout:

- The decision log's default file is `{root}/_data/decisions.yaml` under the work root, found by Discovery and Precedence including the user-wide file.
  `--file` and `DECISION_LOG_FILE` still win, and `AGENT_WORK_ROOT` must hold the configured root directory.
  See [Decision Log](decision-log.md#storage).
- The decision log's `recorded_by.agent` is the agent whose home holds the current directory, as [Inferring the Agent From the Working Directory](#inferring-the-agent-from-the-working-directory) defines.
- A new captain's derived default inbox in the fleet-monitor policy is the `layout.inbox` template resolved for the captain's name and `work_area`, which is a work root, so the layout is read from it.
  Renaming the captain moves an inbox still at the derived default to the newly resolved path.
- The raw-herdr audit, kickoff identity, the inbox section, and the report path use the resolution above.

## Agents Map

Traces To: R-FLEET-126, R-PEER-008, R-PEER-009

The selected file's `agents` map records how each named agent is meant to run.
Herdr cannot report that intended setup, so the map is not a roster of live state (R-FLEET-019, R-FLEET-126).
An absent `agents` key means the project has no entries.
A live agent with no entry counts as cloud under R-FLEET-052.

```yaml
agents:
  builder1:  # an ordinary free name, not a numbered-name rule
    lane: builders
    purpose: >-
      Implements one scoped change at a time, with tests.
      Never reviews its own work.
    captain: FleetLead
    kind: codex
    model: example-model
    effort: high
  builder2:
    lane: builders
    purpose: Implements one scoped change at a time, with tests.
    captain: FleetLead
    kind: claude
    model: sonnet
  LocalTester:  # herdr name: localtester
    purpose: Runs test suites and reports failures with their causes.
    captain: FleetLead
    kind: pi
    model: example-local-model
    backend: example-backend
    args: ["--example-flag"]
```

The fields are:

- `purpose`: a required string of at most 300 characters.
  It says what the agent is for, in a sentence or two, so a captain can choose whom to dispatch.
  The agent's own `AGENTS.md` stays the authority for its instructions and wins when the two disagree (R-FLEET-129).
- `kind`: a required string.
  It names a kind in the merged agent kinds.
- `model`: an optional string, passed to the kind as written.
  When it is absent, the runtime's own default applies.
- `effort`: an optional string, passed to the kind as written, with the same default rule.
- `backend`: optional; a string naming a local or cloud backend registry entry, or a list of such names that all serve the agent, from which each start picks one as [Allocation at Seat Start](backend-capacity.md#allocation-at-seat-start) states.
  The endpoint of a local backend stays in the registry.
  An agent counts as local only when `backend` names a readable `local` entry in the registry; every other agent counts as cloud, and an agent with no `backend` is counted as R-FLEET-052 states.
  A cloud `backend` is passed to the launch command only when the kind has a `backend` template in `setting_args`, and is not an error without one.
- `captain`: an optional string, the captain that dispatches and relaunches the agent.
  When it is absent, the agent is a captain itself or the fleet has one captain.
- `args`: an optional list of strings, extra launch arguments.
  The list never holds credentials, because process arguments are visible to other programs.
  `entry add` and `entry set NAME args` take repeatable `--arg VALUE`, and `entry set` replaces the whole list in the order given.
  The word after `--arg` is that flag's value, including a word that starts with a dash, and `--arg=VALUE` is the same value.
  `entry set NAME args` with no `--arg` is a usage error that names `--arg` and `entry unset NAME args`.
  `--arg` on any other key is a usage error.
  A positional value after `entry set NAME args` reads as `--arg VALUE`, with a Note, in the order given among the `--arg` flags; the key is matched in any case.
  `entry unset NAME args` removes the list.
- `lane`: an optional string naming the lane, validated by [Lane Validation](#lane-validation).
- `lifetime`: `persistent` by default or `on-call`, under [Lifetime](fleet-roles.md#lifetime).
  `ephemeral` is never an entry value; [Detected Agents](#detected-agents) preserves its name exclusion.
- `role`: one name from the [merged role list](fleet-roles.md#project-roles), separate from the agent's name and kind.
  An unknown role is a configuration error; automatically added entries omit it until setup asks the user, and role-free legacy maps retain the captain and envoy name fallback.
- `specializations`: optional freeform text, a string or list of strings; informational only, with no tool behavior.
- `seat_dir`: an optional string.
  Command generation requires it when the kind's `launch` template uses `{seat_dir}`, and the error names that key.

Any other key, including `home`, is a configuration error.
Panes, tabs, session ids, status, and current tasks are never stored.
Home and inbox come from [Resolving Paths](#resolving-paths).
`{home}` in a launch template is that home directory, which is also the working directory the agent starts in.
Launch and relaunch create that directory, including missing parents, before opening a tab there or sending `cd`.
The directory must be inside the configured agent root, and any other path is an error that names it.
The agent root is resolved the same way as the home, so an existing directory whose name differs only in case is the one that is used.

## Fleet Workspaces

Traces To: R-FLEET-253, R-FLEET-254, R-FLEET-255

A fleet's herdr workspaces are named by the optional top-level key `workspaces`: a non-empty string, or a list of non-empty strings, each a herdr workspace label.
A string is a list of one, labels are compared case-insensitively, and a label repeated in a different case counts once.
Without the key, the list is the fleet's name, as before, so an existing configuration loads unchanged.
In a multi-fleet `fleets.yaml`, each fleet mapping holds its own `workspaces`.

Setup, the agent check, and `herdr_send.py` resolve each label through `herdr workspace list`, then look a seat up by its herdr agent name across all the resolved workspaces:

- Setup and the agent check register detected agents from every resolved workspace, as [Detected Agents](#detected-agents) says, and list unregistered seats of every one as the fleet's ([Seat Scope](fleet-setup-check.md#seat-scope)).
- `herdr_send.py` finds a target name among the live agents of every server workspace, and `name@fleet` restricts it to the listed workspaces of that fleet.
  It relies on herdr keeping live agent names unique and does not check for duplicates; several matches for a name end in exit 13.
- The daemon's captain lookup keeps its own per-captain workspace settings, which [Captain Workspace Lists](#captain-workspace-lists) defines.

### Captain Workspace Lists

Traces To: R-FLEET-256

In the fleet-monitor policy, one captain can watch workers across several herdr workspaces.
These keys of a `captains[]` entry, and of the admiral's acting-captain settings, each hold a list of strings:

- `workspace_label`: the labels of the workspaces where the captain runs, used instead of `workspace_id` when set.
- `worker_workspace_id`: the IDs of the workspaces where its workers run, required as before.
- `worker_workspace_label`: optional labels of more worker workspaces.

The captain's own `workspace_id` stays one ID.
A single string under any of the three keys is a list of one: the policy reader turns it into a one-item list in its in-memory view, with no error, the way it reads the armada key aliases, and a read never rewrites the file.
`fleet-monitor-policy set` takes a comma-separated value for a list key, for example `set captains.0.worker_workspace_label alpha,beta`, and writes the list; a value repeated within one key is refused.

The daemon resolves every label through `herdr workspace list`, ignoring case, with the shared `resolve_labels` helper of [Fleet Workspaces](#fleet-workspaces), so a label follows its workspace to a new ID after a herdr restart.
The captain's worker workspaces are every `worker_workspace_id` plus every workspace a `worker_workspace_label` resolves to.
A worker workspace belongs to one captain.
An ID, or a label ignoring case, that two captains list is an error for the captains it names, not for the policy: each gets an `error` entry in `wake_log.yaml` naming them all and runs no no-idle or missing-captain check that tick, and neither watches the workspace; the other captains, the daemon, and `seat-watch` keep running, and `seat-watch` notes the workspace, skips it, and keeps its lease.
A list that cannot be read, or a label that no herdr workspace carries, is skipped with a `degraded: workspace label <label> not in herdr workspace list` note, or `degraded: worker workspace label <label> not in herdr workspace list` for a worker label, and the other workspaces of the list keep working; no workspace is guessed from unrelated live agents.

Each consumer reads the lists this way:

- Captain lookup ([Captain Lookup Order](agent-fleet.md#captain-lookup-order)) searches every resolved captain workspace.
  A captain name found in two of them is an `error` entry for that captain in `wake_log.yaml` naming both workspaces, and the other captains still run; the daemon never guesses, and this is the [duplicate rule](#fleet-workspaces) for names.
  A captain found in none is missing, and `captain-missing` names every listed workspace.
- The hang watch covers every non-captain seat in every worker workspace, and `seat-watch` maps a new seat to the captain whose worker workspaces hold its workspace; a worker label that resolves to nothing is noted once and skipped.
  The notes reach the captain's wake warnings.
  While the workspace list is unreadable, or a conflict holds, the captain's count of working workers is unknown, so its no-idle check is skipped with a note, and no hang is raised for the missing workers.
  `seat-watch` rereads its map on every listing and, when it changes, watches every live seat that its new captain does not yet list.
- Registration of detected agents takes every resolved captain and worker workspace of the captain, and a note never blocks the ones that resolve.
- A pending-message sweep ends when the captain's name is listed in any resolved captain workspace; a label that does not resolve only adds its note.
- The backend capacity and usage views, the seat-start chooser, the budget watch's recipients, the note sender's coder check, and the fleet rename's running-agent check count the workers the daemon watches, label-only worker workspaces included.
  Each reads `herdr workspace list` once per call and resolves labels through the same resolver; a list that cannot be read or a label herdr does not list is noted, and a view never counts fewer workers silently.
  With an unreadable list the seat-start chooser refuses a backend with an allocation for the fleet, and otherwise counts only the fleet's own seats and says so; a chooser with no warning channel refuses too, and the notional gate passes its standard error as that channel.
  The rename check refuses on an unreadable list and on a workspace two captains list.
  A label herdr does not list only adds a note, with or without a warning channel.

`fleet-monitor-policy set captains.<next index>.work_area` seeds `worker_workspace_id` as a list of one unused `w<n>`.

## Detected Agents

Traces To: R-FLEET-172, R-FLEET-173, R-FLEET-174, R-FLEET-175, R-FLEET-254, R-FLEET-255

The list-reading entry points are `fleet_monitor.py` on each daemon tick, `fleet_setup_check.py`, and `fleet_agents.py agent check`, which audits live agents against the map.
The raw-send file audit does not read Herdr and does not register agents.
Register only agents in the resolved fleet workspaces: the daemon uses each captain's resolved workspaces and worker workspaces ([Captain Workspace Lists](#captain-workspace-lists)); setup and the agent check resolve each of the selected fleet's [workspace labels](#fleet-workspaces) case-insensitively, ignoring a caller's unrelated `HERDR_WORKSPACE_ID`.
Only when no fleet is selected and no `workspaces` key is set may the caller's `HERDR_WORKSPACE_ID` supply the scope.
A label that no herdr workspace carries causes no registration from it; a label listed in `workspaces` also prints `Note: herdr workspace <label> not found`, while the default label, the fleet's name, stays silent; do not infer a fleet from unrelated live agents.
Setup and the agent check refuse a detected name found in two listed workspaces, ephemeral names included, with a usage error that exits 2 and names both, and write nothing; the daemon keeps its own per-captain workspace scope.

The ephemeral pattern is a case-insensitive full match of the seat's actual Herdr kind, a hyphen, then `[a-z0-9][a-z0-9_-]*` for the unit and any short suffix.
For example, a `codex` seat named `codex-u12` or `CODEX-U12-a` is skipped, but a `codex` seat named `coder-u12` is not.
The unit token has no length limit in this exclusion; it is checked before validating persistent agent names.
Ignore unnamed seats and seats in unlisted workspaces.
Register the raw named Herdr rows before the agent check filters panes that have returned to a shell; keep that filtering for its live-difference report.
Reject an unsafe persistent name, a missing Herdr kind, or detected names differing only in case before writing, including ephemeral names.
A name matching an existing key case-insensitively keeps that entry and its spelling unchanged.

For each new persistent name, preserve its Herdr spelling as the map key, copy its kind, set `lifetime: persistent`, and supply `purpose: "Detected <kind> agent."` to satisfy the required purpose field.
Do not assign a role.
The setup check reports the missing role with a question until the user sets it.

The shared registration helper writes only the existing selected configuration; with no selected file, it creates neither a configuration nor agent paths.
Lock that file, reload its latest contents, check names and schema, and validate lane semantics and each new agent's planned paths before writing.
A detected name that clashes with a lane is refused without changing the map or creating its home.
When planning additions before homes exist, use absent peers' declared lanes for grouping and clashes; compare a declared lane to a folder only when that home exists.
A missing configured root is allowed while planning new known-agent paths; an existing non-directory or unreadable root remains an error.
For `fleets.yaml`, change only the selected fleet mapping and keep the other fleets intact.
Print `Note: added detected agent <name>` for each new entry, then complete its paths through [Missing Inboxes](#missing-inboxes).
Setup dry runs write nothing and print `Note: would add detected agent <name>`.

## Schema File

`skills/agent-fleet/references/fleet-config.schema.json` is a JSON Schema, draft 2020-12, for the whole `fleet-config.yaml`, including `agents` (R-FLEET-127).
Every tool that reads the file validates against it first.
An editor may use the same file to check the YAML while it is edited.
The schema fixes the required keys, the types, the 300-character limit on `purpose`, and the closed sets of keys, and it refuses unknown keys.
It uses only keywords the repository's schema validator accepts, the same limit as `skills/agent-fleet/references/agent-kinds.schema.json`.
Agent names are free within the folder restrictions of [Agent Folders and Lanes](#agent-folders-and-lanes); the schema adds no numbered-name rule.
Names that differ only in case are rejected in code, because a schema cannot compare two keys.

The kinds schema gains `start_args`, `session_args`, `setting_args`, and `launch`, and it refuses `relaunch_command`.
Rules that need another file, or a comparison between keys, stay in code: names that differ only in case, whether `kind`, `captain`, and `backend` exist, whether the kind has a template for each value the entry sets, and the lane checks of [Lane Validation](#lane-validation).
`fleet_agents.py entry validate` runs the schema and those checks and names the key and the rule for each error.

## Generated Commands

The tool generates every launch and relaunch command from the agent's entry, its kind, and the live herdr listing (R-FLEET-130).
Nobody writes or stores that command.
`relaunch_command` is removed from `skills/agent-fleet/references/agent-kinds.yaml` and refused by the kinds schema (R-FLEET-013).

Most kinds share one form:

```text
herdr agent start <name> --pane <pane> --kind <kind> -- <start_args> <session_args> <setting_args> <args>
```

`<name>` is the lowercase herdr name.
The kind holds only what differs, as argument templates.
`start_args` are fixed arguments passed first on every start and resume, and the start echo the tool matches includes them.
A kind's own trust flag may go there, such as grok's `--trust`, which skips its folder-trust dialog and makes grok record the folder in its own trust file.
Such a kind has trust step `none`, and its seats belong only in folders of a repository the operator has already trusted, as the herdr skill's rule that the user verifies a repository requires.
`session_args` are the arguments that resume a session, and they are left out for a fresh start.
`setting_args` maps each supported setting, `model`, then `effort`, then `backend`, to the arguments for that setting.
`model_command` and `effort_command` are optional slash-command templates that change a running seat's model or effort, not the launch command, and the kinds schema requires each to contain `{model}` or `{effort}` ([R-FLEET-252](agent-kinds-requirements.md#r-fleet-252-seat-model-and-effort-commands)).
`launch` is optional and is used only for a kind `herdr agent start` refuses.
The tool then generates a `herdr pane run` of `launch.command` with `launch.env`, followed by the same session, setting, and extra arguments and by `launch.final_args`, and a `herdr agent rename` to name the agent.
Before that rename, poll `herdr agent get <pane>` within the existing startup bound until an agent is registered in that same pane.
Look up the pane, not the name that the rename has yet to assign.
Retry `agent_not_found`; other read errors use the usual failed-step report.
A registration timeout names the pane and leaves the rename and later commands in `remaining`.

The block below is the shape of those templates.
A template ships only after a live check confirms it on a fresh start and on a resume.
The concrete xorc spellings are unconfirmed, so they are not a shipped template.
Codex effort, and every agy or xorc setting flag, stay unconfirmed and have no template until a live check records them (R-FLEET-131).
Grok's help lists `--model` and `--reasoning-effort`; neither has a template until a live check records it.

```yaml
agent_kinds:
  claude:
    session_args: ["--resume", "{session_uuid}"]
    setting_args:
      model: ["--model", "{model}"]
      effort: ["--effort", "{effort}"]
  xorc:
    session_args: ["-r", "{session_uuid}"]
    setting_args:
      backend: ["--backend", "{backend}"]
    launch:
      env:
        XDG_DATA_HOME: "{seat_dir}/data"
        XDG_STATE_HOME: "{seat_dir}/state"
      command: ["xorc", "--approval-mode", "approve-for-me"]
      final_args: ["{home}"]
```

The tool quotes each argument for the shell, so a value with spaces or special characters stays one argument.
An entry that sets a setting its kind has no template for is a configuration error naming the kind and the setting, and the value is not dropped.

The command-line help of the installed versions documents these flags, which are notes for the live check and not shipped templates by themselves:

- claude: `--model`, `--effort`.
- pi: `--model`, `--thinking`.
- grok: `--model`, `--reasoning-effort`.
- codex: `--model`.
  Its effort setting is unconfirmed.
- cursor: `--model`.
  No effort flag is listed, so an `effort` value on a cursor entry is a configuration error.
- agy and xorc: unconfirmed.

Placeholders in the templates are `{session_uuid}`, `{model}`, `{effort}`, `{backend}`, `{seat_dir}`, and `{home}`.
Any other placeholder in a template is a configuration error that names the template and the token.

## Agent Tool

`skills/agent-fleet/scripts/fleet_agents.py` prints YAML and accepts names in any case (R-FLEET-128).
`agent` acts on running agents, and `entry` edits the map.

`agent` commands:

- `agent launch NAME [PANE]` starts a listed agent that is not running; it and `agent relaunch` take `--over-allocation` and `--budget-override`, the operator's overrides, and `--trust`, which [The Trust Switch](#the-trust-switch) describes.
- `agent relaunch NAME [--fresh] [--session ID]` exits the agent and starts it again in the same pane, resuming its session by default.
- `agent stop NAME` exits the agent and leaves its tab open.
- `agent temp NAME` records a live seat with no entry as the fleet's temporary agent, under [Seats With No Entry](backend-capacity.md#seats-with-no-entry) (R-FLEET-221); the callers `agent launch` allows may run it, a seat recorded for another fleet is moved only by the quartermaster or the operator, and it prints the row it wrote.
- `agent check [--all]` reports differences between the map and what is running, faults first and the rest counted unless `--all` is given, as [Agent-Friendly Output](cli-tolerance.md#agent-friendly-output) describes.

`entry` commands:

- `entry list [--captain NAME]` and `entry show NAME` print the entries, each with its resolved home and inbox.
- `entry add NAME --purpose TEXT --kind KIND [--model M] [--effort E] [--backend B] [--captain NAME] [--seat-dir PATH] [--lane LANE] [--role ROLE] [--lifetime persistent|on-call] [--specializations TEXT-OR-LIST] [--arg VALUE ...]` adds an entry.
- `entry set NAME KEY VALUE` sets one value, `entry set NAME args --arg VALUE [--arg VALUE ...]` replaces the args list, and `entry unset NAME KEY` removes a key.
- `entry remove NAME` deletes the entry only.
  The agent, its home, and its inbox stay.
- `entry validate` runs the checks in [Schema File](#schema-file) and changes nothing.
- `entry rename OLD NEW [--dry-run]` renames an agent everywhere it is named, as [Renaming an Agent](#renaming-an-agent) describes.

`entry add` of a name that exists with the same values changes nothing, prints a Note, and exits 0; with other values it is an error that names the differing keys and `entry set`.
`entry unset` of a key the entry does not have changes nothing, prints a Note, and exits 0; a required key is still refused.
A key in another case is read as the valid key, with a Note.
An unknown key on `entry set` or `entry unset` is never guessed at: the tool writes nothing and the error names the nearest valid key and lists the valid keys.
The other entry commands that name one agent refuse an unknown name and list the known ones.
Each change is validated before an atomic write, so an invalid change leaves the file as it was, and comments and keys the change does not touch are kept (R-FLEET-136).
`entry set` of `args` replaces that list and does not append to it.
The entry writer supports `role`, `lifetime`, and informational `specializations` on add, set, and unset.
For `specializations`, a value beginning with `[` is a YAML flow list of strings; other values are text, and neither form changes launch settings or chooses a definition.
A malformed list or a non-string item refuses the whole write, as does `lifetime: ephemeral`.
Project subagent definitions are resolved from the work root even when the selected configuration is per-user.

`--dry-run` on launch, relaunch, or stop prints the generated commands and the checks' results, and changes nothing (R-FLEET-133).
A kind with `verified: false` gets that dry-run output only.

`agent launch` proceeds in this order:

1. Refuse when the agent is already running, naming its pane and `agent relaunch NAME` and `agent stop NAME` as the remedies, when a budget rule of [Seat Start](fleet-budget.md#seat-start) refuses it, or when no backend it can use has room in the fleet's allocation ([Allocation at Seat Start](backend-capacity.md#allocation-at-seat-start)).
2. Use PANE when it is given, and that pane must be at a shell prompt.
   Otherwise use the agent's existing tab, or else a new tab named after the agent.
3. Read the kind's trust step before starting.
   A `trusted_workspaces` kind is refused when its home is not listed in the kind's record, and the `Error:` names the home, the record, and the step.
   The tool reads that record, and writes it only under `--trust`.
   A `none` kind starts without a trust check; when its `start_args` carry the kind's own trust flag, the kind writes its record, and the tool writes none except under `--trust`.
   A `prompt_per_folder` kind whose record already lists the home starts as usual, and it does not wait on dialog chrome.
   For codex, a trusted project entry counts when its path is the agent home or any ancestor up to and including the git root.
   When the home has no git root, only the home itself is checked.
   For cursor, the slug is the resolved path with each run of characters other than ASCII letters and digits replaced by one hyphen, and with leading and trailing hyphens dropped.
   When that record is absent, the tool starts the agent, and when the trust dialog shows it stops at once with status `needs_trust` and exit 3, leaves the agent up, and does not send the naming line.
   While that record is absent, idle or done alone is not ready.
   The tool keeps waiting until the dialog shows, or until the kind's ready screen shows with no dialog, within the same bound.
   A ready wait that runs out names the pane and includes its last lines.
   The operator accepts the dialog, then runs the remaining command the report printed.
4. After resolving or creating the actual pane, wait within the existing exit-clear bound for that pane to have the shell in foreground and for the old agent name to disappear from herdr's agent list.
   Apply this check before every start, including a launch after a prior stop, a relaunch, and a custom launch template.
   Start the agent in its home, and wait a bounded time until herdr reports it ready.
   A non-zero `herdr agent start` whose error is `agent_not_ready` is not a failed start.
   The agent exists, and the tool treats that result as the trust dialog or as not ready yet.
5. Set its thread name with the kind's `session_naming` when the kind defines one.
   That send passes `--no-handoff`, and only a herdr_send report of `result: sent` counts.
   A refused or queued send is a failed step, and the tool prints the remaining command.
   The naming send does not pass `--disable-working` or `--wait 0`.

A pane is at a shell prompt when `herdr pane process-info` reports the same `shell_pid` and `foreground_process_group_id`.
Check that condition for each inspected agent-list row, including a row whose `agent` value is still set.
A row at a confirmed shell prompt is down; a busy pane or an unreadable process record stays unverified.
`agent check` inspects every reported row.
Single-agent idle, readiness, input-box, and naming waits filter the agent list by the target name, case-insensitively, before reading pane and foreground-process information for that target only.

`agent relaunch` proceeds in this order (R-FLEET-124):

1. Read the pane and session from herdr.
2. Run the checks below.
3. Append the pane and the session id to the fleet event log.
   A quit-line relaunch whose id is not known yet records pending, with no session id.
4. Send the kind's exit command through `herdr_send.py`, and wait, within one bound, until the pane is at a shell prompt and `herdr agent get` answers `agent_not_found`.
5. Start the agent in the same pane with the session arguments, or without them when `--fresh` is set, then finish as `agent launch` does from the ready wait onward.
   A quit-line relaunch appends the id from the quit line to the event log after this start succeeds.

A bound that runs out before the name is gone is the same report as a start that does not finish in time.
While the agent is running, `--session ID` is the session that is resumed, in place of the live session.
After `--fresh`, the reported session is the one herdr gives the new agent, or null when herdr has none yet.
When the agent has already exited, relaunch skips the exit and takes the session from `--session ID` or else the event log.
A recorded session of pending, unknown, or `from the exit line` counts as no session, and the tool stops with the no-session error.
When that recorded pane is not at a shell prompt and the agent has no tab at a prompt, the error names the pane and says it is not at a prompt.
`agent stop` runs through the exit and does not start.
The session field changes only on a start or a resume.
`agent stop` logs herdr's session when the kind trusts herdr and herdr has one.
Otherwise it logs the quit line this exit printed, when the kind has one.
Otherwise it carries the last session field forward, unchanged.
`unknown` is that field only when the log holds no id, which is already the record after `--fresh` or a fresh launch.
A stop of a kind whose `quit_line` sets `herdr: false` does not log herdr's agent_session.
`--fresh`, and a launch whose id is not known yet, log `unknown` before the start, and that replaces the older id.
A `--fresh` relaunch that stops before the start finishes, including `needs_trust`, leaves `unknown`, and the next down relaunch has no session.
When that launch reaches ready and herdr has a session the kind trusts, the tool appends that id.
A launch that stops at `needs_trust`, a ready timeout, a failed naming send, or `agent_not_ready` leaves `unknown` as the last session.
A relaunch record that names a session is appended only after that start succeeds.
A failed start appends a record that says it failed, and that record does not replace the last good session.
A start the agent rejects at once, by returning to the shell or by printing `No conversation found`, fails with that pane text and does not wait out the bound.
A naming send that does not take is a failed step, and the error includes that command.
The ready wait requires a verified empty input box for every kind.
Herdr reporting the seat idle is not enough, including when a trust record means the tool does not wait on dialog chrome.
The herdr_send tool accepts one empty frame and can report sent before that frame keeps the text, so the naming line is sent once more when it does not take.
The naming check uses the kind's `title` rule.
A rule of `{name}` matches that name alone, and `{name} | *` matches a title that continues after the name.
The naming send passes `--again`, so a prompt repeated within 60 seconds is typed.
A refused or queued naming send fails at once with herdr_send's result.
Every exit send, including stop, an up relaunch, and `--fresh`, waits for a verified empty input box before the exit send.
After that send, the exit requires the exit text on a new line or the process to leave.
When neither happens within a short bound and the agent is still the foreground, the exit is sent once more with `--again`, then fails with the pane's last lines and the remaining command.
That resend, and every other fleet resend, passes `--again` and does not depend on the exit text being shorter than 20 characters.
The exit is not typed once the shell is the foreground.
[Prompts and Trust Around the Exit](#prompts-and-trust-around-the-exit) covers a prompt the exit opens and the wait that follows every exit.
A line already on the pane before that send does not count as the rename.
A kind whose `ready` is `unverified` fails the ready wait at once with that reason.
`--session ID` and a parsed quit line log that id.
A down relaunch still reads only the last record.
Before starting in that pane, it waits within the existing exit-clear bound for the shell to be foreground and for herdr to release the old agent name, as an up relaunch does.
A stopped process alone does not prove that herdr has released its name; a failed wait reports the carried session and remaining commands without starting an agent.

The checks before an exit:

- The agent is idle or done.
  A working agent is refused.
  `--wait SECONDS` waits for its turn to end, and nothing interrupts a turn.
- Its input box holds no unsent text, read through the herdr safe-send profile.
- No dialog is open.
- For a relaunch, the kind's trust record covers the home, as [Prompts and Trust Around the Exit](#prompts-and-trust-around-the-exit) describes.
- A resume has a session value.
  Without one, and when the kind's session comes only from herdr, the tool stops with an `Error:` line that says `--fresh` needs direction to start without context, and it asks the operator.
  That error names the agent, says nothing was closed, and names both `--session ID` and `--fresh`.
  The tool does not send the exit.
  agy does not take a session from the quit line.
  A kind whose `quit_line` names the resume line may have no herdr session.
  The session is `--session`, then herdr's `agent_session`, and only then that quit line, unless `quit_line` sets `herdr: false`.
  Before the exit, `--dry-run` and the pre-exit report show the session as `from the exit line`.
  That text is not stored as a session.
  The event log records the relaunch as pending, and appends the id from the quit line after the start succeeds.
  The tool sends the exit and reads the session from the resume line after the last shell echo of the start command this tool ran in that pane.
  That echo is the command this tool ran, quoted the same way as the start, matched at the end of a line as [Start Echo Behind a Prompt](#start-echo-behind-a-prompt) defines.
  The fresh echo omits the session arguments, and the resume echo includes them.
The last line that is either echo is the anchor, including when that line is also a quit line.
A quit id is a match after that anchor.
When the event log's last launch or relaunch for that pane records a resume of an id, that id is the session unless a quit line after that resume's echo names a different id.
When that record is a fresh start, a quit line after the fresh echo is required, and none means no session.
Those two readings apply before the text-only anchor, and the text-only anchor applies only when the log has no start for that pane.
An up relaunch takes herdr's agent_session when the kind trusts herdr and herdr has one, otherwise the quit line, and it does not start when that line has none.
  A longer line that only begins with that command does not count as the echo.
  A resume line before that echo does not count, including one an alternate screen hid from the before snapshot.
  An id that also appears before the echo still counts on the resume line after it.
  When the history has no such echo, that exit has no resume line.
  When the line is missing or does not parse, the event log shows the session as unknown, and the tool stops without starting.
  The report says the agent is down, names its pane, includes the pane's last lines, and names both `agent relaunch NAME --session ID` and `agent relaunch NAME --fresh`.
  A kind whose `quit_line` sets `herdr: false` does not resume herdr's agent_session, including the session read after `--wait`.
  Claude takes its session from `--session` or from that quit line.

A failed check exits nonzero and changes nothing (R-FLEET-134).
All input goes through `herdr_send.py`.
Inside a pane, the exit send and the naming send omit `--external-caller`.
Outside a pane, they pass `--external-caller` and `--from fleet-agents`, because the daemon's fleet-monitor sweep would drop a message saved under that sender name.
The naming send and the exit send both pass `--no-handoff`.
The exit send also passes `--wait 0` and `--disable-working`.
Only a report of `result: sent` counts for either send.
A refused or queued naming send is a failed step, and the remaining command is printed.
A refused exit drops that message by id and reports that nothing was closed.
The tool never answers a trust or permission dialog, never kills a process, and never closes a tab.
When the agent does not exit or start in time, or a later command fails, the tool stops, reports the last step that worked, and prints the remaining commands with the session value.
A herdr_send that runs past its bound is that same report.
When the exit send is the one that did not finish, the last step that worked is the event-log record.

The caller's herdr pane decides who may run the command (R-FLEET-135).
An agent's configured captain, the quartermaster, the admiral, or the operator may launch, relaunch, and stop it.
Only the quartermaster, the admiral, or the operator may do so for a captain.
The tool refuses any other caller, and it refuses an agent acting on itself.
That refusal names the captain, the quartermaster, the admiral, and the operator, as far as each may act and is another agent; for launch, relaunch, and stop it also gives the command one of them runs, `fleet_agents.py agent ACTION NAME`.
The tool has no detached self-relaunch.
The same way the budget grant check does, this guards against mistakes and is not a security boundary.

`agent check` reports each difference with the command that settles it (R-FLEET-132):

- `unlisted`: an agent whose working directory is an agent home of this fleet and that has no entry.
- `not_running`: an entry with no live agent.
  This is information and not a fault, since some agents run only on demand.
- `wrong_kind`: the live kind differs from the entry.
- `wrong_home`: the live working directory is not the agent's home.
- `unmapped`: an agent folder with no map entry (R-FLEET-212), with its `folder` and the command `entry add NAME --purpose TEXT --kind KIND`; moving the folder aside settles it too.
  The check reports it instead of stopping, so the rest of the map is still checked.

Herdr does not report a model or an effort, so the check lists both as `unverified` and never claims they match.
It exits 3 when it finds `unlisted`, `wrong_kind`, `wrong_home`, or `unmapped`, and 0 otherwise.

### Start Echo Behind a Prompt

Traces To: R-FLEET-224

The fresh and resume echoes match by the generated command text, not by the prompt.
The command must end the line, apart from trailing spaces, and only whitespace or the start of the line may stand directly before it.
Any other text before it is taken as a shell prompt, such as `➜  name git:(branch)` or a multi-segment one, with two exceptions:

- Text made only of ASCII letters, digits, underscores, spaces, and `,.:;!?'•*-` is a sentence, as in `To continue, run codex resume <uuid>`.
  A prompt made only of those characters is therefore not recognized.
- Text that holds a `$` followed by a space and more text is another command after a prompt, as in `$ man codex`.

The quit line needs no such rule: its pattern matches anywhere on a line after the anchor.

## Prompts and Trust Around the Exit

Traces To: R-FLEET-226, R-FLEET-227, R-FLEET-228, R-FLEET-241, R-FLEET-242, R-FLEET-243

### A Prompt the Exit Opens

A kind may set `exit_prompt`, a regular expression over the visible screen that matches a line of the prompt the kind opens in answer to its exit command.
Only claude sets it, for the prompt that says background work is running; its `notes` say what evidence the pattern rests on.

The tool reads the visible screen before the exit, then looks for the prompt on every poll while the exit lands, once more before the `--again` resend, and on every poll while it waits for the process to leave.
The prompt shows when a line added to the screen since that first read matches `exit_prompt`, or when herdr reports a seat of a kind with `exit_prompt` as blocked, which covers a prompt whose text the pattern misses.
A line that was on the screen before the exit does not count, so transcript text that quotes the prompt is not one.
The tool then stops with the last step `exit sent`, the remaining commands, and an `Error:` line that quotes the matched line, names the pane, and says to keep the session open in that pane, let the background work finish or stop it, and run the command again.
It types nothing more.
The resend also passes `herdr_send.py`'s own proof of an empty input box.

### The Old Process is Gone

After every exit, for a stop and for a relaunch with or without a session move or `--fresh`, the tool waits within the exit-clear bound until the pane's shell is the foreground and herdr no longer lists the name.
A bound that runs out is the timed-out report, with the last step `exit sent`.
Before an up relaunch moves or starts anything, it reads both conditions once more; when either fails, it stops with `NAME is not offline in PANE`, naming `agent stop NAME` and then `agent relaunch NAME`.
A down relaunch has the same wait before its start.

### Trust Before the Exit

For a `prompt_per_folder` kind, an up relaunch reads the kind's trust record for the home before it waits for a turn or sends anything, by the rules `agent launch` uses.
`--dry-run` and the pre-exit checks show the result as `trust`:

- `trusted`: the record covers the home.
- `running in the home`: the record does not cover the home, but a seat of the same kind already runs there, so it has passed the dialog, and the relaunch goes on.
- `not checked`: the kind's `record` names no file this tool can read, and the relaunch goes on.

Otherwise the relaunch refuses, in a dry run too, and nothing is closed.
The `Error:` line gives the operator's way forward: in another pane, create the home and start the kind there, accept the dialog, exit it, and run the relaunch again.
When that start shows no dialog, the kind trusts the home in a way its record does not show, and the line names `agent stop NAME` and then `agent relaunch NAME`, which starts without this check and stops at `needs_trust` if a dialog does show.
A down relaunch has nothing to exit, so it does not refuse; it stops at the dialog as `agent launch` does.

### The Trust Switch

Traces To: R-FLEET-241, R-FLEET-242, R-FLEET-243

`--trust` is read by `agent launch` and `agent relaunch`, and it is off by default.
Without it, nothing in this section runs.
The new logic lives in `trust_grant.py`, `trust_repo.py`, `trust_records.py`, and `trust_file.py`, not in `agent_run.py`.

The tool decides before it exits or starts anything, and a refusal leaves the pane, the event log, and every trust record as they were.
It reads only the kind's own record, and a kind whose trust step is `none` with no trust flag in `start_args` has no record to read, so `--trust` adds nothing for it and the result says `none needed`.

**The main checkout.**
The tool runs `git rev-parse --show-toplevel --path-format=absolute --git-common-dir` in the home, then `git worktree list --porcelain` against that common directory, not through the home's own `.git`.
The main checkout is the first entry of that list.
The home's top-level folder must itself be an entry of that list, so a home whose `.git` file only names another repository's directory is not one of that repository's worktrees and gains none of its trust.
A bare repository, a home outside any repository, a failed git command, or a missing git program has no main checkout.

**The proof.**
The kind's record must list that main checkout itself, by the same path rules as the home check below: an ancestor of the main checkout does not count.
A missing, unreadable, or unparsable record is not a proof.
The `Error:` line names the main checkout as the folder to trust, the kind, and the record, and says to start the kind there, accept its dialog, exit it, and run the command again.

The proof reads, and the home check reads, per record:

- `~/.claude.json`: the proof needs `projects."<main>".hasTrustDialogAccepted` to be `true`.
  The home check reads the home or an ancestor up to the git root, as before.
- `~/.codex/config.toml`: the proof needs `[projects."<main>"]` with `trust_level = "trusted"`.
  The home check is the same as before.
- `~/.grok/trusted_folders.toml`: the proof needs `[folders."<main>"]` with `trusted = true`.
  The home check is not read, because `start_args` passes the flag.
- `~/.cursor/projects/<slug>/.workspace-trusted`: the proof needs the file for the main checkout's slug.
  The home check reads the file for the home's slug.
- `trustedWorkspaces` of a `trusted_workspaces` kind: the proof needs the list to hold the main checkout.
  The home check needs the list to hold the home.

**The grant.**
When the home is already trusted, the result says `already trusted` and nothing is added.
An exact entry for the home that is present with a value other than trusted refuses, for codex, and the `Error:` says to change it by hand.
A claude entry whose `hasTrustDialogAccepted` is `false` is the default claude writes for a folder it has seen, not a refusal, and it counts as no entry.
A home that is not trusted yet is handled per kind:

- A kind whose `start_args` already pass `--trust`, grok, gets nothing more: the flag is already on every start and resume and is never repeated, and the result says `flag`.
- No kind has a trust flag for interactive starts that is passed only under `--trust`: pi's `--approve` is not used, because pi reports no first-run prompt, and Cursor's `--trust` is for headless runs.
- claude sets `projects."<home>".hasTrustDialogAccepted` to `true`.
- codex appends a `[projects."<home>"]` table with `trust_level = "trusted"`, and only when `projects` has no such entry; the new text must parse, and must equal the old content plus that one entry.
- `trusted_workspaces` appends the home to `trustedWorkspaces`.
- cursor is refused with an `Error:`: the tool does not know what `.workspace-trusted` must contain beyond its existence, so it writes no guess; the operator accepts the dialog once in the folder.
- A kind with a trust record of another form is refused the same way.

The home is the resolved agent home, never its parent and never the repository, and the key written is that resolved path.
The write happens after every check passes and before the event log's start record or any exit, so a refused turn writes nothing.
`--dry-run` stops before the write and shows the result.
An up relaunch with a granted write skips the trust refusal of [Trust Before the Exit](#trust-before-the-exit), and the result shows `trust_grant` instead of `trust`.

**The write.**
It follows a symbolic link to the real file, so the link stays.
It reads the file, changes only the one entry, writes a temporary file in the same directory with the file's mode, and flushes it.
Just before the replace, it reads the file again; when the content differs from what the change was made from, it makes the change again from the new content, up to three times, and then refuses.
It replaces the file with `os.replace`, which is atomic, and removes the temporary file on any failure.
JSON is parsed strictly and refused when a key is repeated or the shape is not the expected one, and is written back with the indent it had.
The only window left is the time between that last read and the replace.

**The record.**
The event log gets `agents trust NAME home=HOME record=FILE` before the start record, and the result carries `trust_grant` with the `action`, the `home`, the `main_checkout`, and the `record`.
`action` is `none needed`, `already trusted`, `flag`, or `write`.

**Where the switch is named.**
A launch stops at `needs_trust` with a `trust_switch` line, a relaunch refused for an untrusted home, and a `trusted_workspaces` refusal each end with a sentence that names `--trust`, only when the same proof and grant would succeed for that home now.

## Renaming an Agent

Traces To: R-FLEET-210, R-FLEET-211, R-FLEET-212

`fleet_agents.py entry rename OLD NEW [--dry-run] [--fleet NAME]` renames one configured agent.
[Fleet Rename](fleet-rename.md) renames the whole fleet.
It shares the plan, checks, and writers of [Turning an Agent Into a Lane](agent-fleet.md#turning-an-agent-into-a-lane), keeping the agent's lane, if it has one.

The command first builds the whole plan and runs every check, writing nothing:

1. Load the agents map and resolve `OLD`.
2. Refuse a new name that fails the name rule, is reserved, is held by another entry, or equals a lane name, and a new home that already exists while the old home still exists.
3. Ask herdr for live seats by the old name; refuse a running agent, naming `agent stop OLD`, and refuse when herdr cannot be read.
   A running agent is refused because the [relaunch](#relaunch-into-the-configured-home) finds its seat by name and herdr still lists the old one.
4. Refuse an open task whose status is `in_progress` and whose `claimed_by` is the agent; its captain releases the claim first.
5. Apply the map change to a copy of the document and run the same validation `entry set` runs.

The plan has these steps, in order; a step already in its end state is left out:

1. Rename the old home to the new name's home, which carries the agent's `AGENTS.md` and its default `_inbox/` whole.
2. Write the map under its lock: rename the key and the `captain` values that named the agent.
   When this write fails, the folder is renamed back.
3. Move a configured inbox outside the home to the new name's inbox, then complete the home, inbox, `read/`, and `.gitignore`.
4. Set each policy field that names the agent through the policy setter, under its lock: `captains.N.name`, which moves a default inbox with it, `captains.N.quartermaster`, `captains.N.admiral`, `quartermaster.name`, `admiral.name`, and `quartermaster_captain`.
   An inbox field beside a renamed name that held the old inbox path is set to the new one.
5. Rewrite the assignee and `claimed_by` of each open task and subtask on the board, as the lane conversion does.
6. Move the agent's hang watch entry under each captain to the new name, and move a captain's own watch list to the new captain name, through the policy tool's watch edit.
7. Append one event-log line per step.

Output is a YAML mapping of `agent`, `new_name`, `dry_run`, `steps`, `relaunch`, and, for a kind whose `session_scope` is `start_folder`, `sessions`.
`relaunch` is the command `fleet_agents.py agent launch NEW` that starts the agent in its new home.
`sessions` names the folder that holds the kind's sessions and memory for the old home and the folder the kind uses for the new home, from the kind's `session_files.transcripts`, and says that `agent launch` moves and copies nothing, so the operator moves or links the old folder before the launch to keep them; the rename never writes there.
Only a relaunch of a running agent copies memory, as [Memory Copy](#memory-copy) describes, and a renamed agent is stopped.
A kind with no `session_files` gets a `sessions` note that its sessions stay filed under the old folder.

## Relaunch Into the Configured Home

Traces To: R-FLEET-184, R-FLEET-185, R-FLEET-186, R-FLEET-187, R-FLEET-214, R-FLEET-215, R-FLEET-227, R-FLEET-228, R-FLEET-229

The requirements are in [Relaunch Into the Configured Home Requirements](relaunch-home-requirements.md).

### Kind Fields

Each kind in `skills/agent-fleet/references/agent-kinds.yaml` may set these keys, and its `notes` mark a finding not checked live as unverified (R-FLEET-187):

- `session_scope`: `start_folder` when the kind files each session under the folder it started in, or `global` when one store serves every folder.
- `session_files`: where a `start_folder` kind keeps its files, for a kind whose sessions the tool can move.
  `transcripts` is the folder that holds `<id>.jsonl` and an optional `<id>/` folder for one start folder.
  `running` is the folder that holds one JSON record per running process, with `sessionId` and `cwd` fields.
  `memory` is the optional name of the memory folder inside `transcripts`, for a kind whose memory a relaunch copies; only claude sets it.
  A leading `~` is the user's home.
  `{folder}` is the resolved start folder with each character other than an ASCII letter or digit replaced by one `-`, so `/.` becomes `--`.
A `start_folder` kind whose start folder is held where moving files cannot change it has no `session_files`, so its relaunch into a new home refuses (R-FLEET-185).
Grok is such a kind: a resume from another folder opens in the old folder even after its transcript and `meta.json` were moved or rewritten, because grok also keeps the folder in its own databases; its `notes` give the paths.

### Order

This applies to an up relaunch that resumes, so not to `--fresh` or to a down relaunch.

1. Before the exit, read the seat's `cwd` from `herdr agent list`.
   A move is planned when the kind's `session_scope` is `start_folder`, the `cwd` is set, and it resolves to a folder other than the resolved home.
2. A planned move for a kind with no `session_files` stops before the exit, with an `Error:` line that says nothing was closed and names `agent relaunch NAME --fresh`.
3. `--dry-run` and the pre-exit checks show `session_move` with the `from` folder and the `to` home.
   When the session id is known before the exit, they also show `source`, the transcripts folder the move takes the session from (step 7).
4. When the session id is known before the exit, the tool runs the checks of steps 6 and 7 before it sends anything to the pane (R-FLEET-214).
   For a `start_folder` kind with `session_files`, it runs them even when no move is planned, with the home as the old folder, so a missing transcript is caught for an agent already in its home.
   When the one transcript found is already in the home's `transcripts`, no move is needed: the relaunch resumes as one without a move, and the pre-exit checks show `session_move` with that `source` only when a move was planned.
   A failed check stops with an `Error:` line, sends nothing, records nothing, and leaves the agent running.
   When the id comes from the exit line, it is not known until after the exit, so these checks run only after it.
5. After the exit, and once the session id is known, the tool confirms that [the old process is gone](#the-old-process-is-gone).
6. The id must have the UUID form 8-4-4-4-12 of hex digits, so it cannot name another path.
7. The source is `<id>.jsonl` in the old folder's `transcripts`, with the `<id>/` folder beside it when one exists.
   When that file does not exist, the tool looks for `<id>.jsonl` in every folder the `transcripts` template names, with `{folder}` matching any one folder name, such as `~/.claude/projects/*/<id>.jsonl` (R-FLEET-215).
   Exactly one match is the source; no match, or more than one, stops the relaunch, and the `Error:` line names each match.
   The target is the same names in the home's `transcripts`.
   A source that is the target needs no move; otherwise a target file or folder that already exists stops the relaunch.
   The move checks these again after the exit.
8. The tool creates the target folder, renames the file, and then renames the folder.
   When the folder rename fails, the file is renamed back before the stop.
9. The start runs in the home as before.
   After it reaches ready and the naming send took, the tool polls, within the exit-seen bound, the `running` folder for a record whose `sessionId` is the id and whose `cwd` resolves to the home.
   The record is written by the process and removed when it exits, so a match is the started agent.

A stop at steps 5 through 8 comes after the exit, so the tool appends `agents stop NAME pane=PANE session=ID` first; a later `agent relaunch NAME` then resumes that id as a down relaunch, which does not move files or copy memory.
The `Error:` line names the path at fault and the remedy, and no session file is overwritten or deleted.

A confirmed resume reports the session, as before, and adds `moved` with the `from` and `to` transcript folders.
An unconfirmed start logs `session=unknown`, reports `session: null` and `resumed: false`, and exits 1 with an `Error:` line that names `agent relaunch NAME --session ID`.

### Memory Copy

Traces To: R-FLEET-229

An up relaunch, with or without `--fresh`, copies memory when the kind sets `session_files.memory` and the live seat is of that kind.
It runs after [the old process is gone](#the-old-process-is-gone) and any session move is done, and before the start, because Claude loads memory when a session starts.

The kind files memory by project, not by start folder: `{folder}` in `transcripts` is here the main checkout of the git repository that holds the folder, so a repository's subfolders and linked worktrees share one memory folder, and outside a repository it is the folder itself.
The target is that folder for the home.
The sources, in order, are that folder for the live `cwd`, and the memory folder beside the transcript when the session is moved, which differs after the agent's folder was renamed.
A source that does not exist, or that is the target, also through a link, is left out, and with none left there is no copy, as when the old folder and the home are in one repository.

The tool creates each file it copies, with its times and mode, and never opens an existing file for writing.
A file already at the target is kept; when its content differs, it is reported.
A link or other special file is not copied.
A file that cannot be copied is reported, its partial copy is removed, and the rest are still copied.
The sources are never changed or removed.

`--dry-run` and the pre-exit checks show `memory_copy` with the `from` folders and the `to` folder.
The result adds `memory` with the same folders, the number of files `copied`, and the `kept` and `failed` paths when there are any.
Kept and failed files also print a `Note:` line at the time of the copy, and the relaunch goes on.

## Backend Source

An agent's entry is the only place that says which backend it uses, and the backend registry's `type` says whether that backend is `local` or `cloud` (R-FLEET-052, [Backend Capacity](backend-capacity.md)).
An agent counts as local only when `backend` names a readable `local` registry entry, as decided by `backends.local_backend`.
Every other agent (a `cloud` entry, a missing entry, an unreadable registry, no `backend`, or no entry) counts as cloud, so a missing entry or unreadable registry can only block local notional work.
An agent with no `backend` is counted as R-FLEET-052 states.
The fleet policy does not hold `seats.local`.
The policy schema refuses that key.
There is no fallback, no conversion from the old list, and no `local` subcommand.

These readers use the entries (R-FLEET-137):

- The daemon's backend section, its lane counts, and its over-limit mark.
- The notional work gate, which looks up the named agent's entry.
- The backend registry check (`fleet_backends.py validate`), which reports an entry whose backend is not in the registry.
- The cross-fleet capacity view (`fleet_backends.py usage`).

The daemon finds each captain's entries through that captain's `work_area` in the policy, matches them to the live listing by lowercase herdr name, and rereads the file when it changes.
When the file is missing or invalid, the daemon counts that work area's agents as cloud and names the error in the next wake.
Nothing about the match is stored in fleet state.

## Who Changes an Entry

The operator and the fleet's captains change entries through the tool.
The operator may also edit the file directly (R-FLEET-020, R-FLEET-138).
The tool appends each change to the fleet event log with the old and new values.
An entry grants nothing.
Choosing a model, an effort, or a backend stays subject to the existing budget, allocation, and lane rules.
When a captain moves an agent to another model for longer than the current task, it updates the entry in the same step, so the next relaunch keeps the choice.

The `agent-fleet` skill tells a captain to launch, relaunch, and stop with `fleet_agents.py agent`, and to run `agent check` at kickoff (R-FLEET-139).
That replaces the instruction to edit a relaunch command by hand for a fresh start.
The ban on roster files stays, and it says that `agents` holds intended setup only.

## Agent Folders and Lanes

Traces To: R-PEER-001, R-PEER-002

A lane groups peers doing the same kind of work, such as `builders`.
A peer is one agent in that lane, such as `builder1`.
The default layout is:

```text
<repo root>/
  AGENTS.md
  agents/
    AGENTS.md                    # optional, shared by every fleet agent
    fleet-config.yaml            # or fleets.yaml, never both
    _data/
      todos.yaml
      decisions.yaml
      worklog/                   # month folders containing daily files
    captain/
      AGENTS.md                  # optional, this agent only
      _inbox/read/
    +builders/
      AGENTS.md                  # optional, shared by this lane
      builder1/
        AGENTS.md                # optional, this peer only
        _inbox/read/
      builder2/
        _inbox/read/
    reviewer/
      _inbox/read/
    envoy/
      _inbox/read/
```

Every agent has its own home and inbox; peers never share an agent home.
A direct folder under the agent root is an agent folder unless its name begins with `+` or `_`.
A leading `+` marks a lane folder; the lane name is the folder name without `+`.
A lane folder holds shared instructions and one direct folder per peer, never another lane.
A leading `_` is reserved for non-agent data such as `_data` and `_inbox`; leading `-` is refused because it reads as a command option.
No agent name or agent folder begins with `+`.
An agent folder is named for its configured name in lowercase, with case-insensitive matching of existing folders.
Agent names and lane values must match `[a-z][a-z0-9_-]{0,31}` without regard to case; unsafe values are configuration errors and are not used to build paths.
Within that safe character set, names are free: `builder1` and `builder2` are ordinary names, not a count or a base-name convention.
A lane name follows the same naming restrictions as an agent name.

For a peer, path resolution inserts `+<lane>/` before the agent-name component of the home and inbox templates.
Thus an agent resolves to `agents/<name>/`, and a peer to `agents/+<lane>/<name>/`.
The shared records belong in `_data/`, replacing per-purpose `_todos/`, `captain/decisions.yaml`, and `captain/worklog/` locations.
The reserved work-log path does not introduce the work-log tool.

## Instruction Order

Traces To: R-PEER-003

Kickoff prints instruction paths from least to most specific:

1. User-wide `AGENTS.md`.
2. Repo-root `AGENTS.md`.
3. `agents/AGENTS.md`.
4. `agents/+<lane>/AGENTS.md`, for a peer only.
5. The agent's own `AGENTS.md`.

Skip missing files.
The agent reads them in that order, and the later file wins a conflict.
Use the configured agent root in place of `agents` when it differs.

## Lane Validation

Traces To: R-PEER-008, R-PEER-009, R-PEER-013, R-PEER-014

Each peer has its own `agents` entry, with its own purpose, kind, and optional model and other settings.
Peers may differ in every setting except their dispatching captain and their work role.
There is no `count` key or shorthand that starts several peers from one entry.
The `captain` key names the dispatching captain; `lead` remains a permanent input alias.
Peers of one lane do the same role and name the same captain; report a lane whose peers name different captains.
The shared reader and setup check report differing role values, including a missing value beside a supplied value.
Role values compare exactly; captain names compare case-insensitively.

Compare `lane` to the containing folder's lane name in lowercase.
Derive it from that folder when absent.
When set on an agent outside a lane, or different from the containing lane, report the agent, the key, and the folder as an error.
Changing the key does not move the peer: move its folder too, and the check fails until they match.
Report a peer folder with no map entry.
Before checking a known map agent's home, complete its paths through [Missing Inboxes](#missing-inboxes) and print creation notes instead of reporting a repaired home missing.
A command that only reports runs that step as a dry run, so it notes the missing home and does not also report it as an error.
Refuse a lane name that equals any agent name case-insensitively, naming both, because both todo assignment and message addressing would be ambiguous.

## Missing Inboxes

Traces To: R-PEER-010

A known agent is a key of the `agents` map.
When a tool uses a known agent's inbox, the shared reader finds the agent's home by name under the agent root, directly or in a lane folder, whether or not it holds the agents file, and never by the layout template; the template only says where a new agent would go.
It then creates, in this order, whatever is missing: `_inbox/`, `read/`, and `.gitignore`, which holds the single line `*` so mail is never committed.
It prints `Note: created <path>` for each, or `Note: would create <path>` on a dry run, which creates nothing.
A known agent with no home, or with two, is refused with the candidates and the remedy (`fleet_agents.py add`, or fix the folder), and nothing is created; only the commands that create or move an agent, and setup's repair of missing folders, create a home.
Resolve and validate the home, inbox, `read/`, and `.gitignore` paths before creating anything; refuse an escape from the configured agent root, including through a symlink.
Existing files, an existing `.gitignore` included, are unchanged, and an existing inbox gains only the `read/` or `.gitignore` it lacks.
A file where one of the folders belongs is left in place for the caller to report.
A path another sender creates first, between the check and the creation, is already there: it is neither an error nor noted.
With a custom `layout.inbox`, a peer's inbox is worked out from the same lane folder as its home.
An unknown agent is refused without creating a folder; a lane is not an agent and has no inbox.
Kickoff, `herdr_send.py`, [Agent Mail](agent-mail.md), daemon wake and alert writes, setup, and the meta-repository check use this one helper; peer inboxes are created in the lane subfolder.
`fleet_agents.py entry validate`, `fleet_agents.py agent check`, and kickoff's raw-herdr audit only report: they run the helper as a dry run for every known agent, so they create nothing and print `Note: would create <path>` for each missing path.
The agent check's registration of a detected agent still completes that agent's paths, as [Detected Agents](#detected-agents) says.

## Promotion Scope

Traces To: R-PEER-001 through R-PEER-011

This layout and lanes replace the earlier numbered-peer proposal: no shared home or numbered-name parsing survives.
The captain, quartermaster, and admiral follow [Armada](armada.md).
Role schemas and the setup check are defined in [Fleet Roles](fleet-roles.md) and [Fleet Setup Check](fleet-setup-check.md); [Meta Repositories](meta-repos.md), [Work Log](work-log.md), and [Envoy Agents](envoy-agents.md) define their related contracts.
Lane assignment and claims are specified by [Task Management](task-management.md#lane-assignment-and-claims), and peer messaging and tracking by [Agent Fleet Coordination](agent-fleet.md#peers-in-lanes).

## Verification

Traces To: R-FLEET-127, R-PEER-001 through R-PEER-011

These tests cover this contract.
Layout tests cover standalone and peer folders, instruction order and missing files, cwd identity, case collisions, derived and mismatched lanes, lane/agent clashes naming both, missing and unlisted folders, and known-only inbox creation.
Task tests cover lane visibility, locked claims, a competing claimant with no write, retry by the claimant, and captain release after a peer dies.
Messaging and tracking tests cover lane-address refusal and separate peer names.
The shared reader, schema, kickoff, send tool, audit, hang-watch writer, and decision log use the same lane walk.
Unit tests cover each schema rule and cross-check, every create, read, update, and delete command, a refused change that leaves the file untouched, name case, launch, relaunch, and stop for every kind against real herdr in a throwaway named session with inert agent programs, each refused check, a failure at each step, the caller check, each `check` result, and the event log entry.
Use the installed herdr, or run herdr in a container when Podman or Docker is available.
When the local test image is absent, build it locally from [herdr.Containerfile](../../.ci_scripts/herdr.Containerfile); never publish the image.
Skip when herdr and a container engine are unavailable, or when the local image build fails.
Print the reason to standard error once per skipped test class, including in the default test runner output.
With `FLEET_REQUIRE_REAL_HERDR=1`, fail instead of skipping when the dependency is unavailable.
Keep a fake only for a failure the real dependency cannot produce, and state the reason at that use.

The lane count, over-limit, and notional gate tests run from agent entries, and a policy holding `seats.local` is refused.
A live run on scratch agents launches, resumes, starts fresh, and stops each verified kind, and confirms that each shipped template applies the model and effort on a resume and on a fresh start.
Grok has no setting templates.
Codex effort, and agy and xorc setting flags, are not given templates until that live check records them.

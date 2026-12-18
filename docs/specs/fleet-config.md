# Fleet Configuration and Agent File Layout

## Overview

This specification defines the fleet configuration file `fleet-config.yaml` and the configurable file layout it holds, shared by the `agent-fleet` and `decision-log` skills and the fleet-monitor tooling.
It moved out of [Agent Fleet Coordination](agent-fleet.md#fleet-configuration-and-agent-file-layout) to keep that document within the line limit.
The requirements stay in [Agent Fleet Coordination Requirements](agent-fleet-requirements.md).

Traces To: R-FLEET-003, R-FLEET-004, R-FLEET-006, R-FLEET-013, R-FLEET-019, R-FLEET-020, R-FLEET-052, R-FLEET-067 through R-FLEET-076, R-FLEET-124, R-FLEET-126 through R-FLEET-139

## Purpose

`fleet-config.yaml` holds every setting that places files, defines kinds, and, in the project file, records each agent's intended setup.
It replaces the former `agent_files/agent-kinds.yaml` override.
The built-in agent kinds stay in `skills/agent-fleet/references/agent-kinds.yaml`.

## Configuration Schema

The file is a YAML mapping.
Every key is optional, and the block shows each default, which reproduces the layout from before the file existed:

```yaml
root: agent_files
layout:
  agents_file: "{root}/{Name}/AGENTS.md"
  inbox: "{root}/_inbox/{name}/"
kinds: {}
```

- `root`: the agent root directory, relative to the work root.
- `layout.agents_file`: the path template of an agent's `AGENTS.md`, relative to the work root.
- `layout.inbox`: the path template of an agent's inbox directory, relative to the work root.
- `kinds`: the agent-kinds map, in the form the former override's `agent_kinds` section had, merged key by key over the built-in kinds.
- `agents`: the optional map of intended agent setup, defined in [Agents Map](#agents-map).
  It is read only from the project file.

An unknown top-level key, an unknown `layout` key, or an unknown key inside an agent entry is a configuration error.
The schema `skills/agent-fleet/references/agent-kinds.schema.json` keeps validating the merged `kinds` map.

For example, `agents/{Name}/AGENTS.md` with the default inbox `agent_files/_inbox/{name}/` moves agent homes to `agents/` and keeps inboxes under `agent_files/`.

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

## Resolving Paths

To resolve a path for an agent name:

1. Expand the placeholders of the template, substituting `{root}` first.
2. Join the result to the work root.
3. Walk the joined path one component at a time, matching each component case-insensitively against the existing directory entries and using the entry as found.
4. When no entry matches a component, keep that component and the rest as expanded, because the path may not exist yet.
5. When more than one entry matches a component, because two folders differ only in case, stop with a hard error that names both.

The home directory is the directory part of the resolved agents file path.

## Inferring the Agent From the Working Directory

Kickoff infers the agent as an ordered decision:

1. When `--as <name>` is given, use it, in any case, and resolve the home and inbox for that name by Resolving Paths.
2. Otherwise split the directory part of `layout.agents_file` into components.
3. Match those components in reverse, case-insensitively, against the path of cwd relative to the work root, trying cwd and then each ancestor up to the work root.
4. At the first match, the directory at the name placeholder is the agent name, as found on disk.
5. When nothing matches, fail with `Error: cannot infer agent name from cwd; pass --as <name>`.

A match at an ancestor, such as a subdirectory of an agent home, identifies the same agent.
The match is anchored at the work root, so the template components must make up the whole relative path of the directory tried, and a name that starts with an underscore is no agent.
A cwd under `repos/<name>/` matches no agent home, so a caller there passes `--as`.

## Agent Discovery

The audit replaces the name placeholder in the directory part of `layout.agents_file` with a single-component wildcard and globs the result under the work root, case-insensitively.
Each matched directory is an agent, named by the component at the placeholder as found.
Names that start with an underscore are skipped.
Two matches that differ only in case are the hard error of Resolving Paths.

## Discovery and Precedence

The project configuration is found by this ordered walk from cwd:

1. In each directory from cwd upward, look for `<dir>/fleet-config.yaml`, then `<dir>/agent_files/fleet-config.yaml`, then the legacy file at the same two places.
2. The first directory with any of these becomes the work root, and the file found there is the project configuration.
3. When no directory has one, the work root is the nearest directory holding the root directory, `agent_files` unless the user-wide file sets another.

The walk does not treat a directory named `agent_files` as a candidate work root, so running from inside `agent_files/` finds the parent.

`AGENT_WORK_ROOT`, when set, names the work root, and the project configuration is looked up in it by the same two places.
The `--config <path>` flag and then the `AGENT_FLEET_CONFIG` environment variable name the project configuration file directly and skip the walk for it.
When either is set and `AGENT_WORK_ROOT` is not, the work root is still found by the walk, and only when the walk finds none is the work root taken from the named file by the same two places: a file at `<W>/fleet-config.yaml` or `<W>/<root>/fleet-config.yaml` gives the work root `W`, never the root directory itself.

The user-wide file is `${XDG_CONFIG_HOME:-~/.config}/agent-fleet/fleet-config.yaml`, in the folder of [Fleet Configuration Folder](config-paths.md).
It is a base layer, and the project configuration merges over it key by key: `root`, `layout.agents_file`, `layout.inbox`, and each entry of `kinds` by its kind name.
`agents` is not part of that merge.
It is read only from the project file, and an `agents` key in the user-wide file is a configuration error that names the key.
For `root`, `layout.agents_file`, `layout.inbox`, and `kinds`, a key the project file leaves out takes the user-wide value, and a key neither file sets takes the built-in default.
The precedence, highest first, is the flag, the environment variable, the project file, the user-wide file, and the built-in defaults.
The user-wide file alone activates a layout in a work root that has no project file.
A named file that does not exist, or a configuration that fails validation, is an `Error:` line and a nonzero exit.

## Legacy Kinds File

A work root with no `fleet-config.yaml` may hold the legacy `agent-kinds.yaml`, in the same two places.
Its `agent_kinds` map is read as `kinds`, with `root` and `layout` at their other layers' values.
Kickoff prints a visible deprecation warning for each use, as a `warnings` top-level key of its YAML.
A work root that holds both files is a hard error that names both.
A later, separate change removes the fallback.

## Unchanged Paths

- The board path stays the fleet policy's `work.todos`, which wins when set, and the layout has no board key.
  When unset, it defaults to `{root}/_todos/todos.yaml` under the work root, which is `agent_files/_todos/todos.yaml` with the default `root`.
- An explicit lead inbox in a fleet-monitor policy stays an absolute path, and the layout does not change it.
- The backend registry path stays the fleet policy's `backends.registry`, resolved as [Backend Capacity](backend-capacity.md#backend-registry) defines.

## Shared Reader

The reader lives in a shared library under `skills/_lib/`, as `fleet_config`, so the `agent-fleet` and `decision-log` skills resolve the layout the same way and neither imports the other.
It takes the flag value, the environment, cwd, and the work root, and returns the work root, the effective `root`, `layout.agents_file`, `layout.inbox`, `kinds`, and the project file's `agents` map, plus any deprecation warnings.
Every tool that needs an agent's home or inbox gets it from this reader, so a later optional `home` key on an entry can be added without changing existing entries or adding a second path resolver.
`decision-log` reads only `root` and the layout, and ignores `kinds`, `agents`, and the legacy kinds file.

## Consumers

These paths follow the configured layout:

- The decision log's default file is `{root}/lead/decisions.yaml` under the work root, found by Discovery and Precedence including the user-wide file.
  `--file` and `DECISION_LOG_FILE` still win, and `AGENT_WORK_ROOT` must hold the configured root directory.
  See [Decision Log](decision-log.md#storage).
- The decision log's `recorded_by.agent` is the agent whose home, by the agents file template, holds the current directory, excluding names that start with an underscore.
- A new lead's derived default inbox in the fleet-monitor policy is the `layout.inbox` template resolved for the lead's name and `work_area`, which is a work root, so the layout is read from it.
  Renaming the lead moves an inbox still at the derived default to the newly resolved path.
- The raw-herdr audit, kickoff identity, the inbox section, and the report path use the resolution above.

## Agents Map

The project file's `agents` map records how each named agent is meant to run.
Herdr cannot report that intended setup, so the map is not a roster of live state (R-FLEET-019, R-FLEET-126).
An absent `agents` key means the project has no entries.
A live agent with no entry counts as cloud under R-FLEET-052.

```yaml
agents:
  Implementer:  # herdr name: implementer
    purpose: >-
      Implements one scoped change at a time, with tests.
      Never reviews its own work.
    lead: FleetLead
    kind: codex
    model: example-model
    effort: high
  LocalTester:  # herdr name: localtester
    purpose: Runs test suites and reports failures with their causes.
    lead: FleetLead
    kind: pi
    model: example-local-model
    backend: example-backend
    args: ["--example-flag"]
```

The fields are:

- `purpose`: a required string of at most 300 characters.
  It says what the agent is for, in a sentence or two, so a lead can choose whom to dispatch.
  The agent's own `AGENTS.md` stays the authority for its instructions and wins when the two disagree (R-FLEET-129).
- `kind`: a required string.
  It names a kind in the merged agent kinds.
- `model`: an optional string, passed to the kind as written.
  When it is absent, the runtime's own default applies.
- `effort`: an optional string, passed to the kind as written, with the same default rule.
- `backend`: an optional string naming a local or cloud backend registry entry.
  The endpoint of a local backend stays in the registry.
  An agent counts as local only when `backend` names a readable `local` entry in the registry; every other agent counts as cloud, and an agent with no `backend` is counted as `unassigned` (R-FLEET-052).
  A cloud `backend` is passed to the launch command only when the kind has a `backend` template in `setting_args`, and is not an error without one.
- `lead`: an optional string, the lead that dispatches and relaunches the agent.
  When it is absent, the agent is a lead itself or the fleet has one lead.
- `args`: an optional list of strings, extra launch arguments.
  The list never holds credentials, because process arguments are visible to other programs.
  `entry add` and `entry set NAME args` take repeatable `--arg VALUE`, and `entry set` replaces the whole list in the order given.
  The word after `--arg` is that flag's value, including a word that starts with a dash, and `--arg=VALUE` is the same value.
  `entry set NAME args` with no `--arg` is a usage error that names `--arg` and `entry unset NAME args`.
  `--arg` on any other key is a usage error.
  A positional value for `args` is refused, and the error shows the `--arg` form.
  `entry unset NAME args` removes the list.
- `seat_dir`: an optional string.
  Command generation requires it when the kind's `launch` template uses `{seat_dir}`, and the error names that key.

Any other key, including `home`, is a configuration error.
Panes, tabs, session ids, status, and current tasks are never stored.
Home and inbox come from [Resolving Paths](#resolving-paths).
`{home}` in a launch template is that home directory, which is also the working directory the agent starts in.
Launch and relaunch create that directory, including missing parents, before opening a tab there or sending `cd`.
The directory must be inside the configured agent root, and any other path is an error that names it.
The agent root is resolved the same way as the home, so an existing directory whose name differs only in case is the one that is used.

## Schema File

`skills/agent-fleet/references/fleet-config.schema.json` is a JSON Schema, draft 2020-12, for the whole `fleet-config.yaml`, including `agents` (R-FLEET-127).
Every tool that reads the file validates against it first.
An editor may use the same file to check the YAML while it is edited.
The schema fixes the required keys, the types, the 300-character limit on `purpose`, and the closed sets of keys, and it refuses unknown keys.
It uses only keywords the repository's schema validator accepts, the same limit as `skills/agent-fleet/references/agent-kinds.schema.json`.
This document states no character class for agent names, so the schema adds none.
Names that differ only in case are rejected in code, because a schema cannot compare two keys.

The kinds schema gains `session_args`, `setting_args`, and `launch`, and it refuses `relaunch_command`.
Rules that need another file, or a comparison between keys, stay in code: names that differ only in case, whether `kind`, `lead`, and `backend` exist, and whether the kind has a template for each value the entry sets.
`fleet_agents.py entry validate` runs the schema and those checks and names the key and the rule for each error.

## Generated Commands

The tool generates every launch and relaunch command from the agent's entry, its kind, and the live herdr listing (R-FLEET-130).
Nobody writes or stores that command.
`relaunch_command` is removed from `skills/agent-fleet/references/agent-kinds.yaml` and refused by the kinds schema (R-FLEET-013).

Most kinds share one form:

```text
herdr agent start <name> --pane <pane> --kind <kind> -- <session_args> <setting_args> <args>
```

`<name>` is the lowercase herdr name.
The kind holds only what differs, as argument templates.
`session_args` are the arguments that resume a session, and they are left out for a fresh start.
`setting_args` maps each supported setting, `model`, then `effort`, then `backend`, to the arguments for that setting.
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
Grok's help lists `--model` and `--reasoning-effort`, and grok stays dry-run only while `verified` is false.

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

- `agent launch NAME [PANE]` starts a listed agent that is not running.
- `agent relaunch NAME [--fresh] [--session ID]` exits the agent and starts it again in the same pane, resuming its session by default.
- `agent stop NAME` exits the agent and leaves its tab open.
- `agent check` reports differences between the map and what is running.

`entry` commands:

- `entry list [--lead NAME]` and `entry show NAME` print the entries, each with its resolved home and inbox.
- `entry add NAME --purpose TEXT --kind KIND [--model M] [--effort E] [--backend B] [--lead NAME] [--seat-dir PATH] [--arg VALUE ...]` adds an entry.
- `entry set NAME KEY VALUE` sets one string-valued key, `entry set NAME args --arg VALUE [--arg VALUE ...]` replaces the args list, and `entry unset NAME KEY` removes a key.
- `entry remove NAME` deletes the entry only.
  The agent, its home, and its inbox stay.
- `entry validate` runs the checks in [Schema File](#schema-file).

`entry add` refuses a name that exists and names `entry set`.
The other entry commands that name one agent refuse an unknown name and list the known ones.
Each change is validated before an atomic write, so an invalid change leaves the file as it was, and comments and keys the change does not touch are kept (R-FLEET-136).
`entry set` of `args` replaces that list and does not append to it.

`--dry-run` on launch, relaunch, or stop prints the generated commands and the checks' results, and changes nothing (R-FLEET-133).
A kind with `verified: false` gets that dry-run output only.

`agent launch` proceeds in this order:

1. Refuse when the agent is already running.
2. Use PANE when it is given, and that pane must be at a shell prompt.
   Otherwise use the agent's existing tab, or else a new tab named after the agent.
3. Read the kind's trust step before starting.
   A `trusted_workspaces` kind is refused when its home is not listed in the kind's record, and the `Error:` names the home, the record, and the step.
   The tool reads that record and never writes it.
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
  That echo is the command this tool ran, quoted the same way as the start, matched as a whole line, after a leading `$` prompt is stripped.
  The fresh echo omits the session arguments, and the resume echo includes them.
The last line that equals either echo is the anchor, including when that line is also a quit line.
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
Outside a pane, they pass `--external-caller` and `--from-role fleet-agents`, because the daemon's fleet-monitor sweep would drop a message saved under that role.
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
An agent's configured lead, the coordinator, or the operator may launch, relaunch, and stop it.
Only the coordinator or the operator may do so for a lead.
The tool refuses any other caller, and it refuses an agent acting on itself.
The same way the budget grant check does, this guards against mistakes and is not a security boundary.

`agent check` reports each difference with the command that settles it (R-FLEET-132):

- `unlisted`: an agent whose working directory is an agent home of this fleet and that has no entry.
- `not_running`: an entry with no live agent.
  This is information and not a fault, since some agents run only on demand.
- `wrong_kind`: the live kind differs from the entry.
- `wrong_home`: the live working directory is not the agent's home.

Herdr does not report a model or an effort, so the check lists both as `unverified` and never claims they match.
It exits 3 when it finds `unlisted`, `wrong_kind`, or `wrong_home`, and 0 otherwise.

## Backend Source

An agent's entry is the only place that says which backend it uses, and the backend registry's `type` says whether that backend is `local` or `cloud` (R-FLEET-052, [Backend Capacity](backend-capacity.md)).
An agent counts as local only when `backend` names a readable `local` registry entry, as decided by `backends.local_backend`.
Every other agent (a `cloud` entry, a missing entry, an unreadable registry, no `backend`, or no entry) counts as cloud, so a missing entry or unreadable registry can only block local notional work.
An agent with no `backend` is counted as `unassigned`.
The fleet policy does not hold `seats.local`.
The policy schema refuses that key.
There is no fallback, no conversion from the old list, and no `local` subcommand.

These readers use the entries (R-FLEET-137):

- The daemon's backend section, its lane counts, and its over-limit mark.
- The notional work gate, which looks up the named agent's entry.
- The backend registry check (`fleet_backends.py validate`), which reports an entry whose backend is not in the registry.
- The cross-fleet capacity view (`fleet_backends.py usage`).

The daemon finds each lead's entries through that lead's `work_area` in the policy, matches them to the live listing by lowercase herdr name, and rereads the file when it changes.
When the file is missing or invalid, the daemon counts that work area's agents as cloud and names the error in the next wake.
Nothing about the match is stored in fleet state.

## Who Changes an Entry

The operator and the fleet's leads change entries through the tool.
The operator may also edit the file directly (R-FLEET-020, R-FLEET-138).
The tool appends each change to the fleet event log with the old and new values.
An entry grants nothing.
Choosing a model, an effort, or a backend stays subject to the existing budget, allocation, and lane rules.
When a lead moves an agent to another model for longer than the current task, it updates the entry in the same step, so the next relaunch keeps the choice.

The `agent-fleet` skill tells a lead to launch, relaunch, and stop with `fleet_agents.py agent`, and to run `agent check` at kickoff (R-FLEET-139).
That replaces the instruction to edit a relaunch command by hand for a fresh start.
The ban on roster files stays, and it says that `agents` holds intended setup only.

## Verification

These tests cover this contract.
Unit tests cover each schema rule and cross-check, every create, read, update, and delete command, a refused change that leaves the file untouched, name case, launch, relaunch, and stop for every kind against real herdr in a throwaway named session with inert agent programs, each refused check, a failure at each step, the caller check, each `check` result, and the event log entry.
Use the installed herdr, or run herdr in a container when Podman or Docker is available.
When the local test image is absent, build it locally from [herdr.Containerfile](../../.ci_scripts/herdr.Containerfile); never publish the image.
Skip when herdr and a container engine are unavailable, or when the local image build fails.
Print the reason to standard error once per skipped test class, including in the default test runner output.
With `FLEET_REQUIRE_REAL_HERDR=1`, fail instead of skipping when the dependency is unavailable.
Keep a fake only for a failure the real dependency cannot produce, and state the reason at that use.

The lane count, over-limit, and notional gate tests run from agent entries, and a policy holding `seats.local` is refused.
A live run on scratch agents launches, resumes, starts fresh, and stops each verified kind, and confirms that each shipped template applies the model and effort on a resume and on a fresh start.
Grok is included only as a dry run.
Codex effort, and agy and xorc setting flags, are not given templates until that live check records them.

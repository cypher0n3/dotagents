# Fleet Setup Check

## Overview

The setup check reports local fleet setup and the safe fixes it made; its output drives one setup session with the user.
It covers fleets with or without a meta repository, including names, roles, and the optional envoy.
The captain, quartermaster, and admiral follow [Armada](armada.md).
The check uses the shared fleet reader, check_report, and cli_tolerance rather than duplicating them.

Requirements: [Fleet Setup Check Requirements](fleet-setup-check-requirements.md).

## The Script

Traces To: R-SETUP-001, R-SETUP-004

The script is `skills/agent-fleet/scripts/fleet_setup_check.py`, a thin entry point over a library package in `agent_fleet_lib/`, and it needs only the Python standard library and `skills/_lib`.

```text
fleet_setup_check.py [--config PATH] [--fleet NAME] [--dry-run]
```

- The command line is read with `cli_tolerance`, so the usual forgiving forms work, and a usage error prints a corrected example.
- The work root is `AGENT_WORK_ROOT` when set, else the nearest folder at or above the current directory that holds `agents/`.
- The fleet configuration is the file `--config` or `AGENT_FLEET_CONFIG` names, else the per-user file under `${XDG_CONFIG_HOME:-~/.config}/agent-fleet/`, else the tracked file under the work root's `agents/`, as [Discovery and Precedence](fleet-config.md#discovery-and-precedence) defines; the per-user file wins whole.
  A `fleets.yaml` holds one configuration per fleet under its `fleets` map, and `--fleet`, else `FLEET_MONITOR_FLEET`, picks the entry; a file with one entry needs no name.
- The shared reader `fleet_config` resolves layout and configuration discovery; the check adds the setup-specific checks defined here.
- `--dry-run` creates nothing and reports each safe fix as a would-create Note.
- `--all`, or `--full`, lists every item, not only the problems.
- It runs every check and keeps going after a failure, collecting findings with the `check_report` library.

Exit status:

- `0`: every item is present and right.
- `3`: one or more setup steps remain.
- `1`: the check itself failed, such as a configuration file that cannot be read or parsed as YAML, or no work root and no way to find one.
- `2`: usage error.

## The Report

Traces To: R-SETUP-001, R-SETUP-003, R-SETUP-004

The output is YAML on standard output, then the error block of `check_report`:

```yaml
fleet: example
work_root: /work/example
items:
  - area: envoy
    id: envoy-agent
    status: missing
    detail: no agent named Envoy in the agents map
    step:
      why: >-
        An envoy gives the user one clean thread to direct the fleet.
      question: Do you want an envoy agent?
      options:
        A: Yes, add an envoy (recommended)
        B: No, not now
fine:
  present: 24
  info: 2
notes:
  - "Note: created agents/+builders/builder2/_inbox/"
  - "Note: created agents/+builders/builder2/_inbox/read/"
  - "Note: created agents/+builders/builder2/_inbox/.gitignore"
```

- `items` lists every `missing` or `wrong` check first, then, only with `--all` (or `--full`), every other check, each group in a fixed order by area, each item with `area`, `id`, `status` (`present`, `missing`, `wrong`, or `info`), and `detail`.
  `fine` counts the `present` and `info` items by status, as [Agent-Friendly Output](cli-tolerance.md#agent-friendly-output) describes.
  An `info` item reports something that is not an error, such as an ephemeral seat or a check that was skipped with its reason.
- An item that is `missing` or `wrong` and needs the user carries a `step` with `why`, a `question`, lettered `options`, and the recommended option marked.
  The script suggests the question, and the agent still asks it and never assumes the answer.
- A role step lists every merged role and its purpose, without truncating the catalog, and carries `name_question` and `suggested_name` for the next name question.
  The `name_question` says the name is the operator's choice and `suggested_name` only a default.
  Lettered options continue with `AA` after `Z` when needed.
- `notes` lists each safe fix made, or, with `--dry-run`, each fix that would be made.
  Name repairs replace each `@` in agent and fleet names with `_`, update agent references, and report old and new names; a collision refuses the whole write.
- After the YAML, the error block has one `error: [<area>] <id>: <detail>` line for each `missing` or `wrong` item, and the last line is the summary of [Reporting Every Error](../../skills/agent-fleet/references/check-report-usage.md).
  The summary counts one error per item, so `tail -n <lines + 1>` shows the findings without the YAML.

## Areas

Traces To: R-SETUP-002, R-SETUP-007, R-SETUP-008, R-SETUP-011, R-SETUP-012, R-ROLE-023, R-ROLE-026, R-ROLE-027

Each area uses the tools' own validators; only the documented automatic registration and path repairs write to disk.
The areas are checked in this order:

1. `herdr`: the `herdr` command is installed, and `herdr agent list` answers within the fixed 30 second limit of the fleet specification.
   Register detected persistent agents in the selected configuration through [Detected Agents](fleet-config.md#detected-agents), preserving workspace scope and the ephemeral exclusion.
   Dry runs report proposed additions without writing.
2. `agent-clis`: for each agent in the `agents` map, the command its kind starts with, from the merged agent kinds, is on the path: the kind's `command` value when it has one, else the kind's name.
3. `names`: the `agents` map has a captain and, when the user wants one, an envoy, each found by its `role` key, else by its default name: `captain` for the captain, matched without regard to case, and `Envoy` for the envoy.
   With no captain, an entry with `role: admiral` acts as captain, as [Armada](armada.md) allows, and the item names the admiral as acting captain; with neither, the item is `missing` and names both a captain and an admiral acting as captain.
   When the fleet has a valid policy, one item per policy captain compares its name with the agents map, as [Policy Captains](#policy-captains) defines.
   A detected entry with `lifetime: persistent` but no `role` is missing its role; ask which role it should have.
   Every other configured agent also needs one role, except the legacy captain and envoy name fallback.
   An entry with a `role` that is not in the merged role list of [Fleet Roles](fleet-roles.md) is `wrong`.
   When the map has no entries for the captain or the envoy, or the user has not yet chosen names, the step asks what to name each agent, as The Setup Flow describes.
   The `relays` item is `missing` while the configuration has no `relays` key, as [Trusted Relays and Routine Work](fleet-roles.md#trusted-relays-and-routine-work) defines.
4. `config`: which fleet configuration files exist and which one is used: the per-user `fleet-config.yaml` and `fleets.yaml` under `${XDG_CONFIG_HOME:-~/.config}/agent-fleet/`, and the tracked `agents/fleet-config.yaml` and `agents/fleets.yaml`, as [Fleet Configuration and Agent File Layout](fleet-config.md#discovery-and-precedence) defines.
   It is `wrong` when the file fails its schema, names another fleet, when the work root tracks both `agents/fleet-config.yaml` and `agents/fleets.yaml`, when both a tracked and a per-user file exist (the tracked one is ignored, and the item says so), or when a `fleet-config.yaml` sits at an old place, the work root itself or `agent_files/`, which nothing reads.
   It is `missing` when none exists, with a step that asks where the file should live: per-user (recommended), or tracked under `agents/`.
5. `work-root`: the work root holds `agents/` and `agents/_data/`, and `agents/.gitignore`, which covers every folder below it, holds every entry of the standard template `skills/agent-fleet/assets/gitignore` (the `*.lock` and `*.lock.break` lock files, the `_inbox/` folders, and `tmp/`); a missing file or entry is appended as a safe fix with an `added` note (`would add` and a `missing` item on a dry run), existing lines stay unchanged, and an unreadable or unwritable file is `wrong`.
6. `agent-homes`: each agent has its folder, `agents/<name>/`, or `agents/+<lane>/<name>/` for a peer, as [Peer Agents in Lanes](fleet-config.md#agent-folders-and-lanes) defines; its own `AGENTS.md` is optional.
   It is `wrong` when a `lane` key does not match the folder, when a folder under `agents/` or a lane folder has no `agents` map entry, when a lane name equals an agent name, or when the peers of one lane name different captains.
7. `inboxes`: complete known agents' homes and inbox contents through [Missing Inboxes](fleet-config.md#missing-inboxes) before reporting the home checks.
   The shared reader creates missing homes too and reports each created path once; unknown names receive no paths.
   Refresh layout discovery after repairs so repaired homes are reported present.
   In dry runs, retain the missing findings and print each would-create Note without writing.
   Agent names and `lane` values that are not safe names (`[a-z][a-z0-9_-]{0,31}` in any case) are a `wrong` item of the `config` area, and those entries are left out of every other area, so no path is built from them.
8. `task-board`: `agents/_data/todos.yaml` exists and parses as a task file; for a [standalone captain](fleet-roles.md#standalone-captain) a missing board is `info`.
9. `decision-log`: `agents/_data/decisions.yaml` exists and passes the decision-log skill's validation, when that skill is installed; without it the item is `info`.
10. `work-log`: the work log root, `agents/_data/worklog/`, and its root file `work-log.yaml` with a known IANA time zone, as [Time Zone](fleet-setup-check.md#work-log-root-repair) defines.
   A root that does not exist yet is `present`, since the first entry creates it.
   A root with no day files yet is `present`, since the first entry creates them.
   A root with day files and no root file is `wrong`, with a step that points to the repair of [Root File Repair](fleet-setup-check.md#work-log-root-repair).
11. `daemon`: the fleet monitor unit for this fleet, `fleet-monitor@<fleet>.service` under systemd or the matching launchd job from the skill's templates, is installed, enabled, and running, found with read-only `systemctl --user` or `launchctl` calls.
    A missing unit is a step that names the template and the setup guide, because no tool installs or enables a job.
    With `setup.fleet_monitor: declined` in the configuration, the item is `present` as declined, and neither the unit nor `boot-order` is looked up until the user removes the setting; the step offers that answer.
    For a standalone captain, a unit that is not installed, enabled, or running is `info`, since only a task force needs it.
    A second item, `boot-order`, runs the read-only `systemd-analyze --user verify default.target fleet-monitor@<fleet>.service` and is `wrong` when its output reports an ordering cycle, naming the units in the cycle and the fix in [Boot Order](../../skills/agent-fleet/references/fleet-monitor-setup.md#boot-order); it is `present` when no cycle is reported, and `info`, not applicable, on any system other than Linux or when `systemd-analyze` is not on the path.
12. `skills-sync`: the operator's recorded answer for keeping the skills checkout current, as [Skills Sync](#skills-sync) defines, or a standalone captain's default answer.
13. `meta`: only when the configuration has a `meta` block or the work root holds a meta repository (a `.gitmodules` file), the script runs `fleet_meta.py check` and lists each of its findings as an item of this area, with the same ids; it does not repeat any of that check's logic, and a missing inbox the meta check creates is reported once.
    The call is in process and skips the meta check's inbox step, because the `inboxes` area already creates the inboxes, as [Meta Repository Needs](meta-repos.md#meta-repository-needs) says.
14. `envoy`: the agents map has an entry with `role: envoy`, or, in a map with no `role` keys, an agent named `Envoy`.
    A fleet with none gets a step that asks whether the user wants one, with the reasons of [Why an Envoy](fleet-setup-check.md#the-report), unless the configuration holds `setup.envoy: declined`; for a standalone captain it is `info`.

The `herdr` area first registers detected persistent agents through [Detected Agents](fleet-config.md#detected-agents), preserving workspace scope and the ephemeral exclusion.
The `herdr` and `agent-homes` areas then list remaining unregistered live seats as informational items with pane, workspace, and fleet; identify an excluded ephemeral seat as ephemeral and a persistent seat awaiting configuration as unconfigured persistent.
These informational items write no seat record and are not errors.

### Seat Scope

Traces To: R-SETUP-003, R-SETUP-010

The fleet's workspaces are the workspace that registration resolves, plus the `worker_workspace_id` of each [policy](armada.md) captain whose `work_area` is the work root.
With no configuration file there is no registration and so no resolved workspace; an unreadable or absent policy adds no captain workspace.

- With at least one fleet workspace, list only the seats in those workspaces, each naming the fleet.
  Add one `info` item, `other-workspaces` in the `herdr` area, when unregistered seats live elsewhere: `N seats in other workspaces (w3, w4) are not this fleet's`.
- With none, list every seat with `fleet unresolved` instead of the fleet name, sorted by workspace, and add a `missing` item, `fleet-workspace` in the `herdr` area, whose step asks which workspace is this fleet's, with one option per workspace naming its seats and a last option for none of them.
  The answer is acted on by labelling that workspace with the fleet name, which the next run resolves.
Decision 10 of [Fleet Roles](fleet-roles.md#decisions) is superseded by the owner's auto-add rule; absence from the map alone does not make an agent ephemeral.

### Policy Captains

Traces To: R-FLEET-222, R-FLEET-223, R-SETUP-007

`fleet_monitor_policy.py check` and the `names` area compare each policy captain's name, without regard to case, with the agents map of the fleet configuration for its `work_area`.
An admiral acting as captain is compared the same way.
For a captain whose `work_area` is this work root, the setup check uses the map it already selected.
The setup check's item is `policy-captains.<N>.name`, or `policy-admiral.name` for an acting captain.

- A name with an entry passes, the default name `captain` included.
- A name with no entry in a map that has entries is an error: exit 1 in `check`, and `wrong` in the setup check.
  It names the work area and the fix, `fleet_monitor_policy.py --fleet <fleet> set captains.<N>.name <seat>`, or `set admiral.name <seat>` for an acting captain.
  `<seat>` is the map's own captain when it has one, and the error says when the name is a seeded placeholder (`captain`, `captain2`, and so on).
- With no agents map, a placeholder name is a `Warning:` line in `check` and `info` in the setup check, and any other name passes.
- A configuration that cannot be read is also a `Warning:` line in `check` and `info` in the setup check.

The comparison is never part of the validation that `set`, the daemon, and other readers share, so a policy can be written before the map exists.

The acting-captain settings are `work_area`, `workspace_id`, and `worker_workspace_id` under `admiral`.
With no captains, the policy is validated by how many of them the admiral has:

- All three: the admiral acts as captain.
- None: the policy is valid and has no captain to wake, and `check` prints a `Note:` line that says so.
  Sending an [agent note](fleet-notifications.md#agent-notes) is refused, since each note is recorded in a captain's fleet log, and a skills sync notice for the admiral becomes a `Warning:` line.
- Some: validation refuses the policy and names the missing ones.

With neither a captain nor an admiral, validation refuses the policy unless it is [budget-only](fleet-budget.md#budget-only-policies).

## Work Log Root Repair

Traces To: R-SETUP-002, R-SETUP-003

The check validates the root file's IANA time zone and reports a repair question rather than guessing a zone or rewriting history.
When applying the user's repair answer, preserve a copy first under [Tool-Maintained File Repair](file-repair.md).
Recover a missing or unparsable root from the newest day file by name that supplies a valid `meta.timezone`, write the root with that zone and the current time as `created`, and print `Note: recreated <root>/work-log.yaml with timezone <zone> from <day file>`.
When no day file supplies a valid zone, ask for the time zone; an installed work-log tool reports its `timezone` command and changes nothing.
An existing root with an unknown IANA zone is an error and is never repaired by guessing.

## Skills Sync

Traces To: R-SETUP-008, R-SETUP-009

The skills checkout is the dotagents clone that holds the running `agent-fleet` skill, such as `~/.agents`: the folder four levels above `agent_fleet_lib/skills_sync.py`, found from the script's own resolved path.
Its target is the first of these that applies:

1. When the local git config key `dotagents.privateFork.remote` is set, as [Private Forks](private-forks.md#configuration) defines, the target is that remote's `dotagents.privateFork.branch`, default `priv`.
2. When the checked-out branch is not `main` and has an upstream on a remote, from its `branch.<name>.remote` and `branch.<name>.merge` config, the target is that upstream.
   `pull` and `behind` print a `Note:` line on standard error that names the upstream and the commands that make it explicit: `git config dotagents.privateFork.remote <remote>` and `git config dotagents.privateFork.branch <branch>`, or `just private-fork-setup <private-remote-url>`.
3. Otherwise the target is `origin/main`.
   When another branch or a detached HEAD is checked out, `behind` prints a `Warning:` line on standard error that the count compares with `origin/main`, not with what the checkout follows.

The setup step asks how to keep the checkout current and offers three answers:

- A, `scheduled` (recommended): a daily fast-forward pull at a time the operator chooses, run by a launchd agent on macOS or a systemd user timer on Linux.
- B, `kickoff`: a pull at each captain kickoff.
- C, `manual`: the operator pulls by hand.

The answer is recorded in the selected fleet configuration as `setup.skills_sync: scheduled | kickoff | manual`, and a scheduled answer also records `setup.skills_sync_at: "HH:MM"`, a 24-hour local time.
The `skills-sync` item is `missing`, with that step, when no answer is recorded and the fleet has seats; it is `wrong` when the value is not one of the three or a scheduled answer has no valid time.
For a scheduled answer on macOS or Linux, the item is `missing` until the scheduler file exists, with a step that names the install command; the check only looks for the file and starts nothing.
On any other system a scheduled answer is an `info` item that says to schedule `skills_sync.py pull` by hand.
While no answer is recorded, or a scheduled answer's file does not exist, the item also lists hand-made sync jobs, so installing does not add a second sync.
A hand-made sync job is a systemd user timer under `${XDG_CONFIG_HOME:-~/.config}/systemd/user/` on Linux, or a launchd agent plist under `~/Library/LaunchAgents/` on macOS, whose file name contains `dotagents` and does not start with the `dotagents-skills-sync-` or `com.dotagents.skills-sync.` names that `install` writes.
With hand-made jobs listed, a scheduled answer's step asks whether to replace them: stop and remove them by hand, then run the install command.
A checkout that is not a git clone is an `info` item, since there is nothing to pull.

### The Command

`skills/agent-fleet/scripts/skills_sync.py` does the work, with the Python standard library only:

```text
skills_sync.py pull [--install]
skills_sync.py behind
skills_sync.py install [--at HH:MM] [--dry-run]
skills_sync.py uninstall [--dry-run]
```

- `pull` fetches the target branch and fast-forwards the checkout to it with `git merge --ff-only`.
  It never commits, resets, stashes, or discards anything, and git keeps uncommitted changes to files the pull does not update.
  When it cannot fast-forward it changes nothing, prints one `Error:` line that names the cause and the remedy, and exits 1: the checkout is on another branch or detached (switch to the target branch; under the `origin/main` fallback the remedy also names the private fork setting and giving the branch an upstream), it has local commits the target lacks (push or move them to a branch, then reset to the target), or git refused for local changes to files the pull updates (commit or discard them).
- `pull --install` is the scheduled run: it first refuses, changing nothing, a checkout that `git status --porcelain` shows with local changes, tracked or untracked (commit or discard them, then run again), or that is not on the target's branch, as `pull` refuses it.
  Then it pulls, and after a successful pull, whether or not it moved, it runs the checkout's own `scripts/install.sh` with `bash`, the script `just install` runs, so the job does not need `just` on its `PATH`.
  The install's output goes to the job's standard output and error, so the job's log holds it.
  A refused or failed pull skips the install; an install that exits non-zero, or does not finish within 10 minutes, prints an `Error:` line that names `scripts/install.sh` and its exit status; either way the run exits 1.
  When the pull moved `HEAD` and the install succeeded, the run writes one [agent mail](agent-mail.md) message from `skills-sync`, subject `Skills checkout updated`, to the admiral and to every captain of each fleet with a crew configured on the host, each lead once.
  The message names the `<old>..<new>` range, lists the one-line commit subjects and the skills (`skills/<name>`) and `docs/` files touched, each capped by the agent-friendly output helper with a pointer to `git log`, and asks the reader to review the updates and tell its fleet what matters.
  A captain's message goes through its own work area's fleet configuration, and the admiral's through the first captain's, as other admiral notices do; the fleet monitor wakes a lead on inbox delivery.
  When nothing moved, no message is sent.
  A failed run, whether refused, a failed pull, or a failed install, writes one message with subject `Skills checkout sync failed` and the `Error:` reason to the admiral only.
  A fleet whose policy cannot be read, or a lead that cannot be reached, is a `Warning:` line in the job's log and the rest are still notified; no lead to notify is a `Note:` line; neither changes the exit status.
- A captain's kickoff under the `kickoff` answer runs the same sync, in the same code, as `pull --install`, with these differences: it reruns the install only when the pull moved `HEAD`, so a pull that moved nothing installs nothing and sends nothing; the install's standard output goes to kickoff's standard error, so kickoff's YAML stays clean; and its messages call it the kickoff sync.
  A refusal or failure is shown under `pull` as `not pulled:` with the reason and a `Note:` line, the admiral gets the same failure notice, and kickoff goes on.
- `behind` prints how many commits the checkout is behind the last fetched target, naming the target ref, without fetching.
- `install` follows the [Local Runner](private-forks.md#scheduling) scheduling of the private fork sync: it renders the scheduler files from the skill's `references/skills-sync/` templates (`plist.tmpl`, or `service.tmpl` and `timer.tmpl`), and starts them, and it runs only when the operator runs it.
  macOS gets `~/Library/LaunchAgents/com.dotagents.skills-sync.<id>.plist`, loaded with `launchctl bootstrap gui/<uid>`, logging to `~/Library/Logs/dotagents-skills-sync.<id>.log`.
  Linux gets `dotagents-skills-sync-<id>.service` and `.timer` under `${XDG_CONFIG_HOME:-~/.config}/systemd/user/`, with `Persistent=true`, enabled with `systemctl --user enable --now`.
  `<id>` is the first 12 hex digits of the SHA-1 of the checkout's absolute path.
  The job runs `skills_sync.py pull --install` with the Python interpreter and the `PATH` of the shell that installed it, daily at `--at`; a time that is not a 24-hour `HH:MM` fails before anything is written.
  Without `--at`, the time is the standalone captain's default from [Fleet Roles](fleet-roles.md): 30 minutes after the daily private fork sync, else `05:00`.
  `install` replaces its own files, and any other system fails with a message to schedule `skills_sync.py pull` by hand.
- `uninstall` stops the job and removes only the files `install` writes.
- `--dry-run` prints what `install` or `uninstall` would write or remove and changes nothing.

### At Kickoff

Under every answer, kickoff prints a `skills_checkout` section with the checkout path, the target, the recorded answer, and how many commits the checkout is behind the target as last fetched; kickoff fetches only for the `kickoff` answer.
For the `kickoff` answer, the captain's kickoff runs `pull` first; another agent's kickoff does not pull.
A pull that cannot fast-forward prints a `Note:` line with the remedy and kickoff goes on; it does not change kickoff's exit status.
The target's `Note:` or `Warning:` line, when there is one, is printed with kickoff's other notes.
A behind count that cannot be read, such as a target never fetched, shows the reason in place of the count.

## The Setup Flow

Traces To: R-SETUP-005, R-SETUP-006, R-SETUP-007

The flow is the one place that says how first-time setup runs, and it applies to a fleet with or without a meta repository.
It is run by the captain or by the agent the user asks, with the `grill-me` skill:

1. Run the check.
   When it exits `0`, setup is done, and the agent says so briefly.
2. Otherwise explain, in a few plain sentences, what the setup is, why the fleet needs it, and what the check found, before asking anything.
3. Ask the `step` questions one at a time, in the order of the report, naming first, each with lettered options, a recommendation, and room for another answer.
   Never assume an answer.
   Skip the later questions that an earlier answer settles, for example the meta questions when the user says the project has no meta repository.
4. When all answers are in, set the system up from them: write the configuration and instruction files, from the examples where they apply, and create the missing folders, showing what changes before writing over anything that exists.
   Record each answer in the selected configuration.
5. Rerun the check, and repeat from step 3 for what remains, until it exits `0`.
   When the same item stays missing or wrong after two reruns, stop and ask the user, and record a decision-log card if no user is present.

The meta repository, envoy, and configuration home questions are the `step` questions of the `meta`, `envoy`, and `config` areas.
The meta area delegates to its tool when installed, and an envoy gives the operator one clean thread for fleet direction.
This flow asks those questions; there is no separate onboarding sequence.

The `names` step asks each agent's name and role together, as [Fleet Roles](fleet-roles.md#setup) says, one question at a time, with a suggested default: the captain (default `captain`), the envoy (default `Envoy`), and each worker lane, such as `Builder` for the workers and `Reviewer` for the reviewer.
Before the first name question it says, in plain friendly words, that unique names make it easier to tell the agents apart, and are colorful and make working with them more fun.
It suggests a name only as a default, never chooses one for the user, and accepts the default on request.
A lane of peers follows [Agent Folders and Lanes](fleet-config.md#agent-folders-and-lanes): ask for the lane and each peer's own free name, without deriving numbered names; each peer gets its own `agents` entry with `lane` set.
The answers are written as the `agents` map keys, with `role` set on the captain and the envoy, so the later steps find them by role.
Names are asked before the questions that use them, so the envoy question and the configuration home question refer to the names the user chose.

## Where It is Called

Traces To: R-SETUP-005

The skill's kickoff wording says to run `fleet_setup_check.py` the first time an agent uses the skill in a work area, and to follow the setup flow when it does not exit `0`.
The kickoff script itself is unchanged and runs after setup is clean.
The Fleet Setup guide points to this flow instead of keeping its own manual steps.

## Integration Points

Traces To: R-SETUP-005, R-SETUP-006, R-SETUP-007

The integration homes are:

- [Fleet Configuration](fleet-config.md#configuration-schema), its schema, and its shared reader.
- [Fleet Roles](fleet-roles.md#project-roles) for the merged role list and legacy name fallback.
- [Agent Fleet skill](../../skills/agent-fleet/SKILL.md#kickoff) and [setup guide](../../skills/agent-fleet/references/fleet-setup.md) for first use.
- The meta repository and envoy onboarding references use [The Setup Flow](#the-setup-flow).

## Decisions

Traces To: R-SETUP-005, R-SETUP-006, R-SETUP-007

1. How the check finds the envoy and the captain.
   Answered by the owner: an optional `role` key on an `agents` map entry, such as `role: envoy` and `role: captain`; a map without `role` keys falls back to the default names `Envoy` and `captain`.
2. Whether a declined envoy is remembered.
   Answered by the owner: yes, as `setup.envoy: declined` in the fleet configuration, and later checks do not ask again until the user removes it.
3. Whether the check may start the fleet monitor unit for the user.
   Answered by the owner: no; the check only reports, and the agent shows the commands.
4. Whether other roles get a `role` value.
   Answered by the owner: yes; the roles are the shipped list of [Fleet Roles](fleet-roles.md#the-role-list), and a fleet may add its own.

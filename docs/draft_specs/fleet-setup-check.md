# Fleet Setup Check

## Status and Scope

Draft.
The check script is implemented, including the shared fleet reader, known-agent path completion, and detected-agent registration; the setup flow and the `meta` area's call to `fleet_meta.py` remain proposals.
This proposal defines a setup check with the automatic changes described below, and one setup flow that an agent runs with the user, driven by the check's output.
It collects the setup rules of the related specifications and drafts into one mechanism: [Meta Repositories](meta-repos.md) (setup flow and `fleet_meta.py check`), [Envoy Agents](envoy-agents.md) (the onboarding question), [Fleet Configuration and Agent File Layout](../specs/fleet-config.md) (lanes, inboxes, and file placement), and [Work Log](work-log.md) (root and time zone).
It reuses [Reporting Every Error](meta-repos.md#reporting-every-error) for the summary line and `cli_tolerance` for input, and it adds no second setup flow.

In this draft, the captain is the role the shipped specs call the lead, and the quartermaster and the admiral take over the shipped coordinator's duties; see [Armada](armada.md).

Requirement IDs in this draft carry `DRAFT` (`R-SETUP-DRAFT-NNN`) and are not allocated.
On promotion they receive real IDs in the requirements document.

## Requirements

These requirements say what the setup check and the setup flow must do.

### R-SETUP-DRAFT-001: Read-Only Check

The system SHALL provide a setup check that reports, as YAML, what is present, missing, or wrong in the local system's fleet setup.
It SHALL change nothing, except the safe automatic fixes that other requirements allow, each reported with a note.

### R-SETUP-DRAFT-002: Full Coverage

The check SHALL cover herdr, the agent command line tools, the agent names and roles, the fleet configuration and where it lives, the work root layout, agent homes and instruction files, inboxes, the task board, the decision log, the work log root and its time zone, the fleet monitor daemon and its units, the meta repository when there is one, and the envoy.

### R-SETUP-DRAFT-003: Setup Steps

Everything the check finds missing or wrong, and cannot fix safely, SHALL be listed as a setup step with what it is, why it matters, and a suggested question with lettered options and a recommendation.

### R-SETUP-DRAFT-004: Error Summary

The check SHALL end its output with the summary line of Reporting Every Error, SHALL gather every finding before reporting, and SHALL exit nonzero while any finding remains.

### R-SETUP-DRAFT-005: Check Drives the Setup Session

An agent using the skill SHALL run the check during its first kickoff, and, when findings remain, SHALL explain the setup to the user and ask one question at a time with lettered options and a recommendation, then set the system up from the answers, and rerun the check until it is clean.

### R-SETUP-DRAFT-006: One Setup Flow

First-time setup of a fleet, including the meta repository questions and the envoy question, SHALL be one flow, defined once.

### R-SETUP-DRAFT-007: Agent Names Are Asked

First-time setup SHALL ask the user what to name their agents and what role each has, including the captain and the envoy, one question at a time with a suggested default, and SHALL say in plain friendly words why unique names help.
Peers of a worker lane SHALL keep the lane folders of the peer agents proposal.

## Specification

This section says how the check and the flow work.

### The Script

Traces To: R-SETUP-DRAFT-001, R-SETUP-DRAFT-004

The script is `skills/agent-fleet/scripts/fleet_setup_check.py`, a thin entry point over a library package in `agent_fleet_lib/`, and it needs only the Python standard library and `skills/_lib`.

```text
fleet_setup_check.py [--config PATH] [--fleet NAME] [--dry-run]
```

- The command line is read with `cli_tolerance`, so the usual forgiving forms work, and a usage error prints a corrected example.
- The work root is `AGENT_WORK_ROOT` when set, else the nearest folder at or above the current directory that holds `agents/`.
- The fleet configuration is the file `--config` or `AGENT_FLEET_CONFIG` names, else the per-user file under `${XDG_CONFIG_HOME:-~/.config}/agent-fleet/`, else the tracked file under the work root's `agents/`, as [Discovery and Precedence](../specs/fleet-config.md#discovery-and-precedence) defines; the per-user file wins whole.
  A `fleets.yaml` holds one configuration per fleet under its `fleets` map, and `--fleet`, else `FLEET_MONITOR_FLEET`, picks the entry; a file with one entry needs no name.
- The shared reader `fleet_config` resolves layout and configuration discovery; the check keeps only the draft-specific setup checks until those contracts are promoted.
- `--dry-run` creates nothing and reports each safe fix as a would-create Note.
- It runs every check and keeps going after a failure, collecting findings with the `check_report` library.

Exit status:

- `0`: every item is present and right.
- `3`: one or more setup steps remain.
- `1`: the check itself failed, such as a configuration file that cannot be read or parsed as YAML, or no work root and no way to find one.
- `2`: usage error.

### The Report

Traces To: R-SETUP-DRAFT-001, R-SETUP-DRAFT-003, R-SETUP-DRAFT-004

The output is YAML on standard output, then the error block of `check_report`:

```yaml
fleet: example
work_root: /work/example
items:
  - area: herdr
    id: herdr-running
    status: present
    detail: herdr agent list answered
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
notes:
  - "Note: created agents/+builders/builder2/_inbox/"
  - "Note: created agents/+builders/builder2/_inbox/read/"
  - "Note: created agents/+builders/builder2/_inbox/.gitignore"
```

- `items` lists every check, in a fixed order by area, each with `area`, `id`, `status` (`present`, `missing`, `wrong`, or `info`), and `detail`.
  An `info` item reports something that is not an error, such as an ephemeral seat or a check that was skipped with its reason.
- An item that is `missing` or `wrong` and needs the user carries a `step` with `why`, a `question`, lettered `options`, and the recommended option marked.
  The script suggests the question, and the agent still asks it and never assumes the answer.
- `notes` lists each safe fix made, or, with `--dry-run`, each fix that would be made.
- After the YAML, the error block has one `error: [<area>] <id>: <detail>` line for each `missing` or `wrong` item, and the last line is the summary of [Reporting Every Error](meta-repos.md#reporting-every-error).
  The summary counts one error per item, so `tail -n <lines + 1>` shows the findings without the YAML.

### Areas

Traces To: R-SETUP-DRAFT-002

Each area uses the tools' own validators; only the documented automatic registration and path repairs write to disk.
The areas are checked in this order:

1. `herdr`: the `herdr` command is installed, and `herdr agent list` answers within the fixed 30 second limit of the fleet specification.
   Register detected persistent agents in the selected configuration through [Detected Agents](../specs/fleet-config.md#detected-agents), preserving workspace scope and the ephemeral exclusion.
   Dry runs report proposed additions without writing.
2. `agent-clis`: for each agent in the `agents` map, the command its kind starts with, from the merged agent kinds, is on the path: the kind's `command` value when it has one, else the kind's name.
3. `names`: the `agents` map has a captain and, when the user wants one, an envoy, each found by its `role` key, else by its default name: `captain` for the captain, matched without regard to case, and `Envoy` for the envoy.
   A detected entry with `lifetime: persistent` but no `role` is missing its role; ask which role it should have.
   An entry with a `role` that is not in the merged role list of [Fleet Roles](fleet-roles.md) is `wrong`.
   When the map has no entries for the captain or the envoy, or the user has not yet chosen names, the step asks what to name each agent, as The Setup Flow describes.
4. `config`: which fleet configuration files exist and which one is used: the per-user `fleet-config.yaml` and `fleets.yaml` under `${XDG_CONFIG_HOME:-~/.config}/agent-fleet/`, and the tracked `agents/fleet-config.yaml` and `agents/fleets.yaml`, as [Fleet Configuration and Agent File Layout](../specs/fleet-config.md#discovery-and-precedence) defines.
   It is `wrong` when the file fails its schema, names another fleet, when the work root tracks both `agents/fleet-config.yaml` and `agents/fleets.yaml`, when both a tracked and a per-user file exist (the tracked one is ignored, and the item says so), or when a `fleet-config.yaml` sits at an old place, the work root itself or `agent_files/`, which nothing reads.
   It is `missing` when none exists, with a step that asks where the file should live: per-user (recommended), or tracked under `agents/`.
5. `work-root`: the work root holds `agents/` and `agents/_data/`.
6. `agent-homes`: each agent has its folder, `agents/<name>/`, or `agents/+<lane>/<name>/` for a peer, as [Peer Agents in Lanes](../specs/fleet-config.md#agent-folders-and-lanes) defines; its own `AGENTS.md` is optional.
   It is `wrong` when a `lane` key does not match the folder, when a folder under `agents/` or a lane folder has no `agents` map entry, when a lane name equals an agent name, or when the peers of one lane name different captains.
7. `inboxes`: complete known agents' homes and inbox contents through [Missing Inboxes](../specs/fleet-config.md#missing-inboxes) before reporting the home checks.
   The shared reader creates missing homes too and reports each created path once; unknown names receive no paths.
   Refresh layout discovery after repairs so repaired homes are reported present.
   In dry runs, retain the missing findings and print each would-create Note without writing.
   Agent names and `lane` values that are not safe names (`[a-z][a-z0-9_-]{0,31}` in any case) are a `wrong` item of the `config` area, and those entries are left out of every other area, so no path is built from them.
8. `task-board`: `agents/_data/todos.yaml` exists and parses as a task file.
9. `decision-log`: `agents/_data/decisions.yaml` exists and passes the decision-log skill's validation, when that skill is installed; without it the item is `info`.
10. `work-log`: the work log root, `agents/_data/worklog/`, and its root file `work-log.yaml` with a known IANA time zone, as [Time Zone](work-log.md#time-zone) defines.
   A root that does not exist yet is `present`, since the first entry creates it.
   A root with no day files yet is `present`, since the first entry creates them.
   A root with day files and no root file is `wrong`, with a step that points to the repair of [Root File Repair](work-log.md#root-file-repair).
11. `daemon`: the fleet monitor unit for this fleet, `fleet-monitor@<fleet>.service` under systemd or the matching launchd job from the skill's templates, is installed, enabled, and running, found with read-only `systemctl --user` or `launchctl` calls.
    A missing unit is a step that names the template and the setup guide, because no tool installs or enables a job.
12. `meta`: only when the configuration has a `meta` block or the work root holds a meta repository (a `.gitmodules` file), the script runs `fleet_meta.py check` and lists each of its findings as an item of this area, with the same ids; it does not repeat any of that check's logic, and a missing inbox the meta check creates is reported once.
    Until `fleet_meta.py` exists, the area is one `info` item that says the meta checks were skipped.
13. `envoy`: the agents map has an entry with `role: envoy`, or, in a map with no `role` keys, an agent named `Envoy`.
    A fleet with none gets a step that asks whether the user wants one, with the reasons of [Why an Envoy](envoy-agents.md#why-an-envoy), unless the configuration holds `setup.envoy: declined`.

The `herdr` and `agent-homes` areas also list each live herdr agent that is not in the `agents` map as an informational item, an ephemeral seat with its pane, workspace, and fleet, as [Fleet Roles](fleet-roles.md#open-questions) Open Question 10 answers.
The item writes nothing and is not an error, so a mistyped persistent agent shows up.

### The Setup Flow

Traces To: R-SETUP-DRAFT-005, R-SETUP-DRAFT-006, R-SETUP-DRAFT-007

The flow is the one place that says how first-time setup runs, and it applies to a fleet with or without a meta repository.
It is run by the captain or by the agent the user asks, with the `grill-me` skill:

1. Run the check.
   When it exits `0`, setup is done, and the agent says so briefly.
2. Otherwise explain, in a few plain sentences, what the setup is, why the fleet needs it, and what the check found, before asking anything.
3. Ask the `step` questions one at a time, in the order of the report, naming first, each with lettered options, a recommendation, and room for another answer.
   Never assume an answer.
   Skip the later questions that an earlier answer settles, for example the meta questions when the user says the project has no meta repository.
4. When all answers are in, set the system up from them: write the configuration and instruction files, from the examples where they apply, and create the missing folders, showing what changes before writing over anything that exists.
   Record each answer in the configuration, as [Meta Repositories](meta-repos.md#setup-flow) requires.
5. Rerun the check, and repeat from step 3 for what remains, until it exits `0`.
   When the same item stays missing or wrong after two reruns, stop and ask the user, and record a decision-log card if no user is present.

The meta repository questions of [Setup Flow](meta-repos.md#setup-flow), the envoy question of [Onboarding](envoy-agents.md#onboarding), and the configuration home question are the `step` questions of the `meta`, `envoy`, and `config` areas.
Those drafts list their questions and options, and this flow asks them; neither is a second flow.

The `names` step asks each agent's name and role together, as [Fleet Roles](fleet-roles.md#setup) says, one question at a time, with a suggested default: the captain (default `captain`), the envoy (default `Envoy`), and each worker lane, such as `Builder` for the workers and `Reviewer` for the reviewer.
Before the first name question it says, in plain friendly words, that unique names make it easier to tell the agents apart, and are colorful and make working with them more fun.
It suggests a name only as a default, never chooses one for the user, and accepts the default on request.
A lane of peers follows [Agent Folders and Lanes](../specs/fleet-config.md#agent-folders-and-lanes): ask for the lane and each peer's own free name, without deriving numbered names; each peer gets its own `agents` entry with `lane` set.
The answers are written as the `agents` map keys, with `role` set on the captain and the envoy, so the later steps find them by role.
Names are asked before the questions that use them, so the envoy question and the configuration home question refer to the names the user chose.

### Where It is Called

Traces To: R-SETUP-DRAFT-005

On promotion, the skill's kickoff wording says to run `fleet_setup_check.py` the first time an agent uses the skill in a work area, and to follow the setup flow when it does not exit `0`.
The kickoff script itself is unchanged and runs after setup is clean.
The Fleet Setup guide points to this flow instead of keeping its own manual steps.

## Changes Elsewhere

A promotion also changes these, in the same change:

- The `agents` map of [Fleet Configuration and Agent File Layout](../specs/fleet-config.md) gains an optional `role` key on an entry, a name from the merged role list of [Fleet Roles](fleet-roles.md), and the schema file and the shared reader gain it.
  A map with no `role` keys falls back to the default names `captain` and `Envoy`.
  A `role` value that is not in the merged list is a configuration error that names the key.
- The kickoff wording of `skills/agent-fleet/SKILL.md` gains the setup check step.
  This is a planned change only: `SKILL.md` is not edited now, because the pending batch change rewrites it, and the line is added after that lands.
- The Setup Flow of [Meta Repositories](meta-repos.md#setup-flow) and the Onboarding of [Envoy Agents](envoy-agents.md#onboarding) point to this flow, as they do already in this proposal.
- Fleet Setup (`skills/agent-fleet/references/fleet-setup.md`) points to this flow.
- The shared reader already resolves the canonical `agents/` layout and configuration discovery; accepting the draft `roles`, `setup`, and `meta` keys remains separate promotion work.

## Open Questions

1. How the check finds the envoy and the captain.
   Answered by the owner: an optional `role` key on an `agents` map entry, such as `role: envoy` and `role: captain`; a map without `role` keys falls back to the default names `Envoy` and `captain`.
2. Whether a declined envoy is remembered.
   Answered by the owner: yes, as `setup.envoy: declined` in the fleet configuration, and later checks do not ask again until the user removes it.
3. Whether the check may start the fleet monitor unit for the user.
   Answered by the owner: no; the check only reports, and the agent shows the commands.
4. Whether other roles get a `role` value.
   Answered by the owner: yes; the roles are the shipped list of [Fleet Roles](fleet-roles.md#the-role-list), and a fleet may add its own.

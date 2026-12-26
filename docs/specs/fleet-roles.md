# Fleet Roles

## Overview

This contract keeps an agent's name, role, kind, and lifetime separate and gives every sender a name@fleet identity.
The role catalog ships as data and project configuration can override it.
Agents are software-team members: a name says who an agent is and a role says what job it does.
The captain, quartermaster, and admiral follow [Armada](armada.md).
Skills keep their own defaults and refer to another skill's role vocabulary only when that skill is in use.
The agent-fleet skill may move to its own repository; conditional references preserve that independence.

Requirements: [Fleet Roles Requirements](fleet-roles-requirements.md).

## The Role List

Traces To: R-ROLE-001

The list is data, in `skills/agent-fleet/references/roles.yaml`, beside `agent-kinds.yaml`, and it is checked by `roles.schema.json` in the same folder, as the kinds file is checked by its schema.
It is a mapping `roles`, each role a mapping with:

- `purpose`: a sentence saying what the role is for.
- `subagent`: the name of the one subagent definition, from `agent_sources/`, that the role starts from; `null` when the role has none.
- `dispatched`: `true` when captains dispatch work to seats of this role, `false` when they do not.
- `read_only`: an optional boolean, true for the reviewer; the agent reviews and reports without editing code.

```yaml
roles:
  captain:
    purpose: Plans the work, dispatches it, and lands it.
    subagent: null
    dispatched: false
  builder:
    purpose: Implements one scoped change at a time, with tests.
    subagent: coder
    dispatched: true
  reviewer:
    purpose: Reviews changes and reports findings; never edits code.
    subagent: reviewer
    dispatched: true
    read_only: true
```

The shipped roles are:

- `captain`: no subagent; it dispatches and is not dispatched to.
- `envoy`: no subagent; not dispatched to; it gives the operator one thread for fleet direction, under [Envoy Agents](envoy-agents.md).
- `quartermaster`: no subagent; not dispatched to; an optional seat that takes the shared-resource duties from the admiral, as [Armada](armada.md) defines.
- `admiral`: no subagent; not dispatched to; it sets strategy across fleets, and manages shared resources unless a separate quartermaster is configured, as [Armada](armada.md) defines.
- `watcher`: no subagent; not dispatched to; it watches seats, notifications, or events and relays what matters, and it is normally `persistent`: always running, in memory, waiting.
- `builder`: `coder`.
- `reviewer`: `reviewer`.
- `tester`: `test-runner`.
- `writer`: `docs-writer`.
- `spec-author`: `spec-author`.
- `feature-author`: `feature-author`.
- `planner`: `planner`.
- `researcher`: `researcher`.
- `architect`: `architect`.
- `investigator`: `investigator`.

The subagent names are the files of `agent_sources/`, which [Shared Agent Templates](shared-agent-templates.md) generates into each tool's agent files.
`dispatched: false` is a rule for the agent instructions, as the envoy's no-dispatch rule is, and no tool enforces it.

## Project Roles

Traces To: R-ROLE-002

The fleet configuration may hold a `roles` map in the same shape.
The list starts with shipped roles and applies the selected configuration file by role name; file selection follows [Fleet Configuration and Agent File Layout](fleet-config.md#discovery-and-precedence), with the role schema validated by the shared reader.
A project role may also redefine a shipped one, and a role that names a subagent not in `agent_sources/` or in the project's own agent directory is a configuration error.
The shared reader returns the merged list, and the schema accepts the `roles` key.
A caller with no role overrides or entry roles does not load the fleet role catalog, so independent herdr use does not require the agent-fleet files.

## Name and Role

Traces To: R-ROLE-003, R-ROLE-004

An `agents` map entry keeps the two apart:

```yaml
agents:
  Ada:
    role: builder
    purpose: Implements one scoped change at a time, with tests.
    captain: Wren
    kind: codex
  Wren:
    role: captain
    kind: claude
```

- The name is the map key.
  It is the agent's identity: its home, inbox, herdr name, and the sender in its messages.
- The role is the `role` field, a name from the merged role list.
  It is the agent's job, and it is never a map key and never part of the identity.
- No tool derives the name from the role or the role from the name, except the defaults of Setup, which only suggest a name.
- Several agents may hold one role, and one name belongs to one agent.
- The peers of one lane, as [Lane Validation](fleet-config.md#lane-validation) defines, share one role, and the check reports peers whose roles differ.
- A map with no `role` keys falls back to the default names `captain` and `Envoy` for those two roles (this fallback does not rename an agent), as [Fleet Setup Check](fleet-setup-check.md#decisions) answers, and every other agent has no role.

## Kind

Traces To: R-ROLE-012

`kind` is the CLI or program the agent runs.
It is used exactly as herdr uses it: `herdr agent start <name> --kind <kind>`.
A fleet `kind` value is the herdr kind value, one vocabulary, and it is passed straight through; no fleet word stands in for a herdr word.
The shipped agent kinds file and the `agents` map were checked against `herdr agent start --kind`, and these mismatches exist:

- Herdr's kind list is longer than the fleet's: it also names `gemini`, `devin`, `opencode`, and many more, which `herdr agent start --help` lists.
  The fleet's `agent-kinds.yaml` holds `pi`, `claude`, `codex`, `cursor`, `agy`, `grok`, and one more, so a herdr kind with no entry cannot be used in an `agents` map entry until a kind entry is added.
- One fleet kind in `agent-kinds.yaml` is not a herdr kind: herdr refuses to start it, so the `agents` map generates its command with the kind's `launch` template (`herdr pane run`) and not `herdr agent start`.
  It is the one place where the fleet's word and herdr's word differ.
- The `agents` map says a `kind` names a kind in the merged agent kinds, which is consistent with the rule here for every kind but that one.
- Herdr's `<name>` is lowercase, while the fleet's name is a map key that keeps its case; this is a name matter and not a kind matter.

How to resolve the fleet-only kind is Decision 7.

## Lifetime

Traces To: R-ROLE-011

`lifetime` is an `agents` map field beside `role` and `kind`, set only on map entries:

- `persistent`: a long-lived seat with a full entry, home, `AGENTS.md`, inbox, and todos list.
  It is the default for a map entry.
- `on-call`: a known agent that is started on demand and stopped when done, so its process is not kept running; see On-Call Agents.

`ephemeral` is not a value anyone writes.
Unlisted live seats follow [Detected Agents](fleet-config.md#detected-agents); an ephemeral name is excluded from registration and nothing about that seat is stored.

The three lifetimes, plainly:

- persistent: always running.
- on-call: a known agent, started on demand.
- ephemeral: no entry, one or two units, then gone.

Name, role, kind, and lifetime are four separate things: who it is, what job it does, which program it runs, and how long it lives.

## Ephemeral Agents

Traces To: R-ROLE-013, R-ROLE-014, R-ROLE-015, R-ROLE-016

An ephemeral agent is a herdr pane, one agent per tab, started by the captain that owns the work for one or two units and then closed.
It gets no entry in the configuration, no home, no `AGENTS.md`, no inbox, and no todos list, and nothing about it is written to the configuration or to any tracking record.
The repository's own `AGENTS.md` applies to it through its worktree, and its brief carries the rest: its kind, model, role, worktree, brief path, and result path.
Everything a tool needs to know about it comes from live herdr state: its herdr name, kind, pane, tab, and workspace.

Naming: the default name is `<kind>-<unit>`, lowercase, such as `codex-<unit>`, with a suffix for a second seat on the same unit, such as `grok-<unit>rev`.
The captain may choose another name.
The rule is Decision 9.
A name must not collide with an `agents` map key or a reserved name, since a seat with a map key's name would count as that persistent agent.

### Results

Traces To: R-ROLE-014

- The brief names a result file and the seat writes its result there.
- The seat's last line of output is fixed: `RESULT WRITTEN <path> <verdict>`.
- The captain reads the result file and never the pane.
  An idle or "done" pane is not finished: a seat stalled on capacity looks idle, so the captain checks that the result file exists and the last line was written.

The owner captain is derived from herdr, from the workspace or tab the seat lives in; how is Decision 8.

Hang watch: the daemon watches every live herdr agent in the fleet's workspaces, and an unlisted live seat is watched by default, with registration and ephemeral exclusion governed by Detected Agents.
This is the daemon's existing watch of every non-captain seat in a captain's `worker_workspace_id`, kept as it is, and it replaces the hand-kept list of extra agents, which drifts from the live panes.
The `hang_watch.yaml` list stays for a seat outside those workspaces, and nothing about an ephemeral seat is added to it by tooling.
A seat that is gone from herdr is simply no longer watched.

Close is a checklist in the captain's instructions, run in order, and each step is reported:

1. Check the pane's input box; when it holds unsent text that may be the owner's, stop, close nothing, and tell the captain.
2. Close the pane and its tab.
3. Remove the seat's worktree and its landed branch.
4. Drop any hang watch list entry the captain added for the name.
5. Remove any per-seat trust entries the captain added for the seat.

Known pitfalls the design covers:

- Idle is not finished: the result file decides, not the pane.
- A long-lived seat fills its context: start a fresh seat on the same brief rather than compact.
- Every seat costs budget, and the captain counts each ephemeral seat in its budget lines.
- A persistent agent omitted from the map is registered under [Detected Agents](fleet-config.md#detected-agents), and setup asks for its role.

## On-Call Agents

Traces To: R-ROLE-017

An on-call agent is a known agent that is not kept running, so its process is not sitting in memory between jobs.
It has a full configuration entry, with `lifetime: on-call`, and a home, `AGENTS.md`, inbox, and todos list like a persistent agent.

- Who starts it: its captain, or the admiral, on demand, with the same launch the fleet uses for any seat.
- How it stops: its starter closes it, by the close checklist of Ephemeral Agents, when the job is done; it keeps its entry, home, inbox, and todos for the next start.
- Its absence from herdr is normal and never an alarm, and the hang watch watches it only while it is running.

The idle-by-design behavior belongs to the `watcher` role, not to this lifetime, as Watchers says.

## Watchers

Traces To: R-ROLE-021

A watcher is an agent with the `watcher` role: it watches seats, notifications, or events and relays what matters.
It is normally `persistent`, always running and waiting, and it is idle by design.
The hang watch never flags a watcher's idleness as a hang, though it still flags a missing pane and a watcher that stops mid-task.

## Standalone Captain

Traces To: R-ROLE-023, R-ROLE-024, R-ROLE-025, R-ROLE-026, R-ARMADA-010

A standalone captain is a captain with zero seats, not a new role.
Its fleet configuration's `agents` map holds exactly one entry, the captain, found by `role: captain` or, in a map with no `role` keys, by the name `captain` without regard to case; the shared reader's `standalone_captain` returns that name, else nothing.
It keeps its `name@fleet` identity, inbox, and home, so coordinators relay to it as to any captain.

What changes with no seats:

- The setup check reports the `daemon` area's fleet monitor, a missing task board, and a missing envoy as `info`, not as findings; a board that exists is still checked.
- Kickoff treats a missing board as no tasks rather than an error, and leaves out the captain's `evergreen` section.
- The rules keep its duties to rollouts, upkeep of its host's checkouts, timers, and services, directed tasks from the owner or a trusted relay, and reports; dispatch, board review, and seat wakes have nothing to act on.
  An optional local task list uses the task-management skill without the fleet board.

The host-captain skills sync default: with no `setup.skills_sync` answer recorded, a standalone captain's answer is `scheduled` at `setup.skills_sync_at`, and the `skills-sync` item asks only to install the job with `skills_sync.py install --at <time>`.
Without `setup.skills_sync_at`, the time is 30 minutes after the daily [private fork sync](private-forks.md#scheduling), in local time, so the pull follows it: the `cron` of `.github/workflows/private-fork-sync.yml` in the skills checkout, read as UTC, else the hour and minute of an installed local runner's launchd plist or systemd timer.
With neither, the time is `05:00` local.
Recording `kickoff` or `manual` opts out, and kickoff reports the same effective answer.

### Task Force

A task force is a set of seats a standalone captain deploys for one piece of work, using the lifetimes that already exist: on-call entries in the `agents` map or ephemeral seats under [Ephemeral Agents](#ephemeral-agents).
The owner directs a deployment, or the admiral the captain reports to, named by `captains[].admiral` in the fleet policy ([Optional Hierarchy and Role Resolution](agent-fleet.md#optional-hierarchy-and-role-resolution)), as for an armada task force under R-ARMADA-010.
An admiral's direction is not routine work, and the `relays` and `routine_work` lists do not limit it; a request from anyone else gets "ask the owner".
While it is deployed the captain runs the full fleet: seats in the normal layout, the board, inboxes, a fleet monitor policy and running unit as [Fleet Monitor Setup](../../skills/agent-fleet/references/fleet-monitor-setup.md) describes, and the dispatch rules.
Teardown runs the clean close for every seat, stops the fleet monitor unit, and removes the task force's on-call entries, which returns the captain to zero seats; the captain's folder never moves.
Growing into a full fleet is the same first step without the teardown.

## Trusted Relays and Routine Work

Traces To: R-ROLE-027, R-ROLE-028

Two optional top-level keys of the [fleet configuration](fleet-config.md#configuration-schema) apply to every captain of the fleet:

- `relays`: a list of `name@fleet` identities, each part a safe name, unique without regard to case.
  Unset or empty, only the owner hands the captain work.
- `routine_work`: a list of distinct items from `status-report`, `read-only-check`, `written-plan`, and `dotagents-sync` (a fast-forward of the dotagents checkout plus its reinstall).
  Unset, it is all four; a set list replaces the default, and any other item is a configuration error.

A captain takes an item on its routine list from a listed relay as from the owner, answers anything else from a relay, and any work from a sender who is not listed, with "ask the owner", and treats no relay message as an approval.
The setup check's `names` area reports `relays` as `missing` while the key is absent, with a step asking who may relay, recommending only the owner (`relays: []`).
Kickoff prints a `relays` section for the captain with both lists.

## Architect Interim Rulings

Traces To: R-ROLE-022

An `architect` ruling made without an operator decision is recorded as a decision card's recommendation and silent default, and the architect never answers that card.
Work may proceed on that silent default while the fleet is within its budget pace, as the fleet policy's pace check reports.
A draft specification written from an interim ruling carries an interim note with the ruling's date and no reference to the decision log.

## Subagent Definitions

Traces To: R-ROLE-005

When an agent's role has a subagent, the agent's home `AGENTS.md` starts from its definition, the body of its file in `agent_sources/`, and the captain's dispatch briefs to the seat start from the same definition.
There is one definition per role and no per-entry override.
A specialization, such as Go for a reviewer, is not a role and is not listed in `roles.yaml`: the agent picks it up from the skill and agent files it reads, and an entry may record it in the optional `specializations` field.

`specializations` is an optional `agents` map field, freeform text: a string or a list of strings, such as `go` or `[launchd]`.
It is informational only and reserved for later use: no tool acts on it, setup may ask for it, and a dispatch brief may show it.
The seat's own `AGENTS.md` still adds what is specific to the project and wins over the definition when the two disagree, as for any instruction file.
A role with no subagent, such as `captain`, `envoy`, `quartermaster`, and `admiral`, starts from the examples of the setup flow.

## Setup

Traces To: R-ROLE-006

The `names` step of [The Setup Flow](fleet-setup-check.md#the-setup-flow) asks each agent's name and role together, one agent at a time: the question shows the role list with each role's purpose, the user picks the role, and then names the agent, with a suggested default name from the role.
The answers are written as the map key and the `role` field.
Ask once for the lane and its shared role, then ask each peer's own free name, without deriving numbered names, under R-PEER-002.

## Sender Names

Traces To: R-ROLE-007, R-ROLE-008, R-ROLE-009

`herdr_send.py` sends from a name:

- The flag `--from-role` becomes `--from NAME`, or `--from NAME@FLEET`.
  The name is the sender's `agents` map key, as written, and the fleet is its Fleet Identity.
  Without `--from`, a caller inside a herdr pane is named by the herdr name of its pane, matched without regard to case to an `agents` map key, and the key's spelling is used in the header and in saved messages, with the fleet taken from the pane's herdr workspace as Fleet Identity says; a pane whose name matches no key, or two keys that match, is a usage error that names the pane and asks for `--from`.
  `--external-caller` has no pane and so still needs `--from`, which keeps every external send labeled.
- The header shows the full identity, with the role kept separate if it is shown at all; the header is `[agent <name>@<fleet> (<role>)@<pane id>, not operator]`, as Decision 1 records, and an external sender shows `@ext` in place of `@<pane id>`.
  The wrapper finds the role, when the header shows one, from the `agents` map by the name, and the sender never types it.
  The formatter requires the resolved full identity and refuses a nonprintable role label, keeping the generated header on one line.
- `fleet-monitor` is a reserved name, accepted for `--from` only together with `--external-caller`, so an agent in a pane cannot claim it.
  `operator`, and any name starting with `operator`, is reserved for no sender, with or without `--external-caller`.
  Both are compared without regard to case.
- Setup and the configuration check refuse an `agents` map key that is a reserved name, so no agent can take one.
- Saved messages store the sender's name, and `pending list` and `pending drop` take `--target` and `--from NAME` filters.
  A name-filtered `pending drop` grants nothing beyond `pending drop --target <name> --all`, as the role filter did.
- The first line of a native message uses the same `<name>@<fleet> (<role>)` identity, as Channels says.
- The daemon sends with `--from fleet-monitor@<fleet> --external-caller`, and its startup sweep drops with `--from fleet-monitor@<fleet>`.
- The retried-request check of [Tolerant CLI](cli-tolerance.md) compares the sender name and the text.

## Channels

Traces To: R-ROLE-018

This is the one home of channel choice; other contracts point here.

Choose the route in this order for every fleet message, including dispatch, reports, coordination, and wakes:

1. Use native agent-to-agent messaging when the sender and recipient support the same reachable native channel, such as Claude Code's SendMessage between Claude sessions.
   A daemon with no native agent endpoint cannot use that route merely because the recipient supports it.
   The sender logs target, time, topic, and delivered, refused, or unknown outcome through its event log.
   A definite channel-unavailable result permits trying the wrapper; a refusal or ambiguous delivery does not permit duplicate delivery through another transport.
2. Otherwise invoke `python3 ~/.agents/skills/herdr/scripts/herdr_send.py` for every send, with the kind's delivery settings and the checks below.
3. A sending agent may use direct herdr only when the wrapper is missing or demonstrably broken and the [last-resort audit contract](agent-fleet.md#documented-direct-herdr-last-resort) is satisfied.
   This is a recovery operation, never an automatic daemon fallback.

Use inbox files only for content too long to send inline, on either route, following the [content-placement rule](agent-fleet.md#safe-send-integration).

- The first line of a native message names the sender and its role and says it is not from the operator, in the same `<name>@<fleet> (<role>)` identity as the header, as the shipped native-message requirement asks.
  A pane id is shown only when the sender knows it.
- The `--from` default of Sender Names applies to `herdr_send` only.
  A native sender is identified by the channel's own sender name and by the first line, and a map agent uses its map key there with its fleet, so the receiver can match the identity to the map.
  Inside one fleet a bare name addresses an agent on either channel, and across fleets the target is `<name>@<fleet>`.
- The reserved names apply on both channels: no agent takes `fleet-monitor` or a name starting with `operator`, and a native message claiming one is not trusted as that sender.
- An ephemeral seat is reached natively when it has a channel and by `herdr_send` when not; either way it uses its herdr name, which is not a map key, with the fleet derived from its workspace, and its first line shows the role its brief gave.
- A native message is never operator approval, on either channel.
- The retried-request check of Sender Names covers `herdr_send` only, since a native channel keeps its own delivery record.

## Fleet Identity

Traces To: R-ROLE-019, R-ROLE-020

- The default model is one fleet per herdr workspace: a fleet is usually a project or a set of related projects, worked in a single workspace, and it is named for that workspace.
  Several workspaces for one fleet is the exception, and so is the existing `captains[].worker_workspace_id` split of a captain's workers into another workspace.
  In a meta repository fleet this reads as one meta repository, one fleet, one workspace by default, with the meta repository's children as the related projects, as [Meta Repositories](meta-repos.md) describes.
- A fleet's name defaults to its herdr workspace name, lowercased; a fleet that spans several workspaces takes the name of its captain's workspace.
  The override is the top-level `fleet` key of the fleet configuration, which [Tracked Fleet File](fleet-config.md#discovery-and-precedence) already adds, so there is no second key.
  Where the key is absent, the lowercased workspace name is used.
- An agent's full identity is `<name>@<fleet>`, such as `Ada@atlas`.
  The configuration does not repeat the fleet per agent: every agent in a fleet's `agents` map belongs to that fleet.
- Inside one fleet, a bare name still addresses an agent.
  Across fleets, `<name>@<fleet>` is required, as [Armada](armada.md) messaging needs.
- An ephemeral seat gets its fleet from the workspace it lives in, the same way its owner captain is derived (Decision 8).
- `@` is not allowed in an agent name or a fleet name, so `<name>@<fleet>` parses one way; Decision 12 asks it.
- The reserved names apply whatever the fleet: `fleet-monitor@<fleet>` is the daemon of that fleet, and `operator` with any fleet is never a sender.
- `--from` defaults, for a caller inside a herdr pane, to the pane's herdr name matched to a map key, plus the fleet from the pane's workspace; `--from NAME@FLEET` sets both.

## The Cutover

Traces To: R-ROLE-010

The cutover is atomic in one release, in the specs, the herdr skill, the wrapper, the daemon, and the tests together.

- `--from-role` is removed and is not an alias of `--from`, because its value was a role and a name is not one, so accepting it as a synonym would let a role pass as a name.
  A call that uses it is a usage error that names `--from`.
- The cli_tolerance synonym `--role` for `--from-role` is removed, and `--sender` and `--name` resolve to `--from`.
- The first non-dry-run command archives queued messages with `from_role` in `dead/`, prevents their delivery, and prints one Note with the count, as Decision 3 requires.
  It then leaves `.sender-name-cutover-done` in the state root, so later commands skip the sweep.
Dry runs leave saved state unchanged.

## Integration Points

Traces To: R-ROLE-001, R-ROLE-007, R-ROLE-010, R-ROLE-011, R-ROLE-020

The integration homes are:

- [Message Header Contract](agent-fleet-requirements.md#r-fleet-017-message-header-contract) and [Native Agent Messaging](agent-fleet-requirements.md#r-fleet-040-native-agent-messaging).
- [Safe-Send Integration](agent-fleet.md#safe-send-integration), [Fleet Monitor Daemon](agent-fleet.md#fleet-monitor-daemon), and quartermaster message handling in the coordination specification.
- [Tolerant CLI](cli-tolerance.md), including sender synonyms, defaults, and request identity.
- [Herdr skill](../../skills/herdr/SKILL.md), [safe-send reference](../../skills/herdr/references/safe-send.md), and [command examples](../../skills/herdr/references/command-examples.md).
- [Fleet setup guide](../../skills/agent-fleet/references/fleet-setup.md), [agent examples](../../skills/agent-fleet/references/example-agents-md.md), and [wake migration](../../skills/agent-fleet/references/migrate-leader-wake.md).
- [Fleet Configuration](fleet-config.md#agents-map), its shared reader and schema, and [Lane Validation](fleet-config.md#lane-validation).
- [Fleet Setup Check](fleet-setup-check.md), which reads the merged catalog and asks for names and roles.

## Decisions

Traces To: R-ROLE-001, R-ROLE-007, R-ROLE-010, R-ROLE-011, R-ROLE-020

1. The exact sender header.
   Answered by the owner: A, with the fleet added by the fleet-name ruling, `[agent <name>@<fleet> (<role>)@<pane id>, not operator]`, with `, reply wanted` before the `]` as today, and `@ext` in place of `@<pane id>` for an external sender.
   The options that were considered:
   - A: `[agent <name> (<role>)@<pane id>, not operator]`, with `, reply wanted` before the `]` as today (recommended; the receiver sees both who and what job, and the name captains).
   - B: `[agent <name>@<pane id>, not operator]`, with no role (the fewest tokens).
   - C: `[agent <name>@<pane id>, role <role>, not operator]`.
   An external sender shows `@ext` in place of `@<pane id>`; the options above are shown without the fleet, which the later ruling added to each.
2. Whether `--from` has a derived default.
   Answered by the owner: yes, from the herdr name of the caller's pane, matched without regard to case to an `agents` map key, and the key's spelling is used, plus the fleet from the pane's workspace (see [Sender Names](#sender-names)).
3. What happens to messages saved before the cutover, which hold a role.
   Answered by the owner: the first command after the cutover drops them and prints one Note with the count.
   Dropped queued messages retain their content in `dead/`; dry runs do not migrate state.
4. Which subagent definition a seat uses.
   Answered by the owner: `roles.yaml` names one subagent definition per role, such as `reviewer` for the `reviewer` role, with no specialization mapping and no `reviewer-go` listed under the role.
   A specialization such as Go is not a separate role; agents pick it up from the skill and agent files they read, and an `agents` map entry may carry an optional freeform `specializations` field (a string or a list of strings), informational only and reserved for later use.
5. Whether `dispatched: false` should ever be enforced by a tool.
   Answered by the owner: no; `dispatched: false` stays agent-instruction prose only, as the envoy rule is, and no tool enforces it.
6. Whether the herdr skill's standing session roles (Architect, Implementer, Validator, Grill-me) are kept beside these roles or folded into them.
   Answered by the owner: neither; the herdr skill keeps its own small example role set (Architect, Integrator, Reviewer, Coordinator) and recommends that each agent have a defined role, and it points to the fleet roles only when the agent-fleet skill is in use.
   The earlier mapping of Implementer, Validator, and Architect to fleet roles is withdrawn, and the Logger and Griller roles are gone.
   Grill-me is something agents do, through the `grill-me` skill, and is on no role list.
   The herdr skill's Team Workflow section is already changed.
7. How the one fleet kind that herdr refuses fits the one-vocabulary rule.
   Answered by the owner: keep it as the single declared fleet-only kind, marked in `agent-kinds.yaml` as launched by `launch` and not by `herdr agent start`.
8. How the owner captain of an ephemeral seat is derived from herdr.
   Answered by the owner: by the workspace the seat lives in, matched to `captains[].worker_workspace_id`, as `seat-watch` does today; a fleet with one captain needs no derivation.
9. The default name rule for ephemeral seats.
   Answered by the owner: the captain chooses the name, and the tool checks only for collisions; when the captain gives none, the default is `<kind>-<unit>` lowercase, with a short suffix for a second seat on the unit.
10. How the setup check treats a live herdr agent that is not in the map.
    Superseded by the owner's auto-add decision: [Detected Agents](fleet-config.md#detected-agents) governs registration, workspace scope, and the ephemeral exclusion.
11. Whether a read-only reviewer is a role property or a lifetime variant.
    Answered by the owner: a role property, `read_only: true` on the `reviewer` role.
12. Whether `@` is forbidden in agent and fleet names, since `<name>@<fleet>` would otherwise parse more than one way.
    Answered by the owner: forbidden in both; setup and the configuration check replace each `@` with `_` and print a Note naming the old and new name, per the auto-fix rule.
13. Whether a fleet with several herdr workspaces takes its default name from the captain's workspace.
    Answered by the owner: A; yes, from the captain's own workspace, and `fleet` overrides it.
    The default model is one fleet per workspace, as Fleet Identity says.

Closed as moot by the owner's ruling that ephemeral agents are never recorded: the question of where an ephemeral runtime record lives, the question of promoting an ephemeral seat to a persistent entry (a persistent agent is added to the map by setup or by editing the configuration), and the question of what the record does when its captain is relaunched.

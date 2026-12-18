# Fleet Roles

## Status and Scope

Draft; nothing in it is implemented.
This proposal gives fleet agents a role list shipped as data, keeps an agent's name and role apart, and makes message senders names instead of roles, on every channel.
It extends [Agent Fleet Coordination](../specs/agent-fleet.md), [Fleet Configuration and Agent File Layout](../specs/fleet-config.md) with the pending `agents` map addition, and the herdr skill's safe-send wrapper, and it settles the `role` key of [Fleet Setup Check](fleet-setup-check.md).
Roles are written out here because today the fleet has only the unnamed idea of a lead, workers, and the coordinator, and this draft uses the [Armada](armada.md) terms, so the captain is the role the shipped specs call the lead and the coordinator's duties go to the quartermaster and the admiral, and the herdr header's "role" is a free word the sender types.

Requirement IDs in this draft carry `DRAFT` (`R-ROLE-DRAFT-NNN`) and are not allocated.
On promotion they receive real IDs in the requirements document.

Agents are treated like members of a software team: each has a name, which is who the person is, and a role, which is the job.
The two are kept apart everywhere.

Skills stay independent of each other, since the agent-fleet skill may become its own repository, so a reference from one skill to another is conditional on the other being in use, and each skill keeps its own default.

## Requirements

These requirements say what roles are and how names and roles stay apart and which channel carries a message.

### R-ROLE-DRAFT-001: Shipped Role List

The agent-fleet skill SHALL ship a list of roles as data, each naming its one subagent definition, if it has one, and saying whether it gets dispatches.

### R-ROLE-DRAFT-002: Project Roles

A fleet's configuration SHALL be able to add roles to the shipped list, and where the same role is defined in more than one place the more specific definition SHALL win.

### R-ROLE-DRAFT-003: Name and Role Kept Apart

The configuration SHALL keep an agent's name, its identity, apart from its role, its job, and SHALL NOT treat one as the other.

### R-ROLE-DRAFT-004: Peers Share a Role

The peers of one lane SHALL share one role.

### R-ROLE-DRAFT-005: Role Seeds the Seat

A seat's `AGENTS.md` and its dispatch briefs SHALL start from the subagent definition of the seat's role, when the role has one.

### R-ROLE-DRAFT-006: Setup Asks Name and Role

First-time setup SHALL ask each agent's name and role together.

### R-ROLE-DRAFT-007: Senders Are Names

A message sent between agents SHALL identify its sender by name, with the role kept separate if it is shown at all, on every channel, and the sender flag SHALL be a name flag.

### R-ROLE-DRAFT-008: Reserved Names

The names `fleet-monitor` and any name starting with `operator` SHALL be reserved, compared without regard to case, and no agent SHALL take them, in any fleet.

### R-ROLE-DRAFT-009: Stored Senders

A saved message SHALL store its sender's name, and the pending list and drop filters SHALL work by name.

### R-ROLE-DRAFT-010: One Cutover

The change from sender roles to sender names SHALL be one cutover, with no accepted old form that could be read as either a role or a name.

### R-ROLE-DRAFT-011: Lifetime Field

Each agent SHALL have a lifetime, separate from its name, role, and kind, with the values `persistent` and `on-call` on `agents` map entries, defaulting to `persistent`, and an agent that is not listed in the map as persistent or on-call SHALL be ephemeral by definition.

### R-ROLE-DRAFT-012: One Kind Vocabulary

A fleet `kind` value SHALL be the herdr kind value, one vocabulary passed straight through to herdr.

### R-ROLE-DRAFT-013: Ephemeral Agents Are Never Recorded

An ephemeral agent SHALL have no configuration entry, home, `AGENTS.md`, inbox, or todos list, and fleet tooling SHALL NOT write it into the configuration or into any tracking record.
Tools SHALL know an agent is ephemeral only because it is not listed in the map.

### R-ROLE-DRAFT-014: Results by File

An ephemeral agent SHALL return its result as a file named in its brief, followed by a fixed last line, and the captain SHALL read the file and not the pane.

### R-ROLE-DRAFT-015: Automatic Hang Watch

The hang watch SHALL cover every live herdr agent in the fleet's workspaces, and an agent that is not in the map SHALL be watched by default, with no hand-kept list.

### R-ROLE-DRAFT-016: Clean Close

Closing an ephemeral agent SHALL run a cleanup checklist, and SHALL NOT close a pane that holds unsent input that may be the owner's.

### R-ROLE-DRAFT-017: On-Call Agents Start on Demand

An on-call agent SHALL have a full configuration entry, home, `AGENTS.md`, inbox, and todos list, SHALL be started only when needed and stopped when done, and its absence from herdr SHALL NOT be treated as an alarm.

### R-ROLE-DRAFT-018: Channel Choice

Agents SHALL send to an agent over their native agent-to-agent channel when one reaches the target, SHALL fall back to `herdr_send` when none does, and SHALL use inbox files only for content too long to send inline.
The sender identity, the reserved names, and the other rules of this draft SHALL hold on both channels.

### R-ROLE-DRAFT-019: Fleet Names

A fleet SHALL have a name that defaults to its herdr workspace name in lowercase, and the fleet configuration SHALL be able to override it.

### R-ROLE-DRAFT-020: Agent Identity Includes the Fleet

An agent's full identity SHALL be `<name>@<fleet>`, a bare name SHALL work for addressing inside one fleet, and the full form SHALL be required across fleets.

### R-ROLE-DRAFT-021: Watchers Are Not Hung When Idle

The hang watch SHALL NOT flag a watcher's idleness as a hang, and SHALL still flag its missing pane and its stopping mid-task.

## Specification

This section says how roles, names, and sender names work.

### The Role List

Traces To: R-ROLE-DRAFT-001

The list is data, in `skills/agent-fleet/references/roles.yaml`, beside `agent-kinds.yaml`, and it is checked by `roles.schema.json` in the same folder, as the kinds file is checked by its schema.
It is a mapping `roles`, each role a mapping with:

- `purpose`: a sentence saying what the role is for.
- `subagent`: the name of the one subagent definition, from `agent_sources/`, that the role starts from; empty when the role has none.
- `dispatched`: `true` when captains dispatch work to seats of this role, `false` when they do not.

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
```

The shipped roles are:

- `captain`: no subagent; it dispatches and is not dispatched to.
- `envoy`: no subagent; not dispatched to, under [Envoy Agents](envoy-agents.md).
- `quartermaster`: no subagent; not dispatched to; it manages the resources shared across fleets, as [Armada](armada.md) defines.
- `admiral`: no subagent; not dispatched to; it sets strategy across fleets, as [Armada](armada.md) defines.
- `watcher`: no subagent; not dispatched to; it watches seats, notifications, or events and relays what matters, and it is normally `persistent`: always running, in memory, waiting.
- `builder`: `coder`.
- `reviewer`: `reviewer`.
- `tester`: `test-runner`.
- `writer`: `docs-writer`.
- `spec-author`: `spec-author`.
- `feature-author`: `feature-author`.
- `planner`: `planner`.
- `researcher`: `researcher`.

The subagent names are the files of `agent_sources/`, which [Shared Agent Templates](../specs/shared-agent-templates.md) generates into each tool's agent files.
`dispatched: false` is a rule for the agent instructions, as the envoy's no-dispatch rule is, and no tool enforces it.

### Project Roles

Traces To: R-ROLE-DRAFT-002

The fleet configuration may hold a `roles` map in the same shape.
The merged list is the shipped list with the user-wide file, then the project file, merged over it key by key by role name, so a more specific source wins, as the `kinds` map merges.
A project role may also redefine a shipped one, and a role that names a subagent not in `agent_sources/` or in the project's own agent directory is a configuration error.
The shared reader returns the merged list, and the schema gains the `roles` key.

### Name and Role

Traces To: R-ROLE-DRAFT-003, R-ROLE-DRAFT-004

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
- The peers of one lane, as [Numbered Peer Agents](peer-agents.md) defines, share one role, and the check reports peers whose roles differ.
- A map with no `role` keys falls back to the default names `captain` and `Envoy` for those two roles (until the shipped specs are renamed, `captain` reads as the shipped default `lead`), as [Fleet Setup Check](fleet-setup-check.md#open-questions) answers, and every other agent has no role.

### Kind

Traces To: R-ROLE-DRAFT-012

`kind` is the CLI or program the agent runs.
It is used exactly as herdr uses it: `herdr agent start <name> --kind <kind>`.
A fleet `kind` value is the herdr kind value, one vocabulary, and it is passed straight through; no fleet word stands in for a herdr word.
The shipped agent kinds file and the pending `agents` map were checked against `herdr agent start --kind`, and these mismatches exist:

- Herdr's kind list is longer than the fleet's: it also names `gemini`, `devin`, `opencode`, and many more, which `herdr agent start --help` lists.
  The fleet's `agent-kinds.yaml` holds `pi`, `claude`, `codex`, `cursor`, `agy`, `grok`, and one more, so a herdr kind with no entry cannot be used in an `agents` map entry until a kind entry is added.
- One fleet kind in `agent-kinds.yaml` is not a herdr kind: herdr refuses to start it, so the pending `agents` map generates its command with the kind's `launch` template (`herdr pane run`) and not `herdr agent start`.
  It is the one place where the fleet's word and herdr's word differ.
- The pending `agents` map says a `kind` names a kind in the merged agent kinds, which is consistent with the rule here for every kind but that one.
- Herdr's `<name>` is lowercase, while the fleet's name is a map key that keeps its case; this is a name matter and not a kind matter.

How to resolve the fleet-only kind is Open Question 7.

### Lifetime

Traces To: R-ROLE-DRAFT-011

`lifetime` is an `agents` map field beside `role` and `kind`, set only on map entries:

- `persistent`: a long-lived seat with a full entry, home, `AGENTS.md`, inbox, and todos list.
  It is the default for a map entry.
- `on-call`: a known agent that is started on demand and stopped when done, so its process is not kept running; see On-Call Agents.

`ephemeral` is not a value anyone writes.
An agent is ephemeral when it is not listed in the map as persistent or on-call, so tools tell by its absence, and nothing about an ephemeral agent is stored.

The three lifetimes, plainly:

- persistent: always running.
- on-call: a known agent, started on demand.
- ephemeral: no entry, one or two units, then gone.

Name, role, kind, and lifetime are four separate things: who it is, what job it does, which program it runs, and how long it lives.

### Ephemeral Agents

Traces To: R-ROLE-DRAFT-013, R-ROLE-DRAFT-014, R-ROLE-DRAFT-015, R-ROLE-DRAFT-016

An ephemeral agent is a herdr pane, one agent per tab, started by the captain that owns the work for one or two units and then closed.
It gets no entry in the configuration, no home, no `AGENTS.md`, no inbox, and no todos list, and nothing about it is written to the configuration or to any tracking record.
The repository's own `AGENTS.md` applies to it through its worktree, and its brief carries the rest: its kind, model, role, worktree, brief path, and result path.
Everything a tool needs to know about it comes from live herdr state: its herdr name, kind, pane, tab, and workspace.

Naming: the default name is `<kind>-<unit>`, lowercase, such as `codex-<unit>`, with a suffix for a second seat on the same unit, such as `grok-<unit>rev`.
The captain may choose another name.
The rule is Open Question 9.
A name must not collide with an `agents` map key or a reserved name, since a seat with a map key's name would count as that persistent agent.

#### Results

- The brief names a result file and the seat writes its result there.
- The seat's last line of output is fixed: `RESULT WRITTEN <path> <verdict>`.
- The captain reads the result file and never the pane.
  An idle or "done" pane is not finished: a seat stalled on capacity looks idle, so the captain checks that the result file exists and the last line was written.

The owner captain is derived from herdr, from the workspace or tab the seat lives in; how is Open Question 8.

Hang watch: the daemon watches every live herdr agent in the fleet's workspaces, and one that is not in the map is ephemeral and is watched by default.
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
- A persistent agent mistyped or left out of the map looks ephemeral to the tools; the setup check lists live agents that are not in the map, as Open Question 10 decides.

### On-Call Agents

Traces To: R-ROLE-DRAFT-017

An on-call agent is a known agent that is not kept running, so its process is not sitting in memory between jobs.
It has a full configuration entry, with `lifetime: on-call`, and a home, `AGENTS.md`, inbox, and todos list like a persistent agent.

- Who starts it: its captain, or the admiral, on demand, with the same launch the fleet uses for any seat.
- How it stops: its starter closes it, by the close checklist of Ephemeral Agents, when the job is done; it keeps its entry, home, inbox, and todos for the next start.
- Its absence from herdr is normal and never an alarm, and the hang watch watches it only while it is running.

The idle-by-design behavior belongs to the `watcher` role, not to this lifetime, as Watchers says.

### Watchers

Traces To: R-ROLE-DRAFT-021

A watcher is an agent with the `watcher` role: it watches seats, notifications, or events and relays what matters.
It is normally `persistent`, always running and waiting, and it is idle by design.
The hang watch never flags a watcher's idleness as a hang, though it still flags a missing pane and a watcher that stops mid-task.

### Subagent Definitions

Traces To: R-ROLE-DRAFT-005

When an agent's role has a subagent, the agent's home `AGENTS.md` starts from its definition, the body of its file in `agent_sources/`, and the captain's dispatch briefs to the seat start from the same definition.
There is one definition per role and no per-entry override.
A specialization, such as Go for a reviewer, is not a role and is not listed in `roles.yaml`: the agent picks it up from the skill and agent files it reads, and an entry may record it in the optional `specializations` field.

`specializations` is an optional `agents` map field, freeform text: a string or a list of strings, such as `go` or `[launchd]`.
It is informational only and reserved for later use: no tool acts on it, setup may ask for it, and a dispatch brief may show it.
The seat's own `AGENTS.md` still adds what is specific to the project and wins over the definition when the two disagree, as for any instruction file.
A role with no subagent, such as `captain`, `envoy`, `quartermaster`, and `admiral`, starts from the examples of the setup flow.

### Setup

Traces To: R-ROLE-DRAFT-006

The `names` step of [The Setup Flow](fleet-setup-check.md#the-setup-flow) asks each agent's name and role together, one agent at a time: the question shows the role list with each role's purpose, the user picks the role, and then names the agent, with a suggested default name from the role.
The answers are written as the map key and the `role` field.
Peers in one lane are asked once, for the lane's name and role, and the setup numbers them.

### Sender Names

Traces To: R-ROLE-DRAFT-007, R-ROLE-DRAFT-008, R-ROLE-DRAFT-009

`herdr_send.py` sends from a name:

- The flag `--from-role` becomes `--from NAME`, or `--from NAME@FLEET`.
  The name is the sender's `agents` map key, as written, and the fleet is its Fleet Identity.
  Without `--from`, a caller inside a herdr pane is named by the herdr name of its pane, matched without regard to case to an `agents` map key, and the key's spelling is used in the header and in saved messages, with the fleet taken from the pane's herdr workspace as Fleet Identity says; a pane whose name matches no key, or two keys that match, is a usage error that names the pane and asks for `--from`.
  `--external-caller` has no pane and so still needs `--from`, which keeps every external send labeled.
- The header shows the full identity, with the role kept separate if it is shown at all; the header is `[agent <name>@<fleet> (<role>)@<pane id>, not operator]`, as Open Question 1 records, and an external sender shows `@ext` in place of `@<pane id>`.
  The wrapper finds the role, when the header shows one, from the `agents` map by the name, and the sender never types it.
- `fleet-monitor` is a reserved name, accepted for `--from` only together with `--external-caller`, so an agent in a pane cannot claim it.
  `operator`, and any name starting with `operator`, is reserved for no sender, with or without `--external-caller`.
  Both are compared without regard to case.
- Setup and the configuration check refuse an `agents` map key that is a reserved name, so no agent can take one.
- Saved messages store the sender's name, and `pending list` and `pending drop` take `--target` and `--from NAME` filters.
  A name-filtered `pending drop` grants nothing beyond `pending drop --target <name> --all`, as the role filter did.
- The first line of a native message uses the same `<name>@<fleet> (<role>)` identity, as Channels says.
- The daemon sends with `--from fleet-monitor --external-caller`, and its startup sweep drops with `--from fleet-monitor`.
- The retried-request check of [Tolerant CLI](../specs/cli-tolerance.md) compares the sender name and the text.

### Channels

Traces To: R-ROLE-DRAFT-018

This is the one home of the channel choice; other drafts point here.

- Native first: when both agents have an agent-to-agent channel that reaches the target, such as Claude Code's SendMessage between Claude sessions, the sender uses it.
- `herdr_send` second: when no native channel reaches the target.
- Inbox files last: only for content too long to send inline, on either channel, as the shipped inline-or-file rule says.
- The first line of a native message names the sender and its role and says it is not from the operator, in the same `<name>@<fleet> (<role>)` identity as the header, as the shipped native-message requirement asks.
  A pane id is shown only when the sender knows it.
- The `--from` default of Sender Names applies to `herdr_send` only.
  A native sender is identified by the channel's own sender name and by the first line, and a map agent uses its map key there with its fleet, so the receiver can match the identity to the map.
  Inside one fleet a bare name addresses an agent on either channel, and across fleets the target is `<name>@<fleet>`.
- The reserved names apply on both channels: no agent takes `fleet-monitor` or a name starting with `operator`, and a native message claiming one is not trusted as that sender.
- An ephemeral seat is reached natively when it has a channel and by `herdr_send` when not; either way it uses its herdr name, which is not a map key, with the fleet derived from its workspace, and its first line shows the role its brief gave.
- A native message is never operator approval, on either channel.
- The retried-request check of Sender Names covers `herdr_send` only, since a native channel keeps its own delivery record.

### Fleet Identity

Traces To: R-ROLE-DRAFT-019, R-ROLE-DRAFT-020

- The default model is one fleet per herdr workspace: a fleet is usually a project or a set of related projects, worked in a single workspace, and it is named for that workspace.
  Several workspaces for one fleet is the exception, and so is the existing `leads[].worker_workspace_id` split of a captain's workers into another workspace.
  In a meta repository fleet this reads as one meta repository, one fleet, one workspace by default, with the meta repository's children as the related projects, as [Meta Repositories](meta-repos.md) describes.
- A fleet's name defaults to its herdr workspace name, lowercased; a fleet that spans several workspaces takes the name of its captain's workspace.
  The override is the top-level `fleet` key of the fleet configuration, which [Tracked Fleet File](meta-repos.md#tracked-fleet-file) already adds, so there is no second key.
  Where the key is absent, the lowercased workspace name is used.
- An agent's full identity is `<name>@<fleet>`, such as `Ada@atlas`.
  The configuration does not repeat the fleet per agent: every agent in a fleet's `agents` map belongs to that fleet.
- Inside one fleet, a bare name still addresses an agent.
  Across fleets, `<name>@<fleet>` is required, as [Armada](armada.md) messaging needs.
- An ephemeral seat gets its fleet from the workspace it lives in, the same way its owner captain is derived (Open Question 8).
- `@` is not allowed in an agent name or a fleet name, so `<name>@<fleet>` parses one way; Open Question 12 asks it.
- The reserved names apply whatever the fleet: `fleet-monitor@<fleet>` is the daemon of that fleet, and `operator` with any fleet is never a sender.
- `--from` defaults, for a caller inside a herdr pane, to the pane's herdr name matched to a map key, plus the fleet from the pane's workspace; `--from NAME@FLEET` sets both.

### The Cutover

Traces To: R-ROLE-DRAFT-010

The change lands in one release, in the specs, the herdr skill, the wrapper, the daemon, and the tests together.

- `--from-role` is removed and is not an alias of `--from`, because its value was a role and a name is not one, so accepting it as a synonym would let a role pass as a name.
  A call that uses it is a usage error that names `--from`.
- The cli_tolerance synonym `--role` for `--from-role` is removed, and `--sender` and `--name` resolve to `--from`.
- Saved messages written before the cutover hold a role, and what to do with them is Open Question 3.

### Changes Elsewhere

A promotion changes these in the same change, and this proposal edits none of them now:

- [Agent Fleet Coordination Requirements](../specs/agent-fleet-requirements.md): R-FLEET-017 (Message Header Contract), which names the sender's role in the header and gains the fleet in the identity and the reserved roles; the coordinator-prompt requirement near line 365 that says a prompt carries the sender's role and pane; and R-FLEET-040 where it points at the header.
- [Agent Fleet Coordination](../specs/agent-fleet.md): the safe-send bullets near lines 180 to 181 (`--from-role` for external callers and saved messages), the three guards near lines 189 to 193 (reserved roles and the role-filtered drop), the standard header near lines 278 to 286, the daemon's `--from-role fleet-monitor` and its startup sweep near lines 432 and 449 to 450, and the coordinator message bullet near line 721.
- [Tolerant CLI](../specs/cli-tolerance.md): the retried-request rule near line 124, and the herdr_send section near lines 243 to 248 with its `--role` synonym and its note that the sender's role stays explicit.
- The herdr skill: `skills/herdr/SKILL.md` near lines 33 and 35, `references/safe-send.md` near lines 82, 84, 103, 104, 110, 118, and 128, and `references/command-examples.md`.
- The agent-fleet skill references: `fleet-setup.md` near line 261, `example-agents-md.md` where it shows a send, and `migrate-leader-wake.md` near line 7.
- Fleet Configuration and Agent File Layout: the `agents` map entry gains `role` and the optional `specializations` field, and the file gains `roles`, in the schema file and the shared reader.
- [Fleet Setup Check](fleet-setup-check.md): the `role` key is a name from the merged role list, not a closed set of two.
- [Numbered Peer Agents](peer-agents.md): peers share a role, and the check reports a lane whose roles differ.
- The `agents` map check refuses a key that is a reserved name.
- [Agent Fleet Coordination Requirements](../specs/agent-fleet-requirements.md): the native-message requirement R-FLEET-040 near line 426 points to Channels for the channel order, and its first line carries the same `<name> (<role>)` identity as the header.
- The `agents` map entry gains `lifetime` (`persistent` by default, or `on-call`, started on demand), and the schema and shared reader gain it; `ephemeral` is never a value, and ephemeral seats have no entry.
- [Agent Fleet Coordination](../specs/agent-fleet.md#fleet-monitor-daemon): the hang watch covers every live herdr agent in the fleet's workspaces, treating one not in the map as ephemeral, and skips idle flags for agents with the `watcher` role, and watches an on-call agent only while it is running.

## Open Questions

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
   Answered by the owner: by the workspace the seat lives in, matched to `leads[].worker_workspace_id`, as `seat-watch` does today; a fleet with one captain needs no derivation.
9. The default name rule for ephemeral seats.
   Answered by the owner: the captain chooses the name, and the tool checks only for collisions; when the captain gives none, the default is `<kind>-<unit>` lowercase, with a short suffix for a second seat on the unit.
10. How the setup check treats a live herdr agent that is not in the map.
    Answered by the owner: A; the setup check lists it as an informational item, an ephemeral seat with its pane, workspace, and fleet, and writes nothing, so a mistyped persistent agent shows up.
    Superseded by the owner (2026-12-18): a named herdr agent in the fleet's workspace that is not in the map and does not match the ephemeral `<kind>-<unit>` pattern is added to the map automatically, with its herdr kind, `lifetime: persistent`, and no role, plus a Note; the next setup check asks for its role.
11. Whether a read-only reviewer is a role property or a lifetime variant.
    Answered by the owner: a role property, `read_only: true` on the `reviewer` role.
12. Whether `@` is forbidden in agent and fleet names, since `<name>@<fleet>` would otherwise parse more than one way.
    Answered by the owner: forbidden in both; setup and the configuration check replace each `@` with `_` and print a Note naming the old and new name, per the auto-fix rule.
13. Whether a fleet with several herdr workspaces takes its default name from the captain's workspace.
    Answered by the owner: A; yes, from the captain's own workspace, and `fleet` overrides it.
    The default model is one fleet per workspace, as Fleet Identity says.

Closed as moot by the owner's ruling that ephemeral agents are never recorded: the question of where an ephemeral runtime record lives, the question of promoting an ephemeral seat to a persistent entry (a persistent agent is added to the map by setup or by editing the configuration), and the question of what the record does when its captain is relaunched.

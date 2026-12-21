# Fleet Roles Requirements

## Overview

These requirements define fleet roles, names, lifetimes, and message identities.
[Fleet Roles](fleet-roles.md) specifies their mechanisms.
The IDs retain the approved draft numbers with `DRAFT` removed.

## Requirements

These requirements say what roles are and how names and roles stay apart and which channel carries a message.

### R-ROLE-001: Shipped Role List

The agent-fleet skill SHALL ship a list of roles as data, each naming its one subagent definition, if it has one, and saying whether it gets dispatches.

### R-ROLE-002: Project Roles

A fleet's configuration SHALL be able to add roles to the shipped list, and where the same role is defined in more than one place the more specific definition SHALL win.

### R-ROLE-003: Name and Role Kept Apart

The configuration SHALL keep an agent's name, its identity, apart from its one role, its job, and SHALL NOT treat one as the other.

### R-ROLE-004: Peers Share a Role

The peers of one lane SHALL share one role.

### R-ROLE-005: Role Seeds the Seat

A seat's `AGENTS.md` and its dispatch briefs SHALL start from the subagent definition of the seat's role, when the role has one.

### R-ROLE-006: Setup Asks Name and Role

First-time setup SHALL ask each agent's name and role together.

### R-ROLE-007: Senders Are Names

A message sent between agents SHALL identify its sender by name, with the role kept separate if it is shown at all, on every channel, and the sender flag SHALL be a name flag.

### R-ROLE-008: Reserved Names

The names `fleet-monitor` and any name starting with `operator` SHALL be reserved, compared without regard to case, and no agent SHALL take them, in any fleet.

### R-ROLE-009: Stored Senders

A saved message SHALL store its sender's name, and the pending list and drop filters SHALL work by name.

### R-ROLE-010: One Cutover

The change from sender roles to sender names SHALL be one cutover, with no accepted old form that could be read as either a role or a name.

### R-ROLE-011: Lifetime Field

Each agent SHALL have a lifetime, separate from its name, role, and kind, with the values `persistent` and `on-call` on `agents` map entries, defaulting to `persistent`, and live agents absent from the map SHALL follow [Detected Agents](fleet-config.md#detected-agents).

### R-ROLE-012: One Kind Vocabulary

A fleet `kind` value SHALL be the herdr kind value, one vocabulary passed straight through to herdr.

### R-ROLE-013: Ephemeral Agents Are Never Recorded

An ephemeral agent SHALL have no configuration entry, home, `AGENTS.md`, inbox, or todos list, and fleet tooling SHALL NOT write it into the configuration or into any tracking record.
Tools SHALL classify unlisted live agents using the ephemeral name exclusion in [Detected Agents](fleet-config.md#detected-agents).

### R-ROLE-014: Results by File

An ephemeral agent SHALL return its result as a file named in its brief, followed by a fixed last line, and the captain SHALL read the file and not the pane.

### R-ROLE-015: Automatic Hang Watch

The hang watch SHALL cover every live herdr agent in the fleet's workspaces, and an agent that is not in the map SHALL be watched by default, with no hand-kept list.

### R-ROLE-016: Clean Close

Closing an ephemeral agent SHALL run a cleanup checklist, and SHALL NOT close a pane that holds unsent input that may be the owner's.

### R-ROLE-017: On-Call Agents Start on Demand

An on-call agent SHALL have a full configuration entry, home, `AGENTS.md`, inbox, and todos list, SHALL be started only when needed and stopped when done, and its absence from herdr SHALL NOT be treated as an alarm.

### R-ROLE-018: Channel Choice

Agents SHALL send to an agent over their native agent-to-agent channel when one reaches the target, SHALL fall back to `herdr_send` when none does, and SHALL use inbox files only for content too long to send inline.
The sender identity, the reserved names, and the other rules of this contract SHALL hold on both channels.

### R-ROLE-019: Fleet Names

A fleet SHALL have a name that defaults to its herdr workspace name in lowercase, and the fleet configuration SHALL be able to override it.

### R-ROLE-020: Agent Identity Includes the Fleet

An agent's full identity SHALL be `<name>@<fleet>`, a bare name SHALL work for addressing inside one fleet, and the full form SHALL be required across fleets.

### R-ROLE-021: Watchers Are Not Hung When Idle

The hang watch SHALL NOT flag a watcher's idleness as a hang, and SHALL still flag its missing pane and its stopping mid-task.

### R-ROLE-022: Architect Interim Rulings

The architect role SHALL record a ruling made without an operator decision as a decision card's recommendation and silent default, and SHALL NOT answer that card.
Work SHALL be allowed to proceed on that silent default while the fleet is within its budget pace.
A draft specification written from an interim ruling SHALL carry an interim note with the ruling's date and no reference to the decision log.

### R-ROLE-023: Standalone Captain

A fleet configuration whose agents map holds a captain and no other agent SHALL be a valid fleet led by a standalone captain, which keeps the `captain` role, its `name@fleet` identity, and its inbox.
The setup check and the configuration check SHALL accept it without a fleet monitor, a task board, or an envoy, and adding seats later SHALL NOT move the captain's folder.

Rationale: A host that runs one long-lived agent needs the captain's tooling and rules without pretending to have a fleet.

### R-ROLE-024: Standalone Captain Duties

The rules SHALL state that a standalone captain applies rollouts, keeps its host current, takes directed tasks, and reports, and that it does not dispatch, review a board, or wake seats.

### R-ROLE-025: Task Force

A standalone captain that deploys a task force SHALL run the full fleet machinery for the task force's lifetime: seats in the normal layout, the task board, inboxes, the fleet monitor, and the dispatch rules.
The owner, or the admiral the captain reports to, SHALL be able to direct it to deploy one; that direction SHALL NOT count as routine work and SHALL NOT be limited by the relays or routine work lists, and anyone else SHALL be told to ask the owner.
Teardown SHALL close every seat, stop the fleet monitor, and return the captain to zero seats, and there SHALL be no lighter supervision mode.

### R-ROLE-026: Host Captain Skills Sync Default

For a standalone captain with no recorded skills sync answer, the setup check SHALL take the daily scheduled pull instead of asking, by default 30 minutes after the daily private fork sync when one is configured and otherwise at 05:00 local time, and SHALL ask only to install that job.
The operator SHALL be able to set another time with `setup.skills_sync_at` and opt out by recording `kickoff` or `manual`.

### R-ROLE-027: Trusted Relays

Every captain's fleet configuration SHALL accept a `relays` list of `name@fleet` identities that may hand the captain routine work, empty by default so that only the owner may.
The setup check SHALL ask for the list while the key is absent.
A captain SHALL answer work from anyone not listed with "ask the owner", and a relay SHALL never grant an approval.

### R-ROLE-028: Routine Work List

The fleet configuration SHALL accept a `routine_work` list naming what relays may hand a captain, from a closed vocabulary.
Its default SHALL be status reports, read-only checks, written plans, and syncing the dotagents checkout, and a list that is set SHALL replace the default so that the operator can remove any entry.
Any other work, such as stopping seats, changing configuration, patching, or rebooting, SHALL go to the owner.
Kickoff SHALL show a captain its relays and routine work.

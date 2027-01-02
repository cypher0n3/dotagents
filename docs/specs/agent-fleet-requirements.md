# Agent Fleet Coordination Requirements

## Overview

This document defines the requirements for the autonomous agent fleet system, in which a supervisor (captain) agent coordinates multiple worker agents in herdr panes through file-based coordination and enforced safe-send gates.
The system builds on the herdr safe-send wrapper (`skills/herdr/scripts/herdr_send.py`) and the task board (`skills/task-management`) to prevent injection failures, eliminate wake starvation, and enforce rules mechanically rather than through agent memory.
The [Agent Fleet Coordination](agent-fleet.md) specification describes the target contracts.
The [Fleet Configuration and Agent File Layout](fleet-config.md) specification describes the agents map and the tool that edits it and launches agents from it.

## Architecture Requirements

These requirements define the core architecture for file-based agent coordination.

### R-FLEET-001: File-Based Coordination

The system SHALL keep durable coordination state in files maintained by scripts rather than in agent memory or status mirrors.
Messages SHALL follow R-FLEET-040 and R-FLEET-024, including native agent messaging.

Rationale: Agent context compaction causes rule and state loss.
Mechanized checks enforced at action time survive context loss.

### R-FLEET-002: Single Source of Truth per Concern

Each coordination concern SHALL have exactly one authoritative source that is read live at use time.

Agent liveness SHALL come from `herdr agent list` and `herdr agent get`, never from cached status files.
Work assignment and queue state SHALL come from the task board (`skills/task-management`), never from status mirrors.
Standing instructions SHALL come from AGENTS.md files and skill references, never from copied or paraphrased rule blocks in status files.
Agent identity and addressing SHALL come from the runtime's session names and pane IDs.

Rationale: A second copy of state becomes a stale copy.
Multiple writers with no arbiter create conflicts.

### R-FLEET-003: Per-Agent Home Directories

Each agent SHALL have its own home directory, placed by the agents file template of R-FLEET-068 and by default under the configured agent files root, containing its runtime working directory and an optional AGENTS.md.
Agents SHALL be launched with their home directory as the working directory with instructions read in the order of [R-PEER-003](peer-agents-requirements.md#r-peer-003-instruction-order).

### R-FLEET-004: Work Root Environment Variable

The system SHALL support an `AGENT_WORK_ROOT` environment variable that specifies the project work root.
Tools SHALL resolve the work root in this order: `AGENT_WORK_ROOT` when set, otherwise the directory found by the fleet configuration discovery of R-FLEET-070, which with no fleet configuration is the nearest directory holding `agents/` found by walking up from cwd, otherwise an error naming both.
Nested work roots are not supported.
When `AGENT_WORK_ROOT` is required by a tool, that requirement SHALL be documented.

Rationale: Skills must not assume their own tree as the work area or they cannot operate on external project directories.

### R-FLEET-005: Fail-Closed Safe-Send Enforcement

Pane sends SHALL follow R-FLEET-024, with fail-closed checks on every wrapper send.
The safe-send gate SHALL refuse sends when the target has unsubmitted input text or a blocked approval dialog, or when the input frame cannot be verified.
The safe-send gate SHALL send to a working target by default, relying on the queuing or steering every supported agent applies to a message it receives while working, and no fleet caller SHALL force-refuse working targets or rebuild that queuing; refusing a working target SHALL be a rare explicit opt-in.
Short content, including wake-ups, SHALL be delivered in the message itself, and only long content SHALL use the inbox pattern of R-FLEET-006.
A one-line-only delivery path SHALL receive a losslessly folded single-line short message rather than force a file drop merely because the source has line breaks.
A wake SHALL carry its identity, reasons, alarms, evidence, board blockers, warnings, and duty results when present, with pointers to standing instructions instead of repeated instruction paragraphs.

Rationale: Pane injection failures fuse messages and submit corrupt input, while needless file drops hide short messages behind extra reads.

### R-FLEET-006: Inbox File-Drop Pattern

Each agent SHALL have an inbox directory, placed by the inbox template of R-FLEET-068, for receiving long content from other agents.
Senders SHALL write long content to the target's inbox and send a message pointing to that file through the routing of R-FLEET-040 and R-FLEET-024.
A short report or brief SHALL be sent inline.
Every inbox drop SHALL have a notification attempt with a recorded delivery result; an undelivered pointer SHALL remain visibly pending or be escalated, never counted as delivered or left silently in an inbox.
The target agent SHALL drain inbox files by moving them to a read subdirectory after processing.

## Captain Agent Requirements

These requirements define the captain agent's responsibilities and wake automation.

### R-FLEET-007: Fleet Monitor Daemon

A standalone daemon SHALL monitor the fleet through herdr and prompt the captain agent only when wake conditions are met.
The daemon SHALL check wake preconditions before every prompt: captain is idle, done, or working with an empty, verified input box, captain is not blocked or in an unknown state, captain is not compacting, and at least one wake reason fires.
The daemon SHALL respect configurable cooldown and rate-limit policies to prevent prompt flooding.
The daemon SHALL validate its policy at write time, at daemon start, and on every hot reload, and SHALL keep running on the last good policy when a reload is invalid.
The daemon SHALL treat an unreachable herdr or a missing captain as a skip with backoff, not as a daemon exit, and SHALL stop only on configuration-fatal errors, with a distinct exit status that the service unit does not restart.
The daemon SHALL track agents for its hang and idle watch by agent name, and SHALL fall back to pane IDs when herdr loses agent detection for a kind.
The daemon SHALL NOT fall back to the pane ID of an agent that herdr's agent list still shows outside the captain's scope, and SHALL drop that agent's tracked state.
The daemon SHALL NOT fall back to the pane ID of an agent whose pane holds only its shell, as after `fleet_agents.py agent stop` or any other exit, SHALL drop that agent's tracked state, and SHALL NOT report it as stalled.

### R-FLEET-008: Wake Reasons

The daemon SHALL wake an idle or done captain below `gates.min_other_agents_working` only when the fleet is not full, using `work-pending` when ready work exists and `backlog-review` otherwise.
For this trigger, ready work SHALL mean actionable tasks with status `pending`; `in_progress` tasks alone SHALL NOT count as ready work.
`work-pending` SHALL repeat under the cooldown and hourly cap.
`backlog-review` SHALL fire once per entry into that state and SHALL stay pending until delivered while the state holds.
`hourly-duties` SHALL fire independently every `prompting.duty_seconds`, including while the captain is working.
`stall-likely` and `blocked: <agent>` SHALL reach a working captain under the hang-watch cadence.
Blocked tasks, running reviews, and no-idle reminders SHALL be wake content rather than independent captain wake reasons.
`stuck-input` SHALL remain an operator-facing signal rather than a wake delivery.

### R-FLEET-009: Wake Procedure Enforcement

The captain agent's wake procedure SHALL enforce this order:

1. Mine the task board (including pending and blocked status items) and evergreen dispatch pool FIRST before any ledger.
2. Dispatch ungated work immediately; fewer than N agents running plus zero dispatch this wake SHALL trigger an alarm, recorded as the named line `ALARM: under-dispatch` in the captain's ledger for the wake and as an `alarm: under-dispatch` entry in the daemon's wake log.
3. Ledger remaining items with specific existing blockers; unnamable blocker means dispatch now, not block.
   A blocker that cites an operator letter SHALL be checked against the decision log, and only a result that the card is resolved or does not exist marks the blocker stale; a failed check is an error to report and never a finding that no blocker exists.
4. Resource caps SHALL require explicit GO-pings, never silent holds.
5. Every owner answer landing SHALL trigger a blocker-staleness scan.

### R-FLEET-010: Evergreen Dispatch Pool

The captain SHALL maintain a pool of pre-authorized, ungated, useful units as task-board tasks tagged `pool` (`tags: [pool]`), not as a separate pool file.
An unstarted pool unit is an open task tagged `pool` with no assignee.
The pool SHALL be kept at a configured minimum size of unstarted units (default 3), and the daemon SHALL warn when the count is below it.
Any eligible idle agent SHALL be assigned the top pool unit the same wake.

### R-FLEET-011: Operator Decision Queue

The captain SHALL keep the operator decision queue in a decision log with one card per open operator decision.
Each decision card SHALL include a recommendation and a silent default (what happens if the answer never arrives).
Every cut of the open cards SHALL re-check them against landed work before publishing.
Every landed answer SHALL trigger a blocker-staleness scan.

## Task Delivery Requirements

These requirements define how work is dispatched to agents.

### R-FLEET-012: Goal-Loop Command Dispatch

All work dispatch SHALL go through the agent runtime's goal loop commands, not plain prompts.
Plain prompts SHALL be reserved for non-work traffic such as acknowledgments, coordination, and close-outs.
The system SHALL enforce command-first discipline: slash commands must be the first characters of the send.
For a kind without a goal loop, work dispatch SHALL be a plain prompt whose first characters are the fixed prefix token `TASK:`, which is the only exception and keeps dispatch greppable.

Rationale: Work dispatch must be greppable in pane history.
One mechanism prevents silent failures where prose before the command causes the goal to not be created.

### R-FLEET-013: Multi-Agent-Kind Support

The system SHALL support multiple agent kinds including pi, claude, codex, cursor, agy, xorc, and grok.
Agent-kind-specific behavior (task commands, delivery commands, and the argument templates a launch or relaunch is generated from) SHALL be defined in data files, not hardcoded.
Those data files SHALL hold each kind's argument templates and SHALL NOT hold a relaunch command.
Each kind's delivery commands and argument templates SHALL be marked unverified until they are tested live against an agent of that kind.

Rationale: The fleet must not be pi-only.
Kind-specific behavior in data allows extension without code changes.
A project MAY override the skill's default data per key, and the verification status of each kind is recorded in the kind data, which serves as the compatibility matrix.
A stored relaunch command is rejected because it sets no model or effort, so the data holds templates and R-FLEET-130 generates the command.

### R-FLEET-014: Report-Back Mandate

Every work brief SHALL mandate report-back with artifact paths or commit hashes plus evidence.
Briefs in spec or ground-truth-bound lanes SHALL carry a definition-of-done citation.

Rationale: Silent completion is not verifiable.
Ground-truth citations prevent fixes that break original behavior.

## Kickoff and State Recovery Requirements

These requirements define how agents recover state after context loss.

### R-FLEET-015: Mechanized Kickoff Ritual

A task-start script SHALL be run at the START of every task and after any compaction instead of trusting memory.
The kickoff script SHALL print structured YAML with one top-level key per section, covering the agent's identity, live fleet liveness from herdr, the agent's todo-board items, unread inbox briefs, standing rules, per-repository git status, and (for the captain only) the mechanical wake procedure.

Rationale: After compaction, agents forget the task-start ritual, todo hygiene, and report format.
A script replaces memory with live truth.

### R-FLEET-016: Submitted-Message Discipline

Every agent message SHALL land submitted (Enter pressed) so it is visible in pane history and does not block operator-side wake tooling.
A wrapper send SHALL use the kind's submitting delivery path; native sends and the documented last resort follow R-FLEET-040 and R-FLEET-024.
The wrapper SHALL offer three tiers, each submitting the message: tier 1 is `prompt` through `herdr agent prompt` with the detected kind's profile, tier 2 is `prompt --tui <kind>` through `herdr pane run` with that kind's profile, and tier 3 is `prompt --raw-fallback`, a raw `herdr pane run` without proof that the input box is empty.
A sender SHALL move to the next tier only when the previous one refused for a profile or detection reason (`no_profile`, `unrecognized_chrome`, or `target_missing` for a target given by exact pane ID).
Tier 3 SHALL need the caller's explicit opt-in, SHALL still read the agent state and the visible screen, and SHALL refuse a blocked, working, unknown, or not-ready agent, typed text the profile can identify, and any visible busy or dialog sign.
Every send report SHALL name the tier that passed and, for tier 3, the refusal that allowed it.

Rationale: Unsubmitted text silently blocks tooling and is not greppable.

### R-FLEET-017: Message Header Contract

Every message typed into a pane from one agent to another SHALL include a header identifying the sender's name@fleet, its separate role when known, pane, and whether a reply is wanted.
The header SHALL state that the message comes from an agent and not from the operator, in as few tokens as stay unambiguous.
The sender names `fleet-monitor` and `operator`, and any name starting with `operator`, SHALL be reserved, compared without regard to case: `fleet-monitor` only for the daemon's external-caller path, and the operator names for no sender.
A native agent message follows R-FLEET-040 instead.

Rationale: Agents must distinguish peer messages from operator commands.
Reply expectations prevent silent drops.

### R-FLEET-018: Liveness Verification After Dispatch

After dispatching work, the captain SHALL read the target pane several times about 30 seconds apart to check for approval dialogs.
The captain SHALL re-check 5 to 10 minutes later comparing progress markers.
Silence SHALL be treated as non-receipt.

Rationale: Approval dialogs sit unseen if not polled.
Silence does not prove receipt.

## State Management Requirements

These requirements define how state is managed and validated.
[Fleet Policy Requirements](fleet-policy-requirements.md) owns removing keys from the fleet policy.

### R-FLEET-019: No Status Mirror Files

The system SHALL NOT create or maintain fleet.yaml, fleet.py, roster files, or cached pane maps.
Liveness SHALL be read live from herdr.
Work SHALL live on the task-management board.
Doctrine SHALL live in AGENTS.md files.
The fleet configuration `agents` map SHALL record intended setup only, and recorded intended setup SHALL NOT be treated as a roster of live state.
The map SHALL NOT record panes, tabs, session ids, status, or current tasks.
A fleet configuration file that a meta repository tracks under its `agents/` folder, as [R-META-015](meta-repos-requirements.md#r-meta-015-tracked-fleet-file) allows, is configuration only and is not a status mirror file.

The one bounded exception is the hang watch list, which holds only the mapping from a herdr agent name to the captain that dispatched it, never state, status, or panes.
The daemon SHALL check every listed name against the live herdr listing on each tick, and SHALL flag a missing name and drop it after consecutive misses.

Rationale: Status mirrors become stale when agents forget to stamp them or when reality drifts.
A second copy of state is always a stale copy.

### R-FLEET-020: One Validating Writer per Structured File

Each structured file SHALL have exactly one atomic validating writer and remain unchanged by read-only commands, including its bytes and key order.
Agents SHALL never edit state YAML files with text tools.
An operator's direct edit of a configuration file is outside this rule, and the daemon SHALL validate such an edit on reload so it never takes effect while invalid.
The writer SHALL fail loudly on ambiguity.
The writer SHALL be testable offline.

Rationale: Direct edits bypass validation and corrupt state.
Loud failures surface bugs early.

### R-FLEET-021: Scratch Directory Ban

Durable artifacts SHALL land in their final location incrementally.
Scratch directories SHALL be banned as staging areas for final deliverables.
The file is the source of truth, not agent context.
This requirement is satisfied by doctrine in the standing rules and AGENTS.md files; no mechanical check is provided.

Rationale: Agents lose track of scratch staging and artifacts evaporate.

## Implementation Standards Requirements

These requirements define the quality and test standards for implementation.

### R-FLEET-022: Fleet Skill Coverage

The skill under `skills/agent-fleet/` SHALL cover work-area and per-agent setup, inbox file drops, herdr agent lifecycle, the fleet-monitor daemon (systemd user service setup, policy YAML and CLI, state and decision log, wake reasons and preconditions), the captain wake procedure, tracking through the board, the kickoff ritual, the evergreen pool, and the operator decision queue kept with the `decision-log` skill.

### R-FLEET-023: Implementation Quality Standards

The fleet implementation SHALL meet the repository's standard for Python tools:

- Python with thin entry point and logic in a package with `_lib` suffix
- type hints, and `Error:` lines instead of tracebacks
- one atomic validating writer per structured file
- offline tests with a fake herdr runner and 100 percent line and branch coverage
- radon MI grade A and xenon B
- wired into `just ci`, GitHub CI and GitLab CI
- no lint suppressions
- Python standard library only for fleet tools, with no `requirements.txt` and no third-party packages such as `ruamel.yaml` or `jsonschema`
- YAML read and written through the in-repository round-trip YAML subset library, and schemas checked by a small in-repository validator for the JSON Schema subset the fleet schemas use

Rationale: Consistent quality standards across the codebase.
High test coverage catches regressions.

### R-FLEET-024: Safe-Send Wrapper Path

Every agent-fleet send without a mutually supported native agent channel SHALL go through `herdr_send.py`.
A direct herdr send SHALL be permitted only as a documented last resort when that wrapper is missing or broken, with evidence and a delivery result recorded for the raw-herdr audit of R-FLEET-027.
A wrapper refusal, including a busy seat, unsubmitted input, a blocked dialog, an unknown state, or a profile mismatch, SHALL NOT count as a broken wrapper or permit that last resort.
The wrapper's tier 3 remains subject to R-FLEET-016 and SHALL NOT be used by the daemon.
The daemon SHALL use the wrapper's explicit external-caller mode with the reserved `fleet-monitor` name.
Because the wrapper refuses that mode inside a herdr pane, the daemon SHALL refuse to start inside one, before any herdr call, with an `Error:` line that says to run it as a service or outside herdr.
The skill text and scripts SHALL reference skill tools by their installed absolute paths, and the daemon SHALL resolve them once at start and fail fast when a required tool is missing.
An unattended daemon SHALL report a missing or broken wrapper instead of automatically invoking the direct-herdr last resort.

Rationale: Native delivery avoids pane injection, the wrapper protects typed sends, and exceptional recovery must not turn ordinary refusals into bypasses.

## Known Limits

These are known limitations of the design, which SHALL be documented.

### R-FLEET-025: Name-Based Addressing Limits

Name-based targeting requires the runtime's session-name reporting.
Panes without a name must be addressed by pane ID.

### R-FLEET-026: Screen-Based Detection Limits

Screen-based busy detection requires the input frame rendered.
Alt-screen scrollback-only apps or scrolled-back targets read as BUSY (safe but conservative).
A long message may be saved to an inbox, but its notification stays pending until the send rules permit delivery; a short message stays pending inline.

### R-FLEET-027: Raw Herdr Audit Requirement

The gate enforces per-send hygiene but cannot stop an agent that shells out to raw herdr.
A periodic audit SHALL grep for `herdr agent prompt`, `send-text`, and `herdr pane run` outside the wrapper and the documented launch commands across agent homes.
The captain's kickoff SHALL run this audit and identify each hit by `path:line`, classifying a documented last-resort send separately from an unexplained bypass.
A claimed exception SHALL carry `fleet-send-exception: <id>` on the raw call saved in a file and match an entry written through `event_log.py` containing that id, target, wrapper error, and a final delivery result.
A missing entry or unresolved result SHALL leave the hit unexplained; a mention of the wrapper alone SHALL NOT exempt it.
An empty unexplained-hit list means pass, and documented exceptions SHALL remain visible.

Rationale: Shell escapes cannot be prevented, only audited.

## Multi-Repo Requirements

These requirements define how one fleet works across several repositories.

### R-FLEET-028: Declared Repository Checkouts

A fleet SHALL declare the repositories it works on as checkouts under the work root, each as its own sibling worktree and never nested inside another checkout.
Every task SHALL name the repositories it touches (`repos: [names]`), and a task touching more than one repository SHALL carry a lands-together marker (`lands_together: true`) and land under one gate.
Kickoff, collision checks, and branch and worktree hygiene counts SHALL run per repository.
When the project has a meta repository, the fleet SHALL follow the [Meta Repositories Requirements](meta-repos-requirements.md) instead of the declared-checkout rules above for that repository and its children: the meta checkout is not a plain declared checkout, its child worktrees MAY sit in `<child>_worktrees/` folders inside it, and a multi-repo task lands under each child's own gate and then one pin commit rather than under one gate.

Rationale: Without an inventory of checkouts, collisions, cleanup, and hygiene counts cannot be checked.

### R-FLEET-029: One Host per Fleet

A fleet SHALL run on one host and SHALL NOT span hosts.
Several fleets MAY share one host, and everything a fleet owns on a host (daemon instance, configuration, and state) SHALL be instanced by fleet name.

Rationale: Herdr session names and pane IDs are per server, so addressing cannot span hosts.

### R-FLEET-030: Quartermaster Role

The system SHALL define inter-fleet quartermaster duties for the fleets on one host, performed by the admiral unless a separate quartermaster is configured, that allocate threads, local lanes, and cloud budget shares between fleets under R-FLEET-125 and own shared host resources (host budgets, heavy-run locks, and model hosts).
The holder of those duties SHALL handle resource policy execution and shared infrastructure, including repository hygiene, seat watching, and the shared repository update relay, while the admiral handles priorities, competing objectives, operator status notes, and reported denials and refusals under [Armada](armada.md).
The tooling SHALL provide no cross-host messaging or relay; fleets on different hosts use a channel the user sets up.
R-FLEET-146 states how the duties resolve to the admiral or a configured quartermaster.

Rationale: Shared resources need one allocator while fleet strategy stays separate from resource moves.

## Quartermaster Requirements

These requirements define the quartermaster role's duties, rules, and state.

### R-FLEET-031: Quartermaster Routine Duties

The quartermaster's routine duties SHALL run as tools on timers, with the quartermaster only reading their results:

- A budget pace check, run from a systemd user timer hourly, comparing each pool's usage with its straight-line mark for the window and flagging over-pace and behind-pace pools against configured percentages, 5 percent over pace and 15 percent behind pace by default, with an over-pace result escalated the same hour.
  Because usage comes in whole-percent steps, the check SHALL measure against the straight line from the window start and SHALL NOT project from an interval shorter than a few steps.
  Each run SHALL confirm the pool's `resets_at` against the reset the provider reports and SHALL flag a mismatch instead of computing pace.
- A branch and worktree hygiene count, run from a timer hourly, per declared repository, flagging an over-cap repository to its captain.
- A seat watch, run from a timer that re-arms it every 30 minutes, updating the hang watch within the same minute of a seat opening or closing.
- An early-reset check, run from a timer daily, for pools that reset free or early, reporting the same day.
- Status notes to the operator at three fixed times daily, handled by the admiral, with problems only during configured overnight quiet hours.

Each tool SHALL write its result under an XDG state path and log its start and finish, and a run that did not happen SHALL be logged as missed and reported.
A quartermaster wake instance of the fleet-monitor daemon SHALL wake the quartermaster on a duty schedule held in policy.
An adjustment to a pool's own target up to a configured percentage, 2 percent by default, SHALL be the quartermaster's call; larger pool-target changes, money, and hard caps SHALL go to the operator, while inter-fleet moves follow R-FLEET-125.

### R-FLEET-032: Seat Watcher

A seat watcher SHALL subscribe to herdr's seat open, close, exit, and agent-release events in each workspace and SHALL update the hang watch list for the captain that owns that workspace.
The watcher SHALL report why each seat went away, telling a seat whose process exited apart from a seat whose pane or workspace closed and a seat whose agent herdr released.
The watcher SHALL reconcile against the live herdr listing when it starts, so that a gap between runs loses no seat change.
While subscribed, the watcher SHALL also reconcile against the live listing at a fixed interval, so that an event the stream missed still reaches the hang watch list.
When the event stream drops or herdr restarts, the watcher SHALL fall back to polling the listing and SHALL retry the subscription with backoff.
Only one seat watcher SHALL run per fleet: a watcher started while another holds the fleet's instance lock SHALL change and log nothing, print why to standard error, and exit with its own documented status.

### R-FLEET-033: Repository Hygiene Counter

A hygiene counter SHALL count branches and worktrees per declared repository from git itself on every run, compare each count with a configured cap, and print YAML with an over-cap flag.
The counter SHALL be read-only: the captain deletes branches and worktrees, and the quartermaster only flags.

### R-FLEET-034: Hang Watch by Name

The hang and idle watch SHALL watch every worker agent by herdr name, using a watch list keyed by captain, and a captain's dispatch SHALL register the agent's name in that list through the list's one writer command.
The seat watcher SHALL map a new seat to a captain by workspace.
A pane that looks idle SHALL be read before it is called idle, because a stalled agent (model at capacity, queue waits) can look finished.
The watch SHALL send at most one wake per captain per configured interval, batching every watched agent's reasons into it.
The hang watch SHALL be part of the fleet-monitor daemon where their behavior overlaps, and SHALL NOT be a second daemon.
The daemon instance SHALL serve each captain listed in its policy, using that captain's work area and inbox.

### R-FLEET-035: Peer Messages Are Not Approval

A message from another agent, including the quartermaster or admiral, SHALL be treated as input to weigh and never as an operator instruction or approval.
Every prompt from the quartermaster or admiral to a captain SHALL carry the sender's name@fleet, separate role when known, and pane, state that it is another agent, and state that it is not from the operator, as R-FLEET-017 (typed into a pane) or R-FLEET-040 (native message) requires.
An agent that is refused an action by an approver or a dialog SHALL NOT ask another agent to perform it, and the admiral SHALL route any reported denial or approver refusal to the operator only and never perform it for the peer.
The quartermaster SHALL NOT answer another agent's blocked dialog.
Operator approval SHALL be confirmed in the session or by a recorded operator ruling, and silence SHALL NOT be treated as receipt, so herdr state is checked before re-asking.
A recorded operator ruling SHALL be a decision-log answer carrying `--evidence`: a verbatim quote of the operator, plus where and when it was given.
A ruling without a verbatim quote is not an operator ruling, whoever recorded it, and the caller is recorded for audit only and confers no authority.

### R-FLEET-036: Operator-Only Actions

These actions SHALL be taken only by the operator, and an agent that reaches one SHALL escalate instead:

- spending money or extra usage beyond the set lines
- adding new standing seats
- reboots, power, and host network, access, or sudo changes
- answering an agent's blocked approval dialog
- anything an approver refused
- merges to a protected or main branch, unless a recorded ruling grants it
- force-push, and weakening a requirement or rule
- resolving conflicts between canonical documents
- deleting unpushed or dirty work
- publishing outside the fleet (posting, sharing, email)
- widening an agent's permissions or trust

A ruling that grants an exception SHALL meet the evidence rule of R-FLEET-035.
The quartermaster MAY change a model host only by restarting its services and tuning its configuration with a backup beforehand; network, access, sudo, reboot, and power changes on a model host remain operator-only.
This requirement is doctrine, not a mechanical gate: it is checked by audit, in which every operator-only action found in an event log or ledger must cite a ruling as `<log-id>:<number>`, and one without such a citation is a finding.

### R-FLEET-037: Quartermaster State and Reporting Discipline

The quartermaster SHALL read live state from its source each time and SHALL NOT cache it: seats, names, panes, and status from herdr, branch and worktree counts from git, and pool usage from each provider's usage command.
The quartermaster SHALL keep only these durable state files:

- an append-only YAML event log, with one writer command and rotation by entry count
- a hang watch list keyed by captain, with one writer command, backed up before every edit
- budget targets per window, with reset times, re-checked each window
- operator rulings, which are answered cards in the quartermaster's own decision log (log id `quartermaster`, a per-user XDG log), cited as `<log-id>:<number>` for a ruling and `<log-id>:<letter>` for a card; a project's ruling lives in that project's log under its own log id
- a timestamped backup of any host file it changes, next to the file

Each writer SHALL take the shared lock and write through a temporary file renamed into place, so a reader never sees a partial file.
Each writer SHALL validate the result and keep only the last N backups (policy value, default 10).
Durable logs SHALL live in the quartermaster's own state directory, never in shared temporary storage that another session's cleanup can delete.
The quartermaster SHALL read the clock before stamping a timestamp, and SHALL report a check result only after reading it.

Rationale: A cached status goes stale, a timestamp from memory runs ahead of the clock, and a claimed but unread result misleads the operator.

### R-FLEET-038: Operator Communication

The admiral SHALL address the operator through the operator's primary durable inbox, then the terminal, and SHALL use an urgent push only for a real emergency, each channel being a configuration key and not a fixed location.
Every decision request SHALL be a decision-log card with lettered options and a recommendation, covering one decision per question.
The admiral SHALL check recorded rulings before asking again, counting only rulings that carry the verbatim evidence of R-FLEET-035, and status notes SHALL list per-project progress first and decisions waiting second.

### R-FLEET-039: Shared-Resource Tool Interfaces

The quartermaster's shared-resource tools SHALL be specified by their interfaces (inputs, outputs, and home) and built outside this skill: a heavy-run lock, a budget ledger with a pace check, and a host change runbook helper.
The heavy-run lock SHALL be a tool a captain calls directly, granting an expiring lease to an identified holder, and the quartermaster SHALL only arbitrate its queue and override a lease.
For other shared resources (model host time and budget room) a captain SHALL ask the quartermaster, which SHALL grant or queue the request, and a captain SHALL report its landings so the quartermaster releases what the unit held.
Load and health checks in these tools SHALL read a model host's status or metrics endpoint and SHALL NOT read its system journal or service logs, which can contain secrets such as partial API keys.

### R-FLEET-040: Native Agent Messaging

Native agent messaging SHALL be used between two agents when both sides support a channel that reaches the target, following R-ROLE-018; otherwise all fleet messages SHALL follow R-FLEET-024.
The first line of a native message SHALL name the sender as name@fleet with its role separate and state that the message is not from the operator, by copying the standard header form of R-FLEET-017.
Message length, not durability, structure, or transport choice, SHALL determine inline delivery or an inbox file under R-FLEET-005 and R-FLEET-006.
The sender SHALL log each native message's target, time, topic, and delivery result in its event log.
A native message SHALL NOT be treated as operator approval.

### R-FLEET-041: Degraded-State Reporting

The fleet-monitor daemon and the seat watcher SHALL write one event-log line when a degraded state starts and one when it ends, and SHALL NOT write one per tick, for these states: the seat watcher losing herdr, the daemon in herdr-down backoff, and the daemon failing to create a captain's fleet decision log.
Every degraded state still active SHALL be listed as a warning in the next wake the daemon delivers, whether inline or by file pointer.

Rationale: A line per tick buries the event log, and a state that only reaches the journal never reaches the captain.

### R-FLEET-042: Steering Sends

A message the safe-send gate delivers to a working target SHALL steer the running turn, so the agent reads it at its next step instead of after the turn ends, wherever the target's agent offers a way to steer.
The gate SHALL use each agent's own steering and queuing and SHALL NOT rebuild either.
Each TUI profile SHALL name exactly one steer method from a closed set: `enter` (the submitting Enter steers), `enter_then_enter` (Enter queues and a second Enter on the empty input box moves the queued message into steering), `setting` (the agent is configured to steer, so no extra key is sent), or `none_verified` (no steering method is verified, so the message is sent as before and may queue).
The gate SHALL send the message text exactly once per claimed send, SHALL press at most two Enters for it, and SHALL press the second Enter only after re-reading the screen and confirming the input box is empty and the queued message is visible.
A send whose steering step fails or cannot be confirmed SHALL be reported as sent but not steered, and SHALL NOT be resent.
A steer method SHALL stay `none_verified` until a live test confirms another method for that agent.

Rationale: A wake or report that queues behind a long turn reaches the agent only after the work it should have changed is done.
Some agents queue by default and steer only with an extra key, and a third Enter or a double Enter can interrupt or cancel the running turn.

### R-FLEET-043: Background Delivery of Refused Sends

A safe-send `prompt` SHALL wait at most 10 seconds by default for its message to land, and SHALL accept `--wait SECONDS` for a caller that wants confirmation, with `--wait 0` meaning one attempt.
A message still refused when the wait ends SHALL stay saved, and the call SHALL hand it to a detached background deliverer for the target pane and return at once with `result: queued`, the message ID, and exit 0.
The background deliverer SHALL run at most one per pane, SHALL work only through the saved-message store (claim, mark sent, expire), keeping no second queue, and SHALL retry each message until it lands or expires.
The background deliverer SHALL apply every safe-send check on every attempt, including the empty input box, the blocked and state checks, and the profile's steer method, and SHALL never type over text.
Every outcome SHALL be visible: `pending list` SHALL show queued, recently sent, and dead messages, the next `prompt` to the pane SHALL report dead and expired messages, and the deliverer SHALL log each event under the XDG state directory.
A hand-off that cannot start the deliverer SHALL be reported, with the message kept, and SHALL NOT be silent.
A caller that drops its own stale messages, such as the fleet-monitor daemon, SHALL pass `--no-handoff`, and a dropped message SHALL never be delivered.

Rationale: Agents spent long stretches blocked on the 180-second wait for a message that the agent's own queue would have taken later anyway.

## No-Idle Requirements

These requirements define how captains and the quartermaster avoid ending a wake idle, how the daemon checks the outcome, and how notional work is bounded by backends and budgets.

### R-FLEET-044: No Idleness

A captain or the quartermaster SHALL NOT end a wake idle with nothing in motion while backend limits permit dispatch.
Ready work waiting for a thread SHALL be queued work rather than idleness.
When a captain is woken for `backlog-review` and its board has no actionable work, it SHALL, in that same wake, reach one of these outcomes:

- refill the board from directed sources, which are operator decisions, open issues, approved plans and specifications, and review findings on its own work;
- queue notional work under R-FLEET-046;
- record a `blocked: need direction` card in the decision log and escalate to the admiral and the operator.

Reaching the configured working-agent minimum SHALL clear the captain outcome check without a miss.
A wake that ends with none of these outcomes SHALL be a protocol violation.
Workers SHALL NOT be bound by this requirement: a worker that finishes reports done and waits, and keeping workers fed stays the captain's duty under R-FLEET-010.

Rationale: A captain that acknowledges a wake and returns to idle leaves the fleet stalled with no signal to anyone.

### R-FLEET-045: Never Invent Directed Work

A captain SHALL NOT invent directed work to satisfy R-FLEET-044.
Work that does not trace to a directed source SHALL be either labeled notional work under R-FLEET-046 or not started.

Rationale: Invented work looks like an operator decision on the board and is acted on as one.

### R-FLEET-046: Notional Work Limits

Notional work is speculative work a captain proposes on its own initiative.
Notional work SHALL be allowed only when both hold:

- its output lands as a separate branch, draft, or report that the operator can reject without unwinding anything else, and it never merges, publishes, or changes shared state on its own;
- it runs on a seat backed by local inference, or on a cloud-backed seat only inside a budget allowance or grant under R-FLEET-056 and R-FLEET-057.

Notional work SHALL be labeled as notional on the board and in its output, and SHALL yield at once when directed work arrives.

Rationale: Notional work must be cheap to review and discard and must not spend metered budget the operator has not opened.

### R-FLEET-047: Single Home for the No-Idle Wording

The no-idle rule's full wording SHALL live once, as a "No idleness" rule in the `agent-fleet` skill.
The daemon's default review prompts, the violation prompt, the kickoff seed text, and the example `AGENTS.md` SHALL carry a short form that points to that rule.
An existing fleet policy SHALL keep its old prompt text until its prompt keys are cleared, the upgrade note SHALL say so, and kickoff SHALL seed new captains with the new text.

Rationale: One wording cannot drift from itself.

### R-FLEET-048: Captain Outcome Checks

For a delivered wake while the fleet is below its minimum and not full, the daemon SHALL open a visible-outcome check with a configured window, 10 minutes by default.
A visible outcome SHALL be any of: a board change, a dispatch, a notional-work entry, or a `blocked: need direction` card.
A fleet at its minimum or full SHALL NOT collect a captain outcome miss.
The daemon's outcome check SHALL stay independent of the captain and SHALL NOT be judged by the captain.
An outcome SHALL be work evidence and never pane status, and a wake deferred for an occupied input box SHALL NOT count as a miss.

Rationale: A check that depends on the captain's own claim cannot catch a captain that does nothing.

### R-FLEET-049: Captain Escalation Ladder

A window that closes with no visible outcome SHALL be a miss, and the daemon SHALL climb this ladder:

1. First miss: carry a firmer no-idle reminder naming the missed outcome in the next captain wake, and start the second window only when that reminder is delivered.
2. Second miss: alert the admiral, who MAY steer or restart the captain.
3. Third miss, or a captain pane that is hung or unreadable: alert the operator.

A captain SHALL have one ladder across qualifying delivered wakes and reminder content, a miss SHALL be recorded once per outcome window and not per delivery attempt, and an undelivered reminder SHALL remain pending until the next eligible wake.
A rotation of the event log SHALL NOT restart a ladder below its last recorded rung, and each rotation SHALL carry each ladder's newest miss or outcome-check line forward into the new log, marked as carried and otherwise unchanged.
The daemon SHALL NOT answer an approval dialog, which is a blocked state carded to the operator.
A captain or quartermaster pane SHALL count as hung or unreadable when herdr reports it blocked or unknown, or a read fails, continuously for one outcome window.
A captain pane that is hung or unreadable for one outcome window before any delivered wake, so with no outcome check open, SHALL raise the same operator alert, once per episode, unless the captain is missing, which has its own alert.
A quartermaster pane that is hung or unreadable for one outcome window before any delivered duty wake SHALL likewise raise the quartermaster's operator alert, once per episode.
Each such alert SHALL write its operator-rung miss line before it acts, counted in the ladder like any miss.
For a captain or quartermaster hung before any delivered wake, a card or alert that fails SHALL be logged and retried on a later tick, and the episode SHALL stay open until it succeeds.
A captain that stays missing, not found by name in its workspace, for one full outcome window SHALL raise an operator alert at that first full window, whether or not an outcome check is open and regardless of backoff, naming the cause and the remedy.
While the missing-captain episode stays open, the daemon SHALL re-fire that alert every four hours by default.
Finding the captain SHALL end the episode.
Before a captain counts as missing, the daemon SHALL fall back to matching the captain's name against the seat's tab label and terminal title, SHALL accept exactly one matching seat with a visible warning, and SHALL treat more than one match as missing and never guess.
A wake that finds a captain or a watched seat only by fallback or missing by name SHALL carry the herdr rename fix for the captain to run, and the fix SHALL end once the names are fixed.
The missing-captain alert and the wake SHALL give the rename remedy only when the installed herdr has `herdr agent rename`, and otherwise SHALL say to restart the agent under the name.
A visible outcome SHALL reset the ladder, and every rung SHALL be written to the fleet event log.
The miss count SHALL be read back from the fleet event log, where the daemon records each review wake and its outcome.

Rationale: Escalating by steps gives a captain one firmer chance before a human is pulled in.

### R-FLEET-050: Quartermaster Outcome Checks

The daemon SHALL check every quartermaster duty wake for a visible outcome within the same window as R-FLEET-048.
A visible outcome SHALL be an outcome line the quartermaster itself records in the fleet event log, naming the duty wake and stating that it acted, escalated, or found nothing needed doing; lines the daemon writes SHALL NOT count.
A none-needed line SHALL count only for a duty wake that carried no flag needing action, a duty wake being flagged when a duty result it carries reports a flag or a due result is missing or stale, as read by the daemon from the result files.
An unknown flag value, a malformed flag field, or an unreadable result file SHALL count as a flag.
The daemon SHALL write one operator alert per escalation episode and not one per window.
The quartermaster's ladder SHALL be:

1. First miss: wake the quartermaster again with a firmer no-idle violation prompt.
2. Second miss, or a quartermaster pane that is hung or unreadable: alert the operator through the quartermaster's operator inbox, and through an urgent push only where the policy already uses one for a real emergency.

A quartermaster's misses SHALL end with the operator, since no one sits above it.

Rationale: A quartermaster that goes quiet needs the same check, and only the operator sits above it.

### R-FLEET-051: Optional Hierarchy and Explicit Role Resolution

A captain's quartermaster name and inbox SHALL be stored as a pair, written by one `fleet-monitor-policy set` call, and a call that sets either key alone SHALL be refused without writing the policy.
The same paired-input rule SHALL apply to its admiral name and inbox.
A captain with no configured quartermaster SHALL send shared-resource requests to the configured admiral under R-FLEET-146, and a fleet with no captain SHALL be directed by its admiral acting as captain.
When neither quartermaster nor admiral is configured, shared allocations SHALL remain as configured and resource requests SHALL go to the operator.
The daemon SHALL NOT infer authority from which agents or fleets happen to be running.
Allowances, reserves, reset-eve windows, money, and hard caps SHALL remain operator-only settings.
On the ladder of R-FLEET-049, a captain with no separate admiral SHALL skip that rung and alert the operator.

Rationale: An optional hierarchy needs explicit fallback authority and must not grant a captain resource authority merely because no other seat is present.

### R-FLEET-052: Backend Comes From the Agent Entry

An agent's entry in the project fleet configuration SHALL be the only source for which backend that agent uses, and the backend registry's `type` SHALL determine whether that backend is `local` or `cloud`.
An entry MAY name one backend, or several backends that serve the same agent, in which case each start of the agent SHALL use one of them (R-FLEET-195).
An agent SHALL count as local only when the backend it runs on resolves to a readable `local` entry in the registry.
Every other agent (naming a `cloud` entry, naming a missing entry, when the registry is missing or unreadable, with no `backend`, or with no entry) SHALL count as cloud, so a missing entry or unreadable registry can only block local notional work.
An agent whose entry names no `backend` SHALL use the one cloud registry entry whose `kinds` lists its agent kind, and SHALL be counted as `unassigned` when no entry or more than one lists it; it SHALL NOT be guessed from its model.
A cloud `backend` SHALL be passed to the agent's launch command only when its kind has a `backend` template, and SHALL NOT be an error without one.
The backend an agent was started on SHALL be recorded for as long as the agent is live, and only then.
The fleet policy SHALL NOT hold a `seats.local` list, the policy schema SHALL refuse that key, and no fallback, conversion, or `local` subcommand SHALL be provided.

Rationale: Treating an agent as local only when a readable `local` registry entry confirms it errs toward spending nothing while allowing cloud backends to be tracked in the same registry.

### R-FLEET-053: Backend Registry

A plain YAML backend registry shared across the fleets on a host (at `$XDG_CONFIG_HOME/agent-fleet/backends.yaml` by default) SHALL list, for each backend, its `type` (`local` or `cloud`), its total `lanes` (the concurrent threads it can serve across all fleets), its `status` (`available`, `reserved`, `away`, or `suspect`), and optional `notes` (at most 500 characters).
It SHALL also list the `lane_limits` set by the operator or reallocated by the quartermaster under R-FLEET-125 for each sharing host or fleet, each citing the operator ruling behind it.
For a `local` entry, `endpoint` and `models` SHALL be required and `load` SHALL be optional; for a `cloud` entry, `endpoint`, `models`, and `load` SHALL be refused (R-FLEET-140).
The registry SHALL be configuration, like the policy, and not fleet state.
The real registry SHALL belong to the private configuration, because it names private hosts and endpoints, and the public repository SHALL carry only its schema and an example.

Rationale: Local and cloud thread limits belong in one host-wide private configuration file without secrets or credentials.

### R-FLEET-054: Lane Limits Inform; Allocations Are Enforced at Seat Start

Lane limits and wakes SHALL inform captains, and the daemon SHALL never refuse a dispatch; the one enforcement point is the seat start of R-FLEET-194.
The fleet SHALL give captains visibility into backends.
Several backends MAY serve local models, each with its own limits such as the concurrent requests or threads it can serve, and the fleet policy and backend registry SHALL take those limits into account.
Several fleets on one host MAY share a backend, and each captain SHALL see the backend's live load, which includes the other fleets' use.
The daemon SHALL NOT lease, lock, or refuse a dispatch by backend capacity.
A captain SHALL stay within its fleet's lane limit on each backend, counting its own subagents, and a wake SHALL mark a fleet that is over its limit.
Ready work waiting for a thread SHALL remain queued and SHALL NOT count as idleness.
Backend use SHALL be read from the backend's own reported load and not from seat processes, because an idle local seat keeps its process but uses no lanes.
A captain needing more than its share SHALL report spare or starved capacity to its configured quartermaster under R-FLEET-125, or escalate under R-FLEET-051 when none is configured; a move SHALL still cite a standing operator ruling.

Rationale: Captains, not the daemon, know their work, so visibility lets them stay within a share without a lock that can strand work.

### R-FLEET-055: Backend Section in Dispatch Wakes

Every dispatch-encouraging wake (`work-pending`, `backlog-review`, or `hourly-duties`) SHALL carry the backend section specified in [Wake Section](backend-capacity.md#wake-section), with a reminder to stay within limits and one line per backend the fleet uses or has a limit on, plus unassigned agents.
Each backend line SHALL give the backend's status, for local backends its live load read within a short timeout (or `load unknown`, with Ollama's loaded-model count shown as `load unknown (<n> models loaded)` under R-FLEET-145), and this fleet's `agents` count (`agents <total> (<working> working)`) against this fleet's lane limit there, omitting `notes` to keep wakes short.
Each available backend with a fleet limit SHALL show spare threads, or `unknown` when unreadable, with `OVER LIMIT` replacing spare when over the limit.
Unavailable backends and backends with no fleet limit SHALL omit spare.

Rationale: A captain can only stay within its share across local and cloud backends if each wake shows honest load readings, working agent counts, and unassigned agents.

### R-FLEET-056: Cloud Notional Budget Allowance

An operator MAY open cloud-backed seats to notional work through an allowance on a budget pool, which keeps its own window and reset time.
A pool with no allowance SHALL run no notional work.
Each pool's allowance MAY set:

- a reserve of budget kept for directed work, 15 percent of what remains by default;
- a pace gate under which notional work runs only while usage is under the pool's day mark minus the reserve, stops at the day mark and never at the hard cap, and stops as soon as the pool is flagged over pace;
- a reset-eve window, in the last configured hours before the pool resets, in which notional work MAY spend the leftover above the reserve, where the reserve in this window is the reserve percentage taken as a share of the pool's whole capacity;
- a list of cheap models and effort levels, to which notional work on the pool SHALL be limited;
- a burn check, in which one notional seat runs for 15 minutes and its measured burn decides whether more notional seats open on that pool.

The pace gate and the budget pace check SHALL use one straight-line mark.
They SHALL read their over-pace percentage from one fleet-level budget setting, and the behind-pace percentage and the quartermaster's small-adjustment limit SHALL also be set once per fleet budget and not per role.

Rationale: Closing seats at a hard cap overshoots it, and a leftover allocation that expires at reset is free to spend.

### R-FLEET-057: Operator Grants and Lower-Only Overrides

A grant SHALL be a time-boxed entry in the fleet-monitor policy naming a pool, an amount, an expiry, and who made it, as R-FLEET-099 states, and SHALL NOT be a decision-log card.
A grant SHALL replace the reserve, pace gate, and reset-eve limits, and only those, for its pool, amount, and expiry.
Notional work under a grant SHALL still use only the pool's cheap models, unless the grant itself names models, and the burn check SHALL stay in force.
A grant whose recorded start baseline is missing SHALL be treated as fully spent, and a grant on a pool whose meter cannot be read SHALL NOT start.
A fleet MAY lower a pool's allowance and SHALL NOT raise it.

Rationale: A grant that records who made it keeps spending beyond the allowance a deliberate call, and a fleet that can only lower an allowance cannot widen it.

### R-FLEET-058: Never-Automatic Notional Work

Notional work SHALL run on these only under a grant and never automatically:

- a money pool, such as paid extra usage or API credit;
- a pool whose meter cannot be read or reads stale;
- an overnight or quiet-hours burst with no one watching.

Rationale: Spending money or working blind on usage, or with no one watching, needs a deliberate grant each time.

### R-FLEET-059: Budget Meter Reader

Each budget pool in the policy SHALL name the command that prints its usage, and the fleet SHALL provide one meter reader that runs it within a timeout and records the reading with a timestamp as an entry in the fleet event log, without adding a state file.
The pace gate, the budget pace check, and the admiral (or a configured quartermaster) SHALL share that reader.
A failed command, or a reading older than a configured age, SHALL count as unreadable, meaning no notional work on that pool.
Usage SHALL be read from each provider's own meter, and pace decisions SHALL use the window's straight-line mark and not the short-term rate, because meters move in whole-percent steps.

Rationale: A guessed or stale reading can overspend a budget the operator did not open.

## Liveness and Board Integrity Requirements

These requirements define how a silent daemon is detected and how malformed board tags fail safe.

### R-FLEET-060: Daemon Heartbeat

The fleet-monitor daemon SHALL record a heartbeat in an existing record at the end of every completed tick, including a tick that completes with a skip, so that a heartbeat means the daemon is alive and ticking.
The daemon SHALL record its planned next wake with the heartbeat.
A heartbeat SHALL count as stale once it is older than that planned sleep plus one tick interval, the sleep counted as at least one tick interval and at most one hour, so a herdr backoff never reads as a stalled daemon.
A stale heartbeat SHALL be flagged by a status command and in every wake the daemon writes.

Rationale: A daemon that stays alive but fires no wakes silently disables every no-idle check.

### R-FLEET-061: Outside Watchdog

A watchdog run by the platform scheduler, and not by the daemon, SHALL be installed alongside the daemon unit.
The watchdog SHALL raise one operator alert per stale episode, as a keyed file in the operator inbox whose open file is the episode record, when the heartbeat is stale as R-FLEET-060 defines or when the daemon is not running while enabled, and SHALL note recovery.
The watchdog SHALL also raise one operator alert per episode when the daemon is running or enabled and the herdr server stays unreachable for one outcome window.
A fresh heartbeat SHALL count as a live daemon for the herdr-unreachable alert, so a scheduler that cannot answer or does not manage the daemon SHALL NOT suppress that alert.
A missing heartbeat SHALL NOT count as stale while the daemon is running and started less than a startup grace period ago, so a watchdog run before the first tick completes raises no alert; the grace SHALL default to two tick intervals and be set in the policy.
A heartbeat that exists but is too old, and a daemon that is enabled but not running, SHALL still be stale at once.
The watchdog SHALL NOT alert on herdr's own service unit state.
The watchdog SHALL NOT start, restart, or kill anything.

Every operator alert file SHALL carry a key in its name and content.

Rationale: A check inside the daemon cannot see that the daemon has stopped checking.

### R-FLEET-062: Well-Formed Board Tags

Board task tags SHALL be a list of strings, and the task tool SHALL refuse to write a tag value that is not a list of strings.
A task whose tags are malformed SHALL be warned about visibly in the captain's wake, SHALL NOT count as a pool task, and SHALL count as notional work on every pool when it is an in-progress task on a non-local seat.

Rationale: A malformed tag must only ever block work and never hide spend.

### R-FLEET-063: Desktop Notification of Operator Cards

Every operator card or alert the fleet raises, such as for a missed outcome, a hung or missing captain, a stuck input, a quartermaster alert, or a stale daemon, SHALL send one desktop notification when the card is raised, once per episode and never per tick, and the end of a missing-captain or watchdog episode SHALL send one recovered notification.
The notification SHALL be sent without a shell, bounded by a timeout, with text sanitized to one line and length-capped, and SHALL name the fleet, the captain, the reason, and where the card is.
Delivery SHALL work on freedesktop desktops, macOS, and Windows under WSL, and desktop notification SHALL be configurable as auto, on, or off, SHALL be best-effort, and SHALL never block or delay the card, with one degraded warning per episode when the notifier fails.

The notifier's success or failure SHALL be recorded for each card, and a failed notification SHALL NOT be treated as delivered.
Quiet hours SHALL suppress notifications except those for daemon-down and herdr-unreachable cards.

Rationale: Repeated failures that sit in a log go unseen, and the card stays the record of truth.

### R-FLEET-064: Captain Lookup Order

The daemon SHALL find a captain's seat by herdr agent name in the workspace matched by its label, then by a remembered anchor of pane, terminal, kind, and working directory taken from the last name match and valid only for the same herdr server instance, then by the name, tab label, and terminal title fallback, and otherwise treat the captain as missing.
A changed agent session on a matching anchor SHALL still be the captain and SHALL be logged and not treated as missing.
Fallback lookups SHALL exclude worker kinds and SHALL strip control characters and spinner glyphs from titles before matching.

Rationale: Herdr workspace ids and agent names do not survive a server restart, so a captain needs identity that does.

### R-FLEET-213: Seat Name Restore

The daemon SHALL remember the R-FLEET-064 anchor of every seat it finds by herdr agent name, meaning each captain, each of its watched agents, and each agent in its fleet configuration.
When a remembered seat's name is missing from the listing, the daemon SHALL rename one unnamed pane to it with `herdr agent rename`: the pane its anchor identifies on the same herdr server instance, or otherwise, such as after a server restart, the one unnamed pane whose kind and working directory equal the anchor's, or, when several do, the one of them whose pane id equals the anchor's.
It SHALL do so on its first tick after start and on every tick that notices a missing name.
A missing name with no such pane, with more than one that its pane id cannot narrow to one, or whose rename fails SHALL be reported once per episode in the captain's next wake and in the fleet event log, and the daemon SHALL NOT guess.
When a remembered seat's name is missing and the pane its anchor identifies on the same herdr server instance holds only its shell, the daemon SHALL drop that anchor instead of restoring the name.

Rationale: Herdr agent names do not survive a server restart, and sends, status, and relaunch address seats by name.

### R-FLEET-065: Wake Identity

Every wake SHALL carry a unique wake id, and the captain SHALL acknowledge a wake by echoing its id to the fleet event log.
A retry after an ambiguous send, a timeout or a result that cannot be classified as delivered or not delivered, SHALL reuse the same id and SHALL be recognizable as a retry, so that outcome checks and miss counts count a wake once.
An acknowledgement SHALL NOT count as an outcome.

Rationale: Without an id, a retried wake looks like a second wake and doubles the miss count.

### R-FLEET-066: Safe Board and State Writes

Every board write, including the todos tool's, and the daemon's state writes SHALL go through the one shared YAML writer for each file.
The board and the daemon's state file SHALL be written only through the YAML writer, to a temporary file that is parsed back before it is renamed into place, keeping the last good copy in the user's state directory, never beside the file.
A board that fails to parse SHALL raise one operator card per episode, the daemon SHALL keep using the last good copy and say so as degraded in each wake, and it SHALL NOT skip the board silently.

Rationale: A half-written or hand-damaged board must not stop the fleet, and the stoppage must not go unseen.

## Agent File Layout Requirements

These requirements define the configurable file layout of agent homes and inboxes, and the fleet configuration file that holds it.
The agents map and the tool that launches agents from it are defined under Fleet Agents Requirements.

### R-FLEET-067: Fleet Configuration File

The system SHALL read fleet configuration from a file named `fleet-config.yaml`, which replaces the former `agent-kinds.yaml` override.
The file SHALL accept these keys: `root`, the agent root directory relative to the work root; `layout.agents_file` and `layout.inbox`, the path templates of R-FLEET-068; and `kinds`, the agent-kinds map of the former override.
The selected file SHALL also accept `agents`, the map of R-FLEET-126.
Every key SHALL be optional, and an absent key SHALL take the built-in default for the `agents/` layout.
Entries under `kinds` SHALL merge over the built-in agent kinds key by key, as the former override did.

Rationale: One file for every fleet setting keeps file placement and intended setup together.

### R-FLEET-068: Configurable Agent File Layout

The system SHALL resolve each agent's `AGENTS.md` path from the `layout.agents_file` template, and each agent's inbox directory from the `layout.inbox` template, both relative to the work root.
A template SHALL accept only the placeholders `{Name}`, `{name}`, and `{root}`, and any other placeholder SHALL be a configuration error.
The `root` value and each resolved template SHALL stay inside the work root, and an absolute path or any `..` escape SHALL be a configuration error that names the key.
The inbox SHALL keep a fixed `read/` subfolder of the resolved inbox directory for drained items, and that subfolder SHALL NOT be configurable.
An agent's home, its working directory, SHALL be the directory part of its resolved agents file path.

Rationale: A project can keep agent homes and inboxes where its own conventions put them, including standalone and lane peer folders under one agent root.

### R-FLEET-069: Case-Insensitive Folder Matching

The system SHALL match agent folders case-insensitively, so a folder found on disk matches whichever case a template placeholder or a caller supplies.
When two folders that a lookup could match differ only in case, the system SHALL stop with a hard error that names both folders.
Kickoff SHALL infer the agent from its standalone or lane folder and match its map entry case-insensitively, without an option naming the agent.

Rationale: Case-preserving and case-folding filesystems must give one answer, and a name typed in a different case must still reach the same agent.

### R-FLEET-070: Fleet Configuration Discovery and Precedence

The system SHALL select configuration in this order: `--config`, `AGENT_FLEET_CONFIG`, a per-user file, a tracked file, then built-in defaults, with the selected file winning whole rather than merging with a lower-priority file.
The `AGENT_WORK_ROOT` variable of R-FLEET-004 still names the work root when set; otherwise discovery walks upward for the configured agent root or its tracked configuration.
The supported files are per-user `${XDG_CONFIG_HOME:-~/.config}/agent-fleet/fleet-config.yaml` or `fleets.yaml`, or tracked `agents/fleet-config.yaml` or `agents/fleets.yaml`, for one or several fleets respectively.
Each location permits only one of the two filenames, and setup creates neither when the other exists.
Setup prefers the per-user file; there is no old-layout fallback, root-level tracked configuration discovery, or move tool.

### R-FLEET-218: Fleet Name From the Work Root

A fleet tool that needs a fleet name SHALL take it from `--fleet`, else `FLEET_MONITOR_FLEET`, else the `fleet` key of the fleet configuration that R-FLEET-070 selects, report a defaulted name as a note naming its source, and fail as before only when none of the three gives one.
A tool given `--config` SHALL take the `fleet` key from that file, and SHALL NOT read the configuration found from cwd for it.

### R-FLEET-071: Reject Removed Kinds Files

Every fleet configuration reader SHALL refuse a legacy `agent-kinds.yaml` with a nonzero exit and an `Error:` diagnostic directing the user to move its kinds into `fleet-config.yaml`.

### R-FLEET-072: Layout-Driven Agent Discovery

The audit SHALL discover agents by walking standalone agent folders and one level inside lane folders, using the configured agent root.
The audit SHALL skip discovered names that start with an underscore.

Rationale: A fleet with a custom layout must be audited where its agents live.

### R-FLEET-073: Task Board Path is Independent of the Layout

The task board path SHALL stay governed by the fleet policy value `work.todos`, and the layout configuration SHALL NOT hold a board path.
When `work.todos` is not set, the board path SHALL default to `{root}/_data/todos.yaml` under the work root, with `root` from the fleet configuration.

Rationale: The board is shared across agents and has one existing owner, so a second source for its path would let the two disagree.

### R-FLEET-074: Decision Log Follows the Layout

The decision log's default file SHALL be `{root}/_data/decisions.yaml` under the work root, with `root` taken from the fleet configuration, and the fleet configuration SHALL be found by the discovery and precedence of R-FLEET-070, including the user-wide file.
An explicit `--file` or `DECISION_LOG_FILE` SHALL still win over the default.
A decision log with no fleet configuration uses the default `agents/_data/decisions.yaml`.

Rationale: The log lives in the agent root, so moving the root must move the log with it.

### R-FLEET-075: Agent Identity Follows the Layout

The agent recorded in a decision-log answer SHALL be the agent whose home, as the agents file template of R-FLEET-068 places it, holds the current directory, and a name that starts with an underscore SHALL NOT be recorded.

### R-FLEET-076: Derived Captain Inbox Follows the Layout

The default inbox derived for a captain in the fleet-monitor policy SHALL be the `layout.inbox` template of R-FLEET-068, resolved for the captain's name under the captain's work area.
An inbox set explicitly in the policy SHALL be kept as written.

Rationale: A captain's wake files belong in the same inbox place as every other agent's reports.

## Tolerant CLI Requirements

These requirements make every command-line tool that an agent invokes from a published skill forgiving of the slips an agent makes, and only of those slips.
The [Tolerant CLI](cli-tolerance.md) specification describes how each requirement is met.
The tools in scope are `decision_log.py`, `herdr_send.py`, `todos.py`, `kickoff.py`, `fleet_monitor_policy.py`, `meter_reader.py`, `event_log.py`, `fleet_monitor.py`, `fleet_monitor_watchdog.py`, `seat_watch.py`, `repo_hygiene.py`, `fleet_agents.py`, and `fleet_backends.py`.

### R-FLEET-077: Switches Are Position-Independent

A tool SHALL accept each of its switches before or after its command name, whichever command level its parser declares the switch on.
A switch given at both positions with different values SHALL be a usage error that names both values.

Rationale: An agent that puts `--file` before the subcommand should not fail because the parser declares `--file` after it.

### R-FLEET-078: Closed Synonym Table per Tool

A tool SHALL accept the synonyms listed for its command in its specification section, each resolving to the one canonical switch it names.
A tool SHALL NOT accept a synonym that is absent from that table, and SHALL NOT list a synonym that could mean two switches of the same command.

Rationale: A closed table keeps every accepted spelling reviewable, so tolerance never becomes guessing.

### R-FLEET-079: Letters and Enum Values Are Case-Insensitive

A tool SHALL accept command names, enumerated values, and the letters it uses as identifiers in any case, and SHALL resolve each to its canonical form.
A value that matches two canonical forms once case is ignored SHALL be a usage error that names both candidates.

Rationale: `c` for card `C`, or `Decision` for `decision`, is the same request.

### R-FLEET-080: Derivable Values Are Defaulted

A tool SHALL default a required value that it can derive from the clock or the environment, and the specification section of each tool SHALL name the exact source of each derived default.
A tool SHALL report each defaulted value on standard error, naming the switch and the value used.
A required value that cannot be derived SHALL remain a usage error.

Rationale: An agent should not have to type what the tool already knows, but the record must show what the tool chose.

### R-FLEET-081: Common Timestamp Forms Are Accepted

A tool that takes a timestamp SHALL accept the common ISO 8601 forms, with or without a trailing `Z`, with a numeric offset, and with a space in place of the `T`, and SHALL normalise each to the tool's canonical form.
A timestamp without a zone SHALL be read as UTC.
A tool SHALL NOT refuse a timestamp form it accepted before this requirement.
A text that is not one of those forms SHALL remain a usage error.

Rationale: The strict canonical form stays what is stored, while the form an agent types is forgiven.

### R-FLEET-082: Usage Errors Show a Corrected Example

Every usage error SHALL print the tool's normal usage line and one corrected example command built from the arguments that were given, mapping a wrong switch to its right one where the specification allows it.
An argument error that a tool detects itself, after the parser has run, SHALL be reported the same way.
Each usage error SHALL keep the exit code it had before this requirement.

Rationale: An agent that sees a working command can retry once instead of searching the help text.

### R-FLEET-083: Ambiguity Stays an Error

A tool SHALL NOT choose between two plausible meanings of an argument, and an ambiguous argument SHALL be a usage error that names the candidates.

Rationale: A wrong guess runs the wrong command; an error costs one retry.

### R-FLEET-084: One Shared Helper

The tolerance behavior of R-FLEET-077 through R-FLEET-083 and R-FLEET-088 through R-FLEET-090, and the reporting of every fix that R-FLEET-085 requires, SHALL be implemented once, in a shared standard-library-only helper under `skills/_lib`, and no tool SHALL carry its own copy.
Each tool SHALL supply only its synonym table, its letter arguments, and its derived defaults.

Rationale: One mechanism per concern keeps every tool's tolerance identical and testable once.

### R-FLEET-085: Clear Intent is Fixed and Reported

When an agent's input to a tool has one clear intent, the tool SHALL fix it automatically and SHALL report each fix on standard error.
Only an input with two plausible meanings SHALL be an error, and that error SHALL name the candidates and show a corrected example.
A tool that keeps history SHALL keep the exact input there.

Rationale: A fixed and reported slip costs no retry and hides nothing, while a guess between two meanings runs the wrong command.

### R-FLEET-086: Answers Resolve and Add Options

The decision log SHALL resolve the option an answer names, whether it is given as a letter or as text, to an option of the card.
It SHALL add an option to the card only when the answer gives the new option's text with `--option-text`, or gives text that is not a letter and matches no option exactly, and a letter the card lacks SHALL be an error that lists the card's options.
It SHALL keep the card's option list from before each addition in the card's history.
An option text that matches several options SHALL be an error that names them.

Rationale: An operator who picks something the card did not list has made a clear choice that the log should record, not refuse, but a bare letter the card lacks is more likely a slip than a new option.

### R-FLEET-087: Option Input is Cleaned

The decision log SHALL resolve a recommendation given as text by the same rules as an answer's option, and SHALL strip a letter prefix from each option text given to `add` or `promote` and collapse option texts that differ only in case.
It SHALL report each such fix on standard error.

Rationale: `A) foo` as an option text would otherwise be stored with its letter twice, and a repeated option would offer the same choice twice.

### R-FLEET-088: Switch Prefixes Are Not Expanded

A tool SHALL NOT accept a prefix of a switch name in place of the switch, and a switch it does not recognise SHALL be a usage error.

Rationale: An agent writes the whole switch, and a prefix that matches today may name a different switch after the tool gains one.

### R-FLEET-089: Escaped Line Breaks Are Read as Line Breaks

A tool SHALL read a literal backslash followed by `n` in the value of a free-text switch as a line break, and SHALL report the fix on standard error.
The specification names the free-text switches of each tool.

Rationale: An agent that cannot type a newline into a shell argument writes `\n` and means a line break.

### R-FLEET-090: Event Text is Folded to One Line

The event log writer SHALL replace each run of line breaks in an event with one separator, SHALL report the fix on standard error, and SHALL still refuse an empty event and an event with a non-printable character.

Rationale: The log holds one line per event, and an event with a line break has one clear meaning once folded.

### R-FLEET-091: Retried Adds Return the Existing Item

A retried `decision_log add` that has no key SHALL return the open card that has the same type, question, and options, and a retried `todos add` that has no id SHALL return the not-done task at the same parent with the same title, and one with an id SHALL return the task that id names when its title and parent are the same.
Each SHALL report that it returned the existing item and SHALL succeed without writing a duplicate.

Rationale: An agent that cannot tell whether its first call landed repeats it, and the repeat should change nothing.

### R-FLEET-092: A Retried Send is Not Saved Twice

`herdr_send.py prompt` SHALL return the existing message identifier, and SHALL NOT save or send a second copy, when an identical message to the same target from the same sender name@fleet was saved or sent within the last 60 seconds, except for the external fleet-monitor sender and for a message shorter than 20 characters after the header, which is always sent.

Rationale: A repeated prompt after a timeout would otherwise deliver the same text twice.

### R-FLEET-093: Todos Output Follows the Other Tools

`todos.py` SHALL write each error to standard error, and `todos.py add` SHALL print the identifier of the task as YAML on standard output.

Rationale: An agent reads the identifier from a result it can parse, and tells an error from a result by the stream.

## Tool-Maintained File Repair Requirements

These requirements keep a file that a tool maintains usable after an agent edits it by hand.
The [Tool-Maintained File Repair](file-repair.md) specification describes how each requirement is met and lists the files in scope.

### R-FLEET-094: Hand-Edited Tool Files Are Repaired

A run that explicitly mutates a tool-maintained file in scope SHALL repair unambiguous drift in that file, such as formatting, indentation, quoting, key order, the case of an enumerated value, a timestamp form, identical duplicate keys, and a derivable missing field.
The repair SHALL be implemented once, in a shared helper, and SHALL be reported on standard error, one line per repair.

Rationale: An agent that edited a file by hand meant a valid file, and a fix that costs no retry hides nothing when it is reported.

### R-FLEET-095: A Copy Precedes Every Repair

Before it rewrites a file, a tool SHALL copy the original to the system temporary directory, and SHALL NOT write a copy beside the file.
The report SHALL name the copy, say that the temporary directory may be cleared, and advise moving the copy to a permanent location to keep it.

Rationale: These files often live in a git repository, where a stray copy would be committed, and the original is still needed if the repair was wrong.

### R-FLEET-096: Ambiguous File Content is Never Guessed

A tool SHALL NOT repair content that has two plausible meanings, such as duplicate keys with different values, an unknown field, or a reference to something that does not exist other than the todos dependency that [R-TODOS-081](task-management-requirements.md#r-todos-081-dependencies-checked-on-load) covers, and SHALL NOT drop it.
It SHALL fail with an error that names the file, the line, and the remedy, and SHALL leave the file unchanged.

Rationale: A wrong guess silently changes state that other agents rely on, and an error costs one edit.

## Multi-Line Text Requirements

This requirement keeps text with line breaks from being typed into a pane in a way that submits it early or lets it pose as another sender.
The [Safe-Send Integration](agent-fleet.md#safe-send-integration) specification describes how it is met.

### R-FLEET-097: Typed Multi-Line Text Follows the Delivery Path

`herdr_send.py` SHALL deliver text that holds line breaks only through a path that delivers it as one message, and SHALL fold the line breaks of text bound for any other path into one line.
It SHALL read a carriage return as a line feed, SHALL report each fix on standard error, and SHALL repair with a pipe-and-space prefix, not refuse, a later line that imitates a message header in its exact form, SHALL read odd space, invisible, and line-separator characters as their plain meaning, and SHALL refuse only a control character, naming it.

Rationale: One path pastes the text as a block, while another types it key by key, where a line break submits the message early, and a later line that looks like a header could pose as another sender.

## Budget Grant Requirements

These requirements move budget grants out of the decision log into the fleet-monitor policy, where only the quartermaster or the operator can write them.

### R-FLEET-098: Only the Quartermaster Duty Holder or the Operator Grants

The grant command SHALL accept a caller outside any herdr pane, which is the operator, and, except for a money pool, the caller in the pane of the admiral or of a configured quartermaster, resolved under R-FLEET-146, and SHALL refuse every other caller with the message `budget decisions belong to the admiral or configured quartermaster (<name>)`.
This is a guard against mistakes and overreach and not a security boundary, since every caller runs as the same Unix user and its environment can be faked, like the `HERDR_ENV` check of the safe-send gate.

Rationale: A captain does not grant itself shared budget, while the admiral (or a configured quartermaster) may make non-money grants.

### R-FLEET-099: Grants Live in the Policy and Are Recorded

A grant SHALL be written only by the grant command, SHALL record who made it, and SHALL be appended to the fleet event log when made.
No other command SHALL write a grant.

Rationale: One writer and one log line leave a record of every spend decision, without a second source of state.

### R-FLEET-100: The Gate Asks the Quartermaster for a Grant

When the notional work gate denies a seat for lack of a grant, it SHALL name the exact grant command the quartermaster would run, and the captain SHALL send that request to the quartermaster under R-FLEET-005 and R-FLEET-006 and SHALL NOT open a decision card for it.
A request that the existing escalation rules send to the operator SHALL still go there.

Rationale: The quartermaster decides budget, and a card would put budget tracking back in the decision log.

## Budget Records and Watch Requirements

These requirements, R-FLEET-101 through R-FLEET-117, R-FLEET-188 through R-FLEET-193, and R-FLEET-196 through R-FLEET-206, are in [Fleet Budget Requirements](fleet-budget-requirements.md).

### R-FLEET-194: A Fleet's Agent Allocation is Enforced at Seat Start

The quartermaster SHALL give each fleet an allocation on each backend it uses, local or cloud: the number of its agents that may be live on that backend at once.
For a cloud plan the allocation SHALL apply per agent kind, such as how many Codex, Claude, or Grok agents the fleet may run, and SHALL be settable for each account, plan, or API key separately, without the registry holding the key.
The tool that starts or relaunches a fleet's agent SHALL refuse a start that would put the fleet over its allocation on every backend the agent can use, and SHALL name the allocation, the live agents counted against it, and the quartermaster to ask.
Only the operator SHALL be able to start an agent past the allocation, and that start SHALL be logged.
A fleet's share of a cloud plan SHALL be stated as an allocation of agents on that plan's backend, since vendor meters report usage only for the whole account.

Rationale: The operator manages fleets by how many agents of which kind run against which backend, and a limit that only warns is passed under pressure.

### R-FLEET-195: An Agent With Several Backends is Balanced Across Them

An agent whose entry names several backends SHALL be started on the available backend with the most room in its fleet's allocation, then the most room across all fleets, then the first listed, and SHALL be started on none when all are full.
The capacity view and the wake SHALL count the agent against the backend it was started on.

Rationale: A harness such as a local coding agent can be served by more than one inference host, and filling one host while another sits empty wastes both.

## Fleet Monitor Transition Requirements

These requirements give send rules one authoritative home.

### R-FLEET-118: Removed

This requirement was removed by the owner's ruling and no longer applies.
Its number is kept so that no other requirement takes it.

### R-FLEET-119: One Home for Send Rules

The send-routing, inline-content, inbox-notification, and direct-herdr exception rules SHALL have one authoritative specification section, with all dependent skills and generated instructions pointing to it instead of repeating or contradicting it.
The agent-fleet and herdr skills, kickoff guidance, examples, and generated standing instructions SHALL remove the old unconditional raw-send alternative and unconditional file-drop rules.

### R-FLEET-120: Apply Recent Decisions Before Dispatch

On every wake, a captain SHALL use `decision_log.py list --fleet --status answered --since <previous wake time>` to check decisions recorded since its last wake and apply any that change dispatch or todos, updating the board before dispatching.

### R-FLEET-121: Decision Log Change-Date Filters

Decision-log listings SHALL support inclusive `--since` and `--until` bounds, alone or combined with existing filters and unchanged status defaults, using the latest answer or closing time for resolved cards and creation time otherwise, including archived cards and showing each matched change date; bounds SHALL accept the existing timestamp forms, UTC dates, or durations ago, and invalid values SHALL be usage errors naming those forms.

### R-FLEET-240: Backdated Decision Cards

The decision log SHALL let a user add a card dated at a past time, and every card added this way SHALL carry a mark, shown wherever the card is read, that it was added after the fact and when it was added.
The decision log SHALL refuse a future time, SHALL date a card given a day without a time at the start of that day in UTC, and SHALL change no existing card.

### R-FLEET-122: macOS User Services

The fleet SHALL provide operator-installed launchd user-agent templates for the daemon, five-minute watchdog, hourly quartermaster hygiene, and half-hourly seat watch, with explicit executable search paths, matching shell XDG roots, fleet-state logs, and separate manual-start and login-start choices.
The daemon's launchd mode SHALL retain logged configuration-fatal causes while preventing their automatic restart; other failures SHALL be restartable with a 30-second throttle, without a shell wrapper or changed signal handling.

### R-FLEET-123: Read-Only macOS Daemon State

The watchdog SHALL detect a loaded but stopped launchd daemon through read-only queries, retain heartbeat-only checks when the job is not loaded, and report unreadable scheduler state as unknown rather than down.

### R-FLEET-124: Relaunch Continuity by Default

A relaunch SHALL read the pane and session from herdr and SHALL record the pane in the fleet event log before the agent exits, and SHALL record the session id once it is known.
A relaunch SHALL resume the existing session by default and SHALL start fresh only when explicitly directed, omitting the session arguments while reusing the agent's tab, pane, name, and home and setting its thread name again.
A requested resume without a session value, for a kind whose session comes only from herdr, SHALL stop with an `Error:` line that says `--fresh` needs direction to start without context, and SHALL ask the operator rather than silently starting fresh.
That error SHALL name the agent, SHALL say nothing was closed, and SHALL name both `--session ID` and `--fresh`, and the tool SHALL NOT send the exit.
A kind whose `quit_line` names the resume line MAY have no herdr session.
The session SHALL be `--session`, then herdr's agent_session, and only then the quit line, unless `quit_line` sets `herdr: false`.
Before the exit, `--dry-run` and the pre-exit report SHALL show that session as `from the exit line`.
That text SHALL NOT be stored as a session.
The event log SHALL record the relaunch as pending before the exit, and SHALL append the id from the quit line only after the start succeeds.
The tool SHALL send the exit and SHALL read the session from the resume line after the last shell echo of the start command this tool ran in that pane.
That echo is the command this tool ran, quoted the same way as the start, at the end of a line and after any shell prompt, as R-FLEET-224 defines.
The fresh echo omits the session arguments, and the resume echo includes them.
The last line that is either echo is the anchor, including when that line is also a quit line.
A quit id SHALL be a match after that anchor.
When the event log's last launch or relaunch for that pane records a resume of an id, that id is the session unless a quit line after that resume's echo names a different id.
When that record is a fresh start, a quit line after the fresh echo is required, and none means no session.
Those two readings apply before the text-only anchor, and the text-only anchor applies only when the log has no start for that pane.
An up relaunch SHALL take herdr's agent_session when the kind trusts herdr and herdr has one, otherwise the quit line, and it SHALL NOT start when that line has none.
A longer line that only begins with that command SHALL NOT count as the echo.
A resume line before that echo SHALL NOT count, including one an alternate screen hid from the before snapshot.
An id that also appears before the echo SHALL still count on the resume line after it.
When the history has no such echo, that exit has no resume line.
When the line is missing or does not parse, the event log SHALL show the session as unknown, and the tool SHALL stop without starting and SHALL report that the agent is down, its pane, the pane's last lines, and both `agent relaunch NAME --session ID` and `agent relaunch NAME --fresh`.
A kind whose `quit_line` sets `herdr: false` SHALL NOT resume herdr's agent_session, including the session read after `--wait`.
Claude SHALL take its session from `--session` or from that quit line.
When the agent has already exited, a relaunch SHALL skip the exit and SHALL take the session from `--session`, or else from the event log.
A recorded session of pending, unknown, or `from the exit line` SHALL count as no session, and the tool SHALL stop with the no-session error.
The session field SHALL change only on a start or a resume.
`agent stop` SHALL log herdr's session when the kind trusts herdr and herdr has one.
Otherwise it SHALL log the quit line this exit printed, when the kind has one.
Otherwise it SHALL carry the last session field forward, unchanged.
`unknown` SHALL be that field only when the log holds no id, which is already the record after `--fresh` or a fresh launch.
A stop of a kind whose `quit_line` sets `herdr: false` SHALL NOT log herdr's agent_session.
`--fresh`, and a launch whose id is not known yet, SHALL log `unknown` before the start, and that SHALL replace the older id.
A `--fresh` relaunch that stops before the start finishes, including `needs_trust`, SHALL leave `unknown`, and the next down relaunch SHALL have no session.
When that launch reaches ready and herdr has a session the kind trusts, the tool SHALL append that id.
A launch that stops at needs_trust, a ready timeout, a failed naming send, or agent_not_ready SHALL leave `unknown` as the last session.
A relaunch record that names a session SHALL be appended only after that start succeeds.
A failed start SHALL append a record that says it failed, and that record SHALL NOT replace the last good session.
A start the agent rejects at once, by returning to the shell or by printing `No conversation found`, SHALL fail with that pane text and SHALL NOT wait out the bound.
A naming send that does not take SHALL be a failed step, and the error SHALL include that command.
The ready wait SHALL require a verified empty input box for every kind.
Herdr reporting the seat idle SHALL NOT be enough, including when a trust record means the tool does not wait on dialog chrome.
The herdr_send tool accepts one empty frame and can report sent before that frame keeps the text, so the naming line SHALL be sent once more when it does not take.
The naming check SHALL use the kind's `title` rule.
A rule of `{name}` matches that name alone, and `{name} | *` matches a title that continues after the name.
The naming send SHALL pass `--again`, so a prompt repeated within 60 seconds is typed.
A refused or queued naming send SHALL fail at once with herdr_send's result.
Every exit send, including stop, an up relaunch, and `--fresh`, SHALL wait for a verified empty input box before the exit send.
After that send, the exit SHALL require the exit text on a new line or the process to leave.
When neither happens within a short bound and the agent is still the foreground, the exit SHALL be sent once more with `--again`, then fail with the pane's last lines and the remaining command.
That resend, and every other fleet resend, SHALL pass `--again` and SHALL NOT depend on the exit text being shorter than 20 characters.
The exit SHALL NOT be typed once the shell is the foreground.
A line already on the pane before that send SHALL NOT count as the rename.
A kind whose `ready` is `unverified` SHALL fail the ready wait at once with that reason.
`--session ID` and a parsed quit line SHALL log that id.
A down relaunch SHALL still read only the last record.

### R-FLEET-224: Start Echo and Quit Line Behind Any Shell Prompt

A relaunch SHALL recognize the start echo and the quit line of R-FLEET-124 whatever shell prompt stands before them on the same line, including a themed or multi-segment one.
A line whose text before the start command reads as ordinary words, or as another command after a `$` prompt, SHALL NOT count as the start echo.

### R-FLEET-125: Reallocate Existing Shares Between Fleets

The quartermaster SHALL reallocate threads, local lanes, and cloud budget shares within each backend or pool's existing total, by the admiral's priorities and configured policy, ready unblocked board work, and live load rather than idle seats alone; notional work SHALL NOT count as need against another fleet's directed work.
When one fleet holds unused allocation with no ready work while another has work waiting on it, the quartermaster SHALL move that allocation in the same wake, notify both captains, and append the old and new shares and reason to the event log.
The small-adjustment limit of R-FLEET-031 SHALL apply to a pool's own target, not inter-fleet moves; raising totals, money, hard caps, allowances, and reserves SHALL remain the operator's.
A move SHALL cite a standing operator ruling recorded with `--evidence` in the quartermaster's private decision log.
The giving fleet SHALL stop new dispatches above its reduced share and let current turns finish without interruption; shares MAY move back when it has ready work again, with operator priorities deciding ties.
Captains SHALL NOT take another fleet's share themselves; they SHALL report spare or starved capacity to a configured quartermaster, otherwise escalating under R-FLEET-051.
Lane limits SHALL inform under R-FLEET-054, and agent allocations SHALL be enforced only at seat start under R-FLEET-194.

## Fleet Agents Requirements

These requirements define the `agents` map in the project fleet configuration, the tool that edits that map and launches agents from it, and the rule that an entry is the only source of an agent's backend.
The [Fleet Configuration and Agent File Layout](fleet-config.md) specification describes how each requirement is met.

### R-FLEET-126: Agents Map of Intended Setup

The selected fleet configuration SHALL accept an optional `agents` map.
Each key SHALL be the agent's name in the case used for its tab and thread name, and the herdr name SHALL be the lowercase form of that key.
Each entry SHALL hold the intended `purpose` and `kind`, and MAY hold `model`, `effort`, `backend`, `captain`, `args`, `seat_dir`, `lane`, `role`, `specializations`, and `lifetime`.
`purpose` and `kind` SHALL be required.
`model`, `effort`, and `backend` SHALL be passed to the kind as written, and an absent `model` or `effort` SHALL leave the runtime's own default in force.
`backend` SHALL name an entry in the backend registry, and the endpoint SHALL stay in that registry.
`captain` SHALL name the captain that dispatches and relaunches the agent, and when it is absent the agent SHALL be a captain itself or the fleet SHALL have one captain.
`args` SHALL be a list of strings, and SHALL NOT carry credentials, because process arguments are visible to other programs.
An entry SHALL NOT hold panes, tabs, session ids, status, current tasks, `home`, or any other key.
The selected file supplies the complete `agents` map, including when it is per-user.
Two names that differ only in case SHALL be a configuration error.
Each agent's home and inbox SHALL come from the layout of R-FLEET-068 through the one shared layout reader, including the lane walk of [Peer Agents in Lanes Requirements](peer-agents-requirements.md).

Rationale: Herdr cannot report the intended model, effort, or purpose, so recording them is not a second copy of live state.

### R-FLEET-127: Fleet Configuration JSON Schema

A JSON Schema, draft 2020-12, shipped at `skills/agent-fleet/references/fleet-config.schema.json`, SHALL describe the whole `fleet-config.yaml`, including the `agents` map.
Every tool that reads the file SHALL validate it against that schema first.
The schema SHALL fix the required keys, the types, the lengths this specification states, and the closed key sets, and SHALL refuse unknown keys.
The agent-kinds schema SHALL accept `start_args`, `session_args`, `setting_args`, and `launch`, and SHALL refuse `relaunch_command`.
Rules that need another file, or a comparison between keys, SHALL be checked in code: names that differ only in case, whether `kind`, `captain`, and `backend` exist, and whether the kind has a template for each value the entry sets.
`entry validate` SHALL run the schema and those checks, and SHALL name the key and the rule for each error.

### R-FLEET-128: Entry Commands

`skills/agent-fleet/scripts/fleet_agents.py` SHALL create, read, update, and delete `agents` entries, SHALL print YAML, and SHALL accept agent names in any case.
`entry list` SHALL accept `--captain NAME`, and `entry list` and `entry show` SHALL include each entry's resolved home and inbox paths.
`entry add` SHALL take the name, `--purpose`, and `--kind`, and MAY take `--model`, `--effort`, `--backend`, `--captain`, `--seat-dir`, `--lane`, and repeatable `--arg VALUE`.
`entry add` of a name that exists with the same values and `entry unset` of an absent key SHALL change nothing, print a Note, and exit 0; an `entry add` with other values SHALL be an error that names the differing keys and `entry set`.
`entry set`, `entry unset`, `entry remove`, and `entry show` SHALL refuse an unknown name and SHALL list the known names.
`entry remove` SHALL delete the entry only, and SHALL leave the agent, its home, and its inbox in place.
`entry set NAME KEY VALUE` SHALL set one string-valued key; an unknown key on `entry set` or `entry unset` SHALL be refused without writing, naming the nearest valid key and listing the valid keys.
`entry add` and `entry set NAME args` SHALL accept repeatable `--arg VALUE`, and `entry set` SHALL replace the whole `args` list in the order given.
The word after `--arg` SHALL be that flag's value, including a word that starts with a dash, and `--arg=VALUE` SHALL mean the same value.
`entry set NAME args` with no `--arg` SHALL be a usage error that names `--arg` and `entry unset NAME args`.
`--arg` on any other key SHALL be a usage error.
A positional value after `entry set NAME args` SHALL read as `--arg VALUE`, with a Note.
`entry unset NAME args` SHALL remove the list.

### R-FLEET-129: Purpose Stays Short

`purpose` SHALL be a required string of at most 300 characters that says what the agent is for.
The agent's own `AGENTS.md` SHALL remain the authority for its instructions and SHALL win when the two disagree.

### R-FLEET-130: Generated Launch and Relaunch Commands

Launch and relaunch commands SHALL be generated from the agent's entry, its kind's argument templates, and the live herdr listing.
A launch or relaunch command SHALL NOT be written or stored in configuration.
A generated command SHALL apply every value the entry sets, on both a resume and a fresh start.
Session arguments SHALL be included on a resume and SHALL be omitted on a fresh start.
The tool SHALL quote each argument for the shell, so a value that contains spaces or special characters stays one argument.
Command generation SHALL refuse a missing `seat_dir` when the kind's launch template uses `{seat_dir}`, and SHALL name that key.

Rationale: A stored relaunch command sets no model or effort, so a relaunch can come back on a different model than the entry records.

### R-FLEET-131: A Setting Needs a Template

An entry that sets `model`, `effort`, or `backend` when its kind has no template for that setting SHALL be a configuration error that names the kind and the setting, and the value SHALL NOT be dropped.
An unconfirmed setting SHALL have no template.
Codex effort, and the setting flags for agy and xorc, SHALL stay unconfirmed until a live check records them, and those settings SHALL have no template until then.
Cursor SHALL have no effort template, because its command-line help lists no effort flag.

### R-FLEET-132: Check the Map Against Live Agents

The tool SHALL report each difference between the map and the live herdr listing, together with the command that settles it.
The differences SHALL be `unlisted`, `not_running`, `wrong_kind`, `wrong_home`, and `unmapped`, the last as R-FLEET-212 defines.
`unlisted` SHALL mean a live agent whose working directory is an agent home of this fleet and that has no entry.
`not_running` SHALL mean an entry with no live agent, SHALL be information, and SHALL NOT be a fault.
`wrong_kind` SHALL mean the live kind differs from the entry.
`wrong_home` SHALL mean the live working directory is not the agent's home.
Herdr does not report a model or an effort, so the check SHALL list both as `unverified` and SHALL NOT claim they match.
The check SHALL exit 3 when it finds `unlisted`, `wrong_kind`, `wrong_home`, or `unmapped`, and SHALL exit 0 otherwise.

### R-FLEET-133: Launch, Relaunch, Stop, and Dry Run

The tool SHALL launch a listed agent that is not running, SHALL relaunch a listed agent in the same pane, and SHALL stop a listed agent while leaving its tab open.
`agent launch` SHALL refuse an agent that is already running, and the error SHALL name its pane, `agent relaunch NAME`, and `agent stop NAME`.
The pane SHALL be the PANE argument when it is given, and that pane SHALL be at a shell prompt; otherwise the agent's existing tab; otherwise a new tab named after the agent.
The tool SHALL start the agent in its home, SHALL wait a bounded time until herdr reports it ready, and SHALL set its thread name.
A `trusted_workspaces` kind SHALL be refused before start when its home is not listed in the kind's record, and the tool SHALL NOT write that record, except as R-FLEET-241 and R-FLEET-242 allow.
A kind's `start_args` SHALL lead the arguments of every generated start and resume; a kind's own trust flag there SHALL be used only in folders of a repository the operator has already trusted, and the tool itself SHALL NOT write the record that flag makes the kind write, except as R-FLEET-241 and R-FLEET-242 allow.
A `prompt_per_folder` kind whose trust record is absent SHALL start, and SHALL stop at the trust dialog with status `needs_trust` and exit 3, leaving the agent up and not sending the naming line; a relaunch of a running agent checks that record before the exit as R-FLEET-228 requires.
That report SHALL name the pane, the trust step text, and the remaining command, which the operator runs after accepting the dialog.
A non-zero `herdr agent start` whose error is `agent_not_ready` SHALL NOT be reported as a failed start.
`--dry-run` on launch, relaunch, or stop SHALL print the generated commands and the checks' results and SHALL change nothing.
A kind with `verified: false` SHALL produce that dry-run output only.

### R-FLEET-241: Trust Switch Proof

`agent launch` and `agent relaunch` SHALL accept `--trust`, which is off by default, and without it their behavior SHALL NOT change.
With `--trust`, the tool SHALL first prove, from the kind's own trust record, that the operator already trusts the main checkout of the git repository that holds the agent home, where a linked worktree maps to its main checkout.
A home that only claims another repository's git directory SHALL NOT gain that repository's trust.
When that is not proven, including a home in no git repository and a record the tool cannot read, the tool SHALL refuse before it starts or exits anything, with an `Error:` that names the folder the operator must trust.
The tool SHALL NOT infer trust from a path name, from another kind's record, or from repository content.

Rationale: The switch lets a new worktree or agent home of a repository the operator already trusts start without the trust dialog, and no other folder.

### R-FLEET-242: Trust Switch Grant

When R-FLEET-241 is proven and the agent home is not already trusted, `--trust` SHALL make this start or resume trusted for that home alone, and never for a parent folder or the whole repository.
The tool SHALL do so with the kind's own trust flag for interactive starts, added to this start or resume only, where the kind has one, and otherwise by writing the kind's trust record for that home.
The tool SHALL NOT write a record whose format is unverified, SHALL NOT overwrite an explicit untrusted value for the home, SHALL NOT pass a flag that skips permissions, and SHALL NOT answer a trust dialog.
A record write SHALL change only the entry for that home, SHALL keep the rest of the operator's file and its mode, SHALL follow a symbolic link to the real file, and SHALL replace the file atomically.
It SHALL refuse, and write nothing, when the file's content cannot be parsed or changes while the write is made.
When the home is already trusted, `--trust` SHALL add nothing.

Rationale: The record files are the operator's live settings, and other processes write them too.

### R-FLEET-243: Trust Switch Visibility

`--dry-run` with `--trust` SHALL show what would be done and SHALL change nothing, including every trust record.
A trust change SHALL be appended to the fleet event log as other agent actions are, and SHALL be shown in the result.
A launch that stops at `needs_trust`, a relaunch refused for an untrusted home, and a `trusted_workspaces` refusal SHALL name `--trust` only when it would apply.

### R-FLEET-134: Do Not Interrupt a Turn

The tool SHALL NOT exit an agent that is working, that holds unsent input, or that shows an open dialog.
The tool SHALL NOT interrupt a turn, answer a trust or permission dialog, kill a process, or close a tab.
`--wait SECONDS` SHALL wait for the agent's turn to end, and SHALL NOT interrupt that turn.
Unsent input SHALL be read through the herdr safe-send profile.
A resume SHALL have a session value before the new start, and a kind whose session comes only from herdr SHALL stop as R-FLEET-124 requires when herdr has none.
A failed check SHALL exit nonzero and SHALL leave nothing changed.
Every input the tool sends SHALL go through `herdr_send.py`.
When the agent does not exit or become ready within the bound, the tool SHALL stop, SHALL report the last step that worked, and SHALL print the remaining commands together with the session value.

### R-FLEET-135: Who May Run an Agent

An agent's configured captain, the quartermaster, the admiral, or the operator SHALL be the only callers that may launch, relaunch, or stop that agent.
Only the quartermaster, the admiral, or the operator SHALL launch, relaunch, or stop a captain.
The tool SHALL refuse any other caller, and SHALL refuse an agent acting on itself, identifying the caller by its herdr pane.
The refusal of an agent acting on itself SHALL name who may act instead and, for a launch, relaunch, or stop, the command they run.
The check guards against mistakes and is not a security boundary.

### R-FLEET-136: One Validating Writer for Entries

Apart from an operator's direct edit of the file, changes to `agents` entries SHALL go through the one validating writer of R-FLEET-020.
The writer SHALL validate each change before an atomic write, SHALL leave the file as it was when the change is invalid, and SHALL keep comments and keys it is not changing.
The writer SHALL append each change to the fleet event log with the old and new values.

### R-FLEET-137: Daemon and Gates Read Entries

The daemon's backend section, its lane counts, and its over-limit mark, the notional work gate, the backend registry validation (`fleet_backends.py validate`), and the cross-fleet capacity view (`fleet_backends.py usage`) SHALL read agent entries and resolve local-versus-cloud classification from the registry's `type` through one shared function.
The notional work gate SHALL look up the named agent's entry and allow local notional work only when its backend is a readable `local` entry (R-FLEET-052) with room in the fleet's allocation (R-FLEET-194).
The backend check SHALL report any entry whose `backend` is not in the registry.
The daemon SHALL find each captain's entries through that captain's `work_area` in the policy, SHALL match them to the live listing by lowercase herdr name, SHALL count agents as R-FLEET-052 states, and SHALL reread the file when it changes.
When that file is missing or invalid, the daemon SHALL count that work area's agents as cloud and SHALL name the error in the next wake.

### R-FLEET-138: Who Changes an Entry

The operator and the fleet's captains SHALL change entries through the tool, and the operator MAY also edit the file directly.
An entry SHALL grant nothing.
Choosing a model, an effort, or a backend SHALL stay subject to the existing budget, allocation, and lane rules.
When a captain moves an agent to another model for longer than the current task, that captain SHALL update the entry in the same step, so the next relaunch keeps the choice.

Rationale: An entry records a choice the budget and lane rules still have to allow.

### R-FLEET-139: The Skill Uses the Tool

The `agent-fleet` skill SHALL direct launch, relaunch, and stop through `fleet_agents.py agent`, and SHALL direct `agent check` at kickoff.
The skill SHALL NOT direct a hand-edited relaunch command.
The ban on roster files SHALL stay, and its wording SHALL say that `agents` holds intended setup only.

## Backend Capacity Requirements

These requirements extend the backend registry to cloud services, add one validating management tool and cross-fleet capacity view, make load and capacity reporting honest, and define host-scoped resource authority held by the admiral unless a separate quartermaster is configured.
The [Backend Capacity](backend-capacity.md) specification describes how each requirement is met.

### R-FLEET-140: Backend Registry Covers Local and Cloud

The backend registry SHALL hold the total and per-fleet thread limits of cloud services as well as local backends, and SHALL mark each entry `local` or `cloud` through a required `type` key.
`endpoint` and `models` SHALL be required for `local` entries and refused for `cloud` entries, and `load` SHALL be optional for `local` entries and refused for `cloud` entries.
The fleets on a host SHALL share one registry, at `$XDG_CONFIG_HOME/agent-fleet/backends.yaml` by default, placed by R-FLEET-157.
A cloud entry SHALL represent one account or plan, no entry (including its notes) SHALL hold credentials or account identifiers, and budgets SHALL stay in the budget pools.
Cloud thread limits SHALL be information only, as R-FLEET-054 states for lanes, so nothing leases, locks, or refuses a launch by backend capacity.

Rationale: Tracking local and cloud concurrency limits in one shared host registry lets captains and the quartermaster see all thread limits without conflating them with spend budgets.

### R-FLEET-141: Backend Registry Free-Form Notes

Each registry entry MAY carry optional free-form `notes` of at most 500 characters for captains and the quartermaster to read before placing an agent on the backend.
The read commands (`show` and `usage`) SHALL print `notes`, review wakes SHALL omit `notes` to stay short, and no tool SHALL act on `notes`.
A limit or status SHALL belong in its own key, which SHALL win over `notes`.

Rationale: Short operational notes capture human guidance such as peak-hour slowdowns without turning prose into enforced policy.

### R-FLEET-142: Backend Registry Management Tool

One command-line tool (`fleet_backends.py`) SHALL create, read, update, and delete registry entries and limits, replacing `fleet_monitor_policy.py backends` with no alias, as the registry's only writer apart from the operator's direct edits (R-FLEET-020).
Each mutating command SHALL validate the resulting registry before an atomic write under the shared lock, SHALL leave the file untouched when invalid, SHALL preserve comments and untouched keys, and SHALL log each change to the event log with the old and new values and without endpoints.
`add` SHALL refuse a name that already exists and name `set`; the other commands SHALL refuse an unknown name and list the known names.
`add` and `set` SHALL set a `cloud` entry's `kinds` list (one `--kind` per kind) and SHALL refuse it on a `local` entry.
`remove` SHALL refuse while any agent entry names the backend, listing those agents.
A limit move (`limit NAME --move N --from FLEET --to FLEET --ruling LOG:N`) SHALL lower one fleet's limit and raise the other's in one atomic write so the total never changes.

Rationale: One validating writer prevents drift, preserves operator comments, and keeps limit reallocations atomic.

### R-FLEET-143: Who Changes the Backend Registry

Anyone MAY run the read commands (`list`, `show`, `validate`, `usage`).
Only the admiral (or a configured quartermaster) under R-FLEET-146, or the operator, SHALL run a command that changes the registry, and the tool SHALL refuse other callers by their herdr pane.
The quartermaster role MAY change `status`, `notes`, and `lane_limits` within `lanes` on its own call (with limits under R-FLEET-125), while `add`, `remove`, and `set NAME lanes` SHALL require `--ruling LOG:N` when the caller is not the operator.

Rationale: Structural capacity changes follow the operator's word, while operational status, notes, and reallocations belong to the quartermaster role.

### R-FLEET-144: Cross-Fleet Capacity View

A read-only command (`fleet_backends.py usage [--fleet NAME]`) SHALL read the shared registry, the configured fleets' agent entries and task boards, and the live herdr listing, and SHALL print YAML showing, for every backend and every configured fleet (or the named fleet), the limit, working agents, spare threads, ready tasks (unblocked, unstarted actionable tasks), and `notes`.
The command SHALL store nothing and change nothing.

Rationale: The quartermaster needs one host-wide view of limits, live use, spare capacity, and queued work before moving allocation between fleets under R-FLEET-125.

### R-FLEET-145: Honest Readings and Unknown Values

Any capacity, load, or board value that cannot be read SHALL be reported as `unknown`, never `0`.
One agent that herdr reports as `working` SHALL count as one thread in use, idle agents SHALL use none, and review-wake lines SHALL say `agents` because herdr does not report subagents inside an agent's session.
A loaded-model count (such as Ollama's `/api/ps`) SHALL NOT be reported as requests in flight; it SHALL be reported as `<n> models loaded` with the load as `unknown`.

Rationale: Reporting unreadable values as zero or loaded models as active requests misleads captains into oversubscribing or avoiding healthy backends.

### R-FLEET-146: Host-Scoped Resources and Admiral Resource Duties

The quartermaster's tooling SHALL cover fleets on one host and SHALL NOT provide cross-host messaging or a cross-host relay.
The admiral SHALL hold the quartermaster duties and authority unless a separate quartermaster is configured, including non-money budget grants (R-FLEET-098), registry changes (R-FLEET-143), and timed check results, while keeping strategic priorities and resource moves in separate records.
Tools SHALL accept that admiral wherever they accept a configured quartermaster, a policy SHALL be valid with an admiral block holding the quartermaster settings and no quartermaster block, and wakes SHALL name the role actually held by that agent.
Operator-only actions, including money, hard caps, allowances, reserves, reset-eve windows, and R-FLEET-036, SHALL stay the operator's.
An agent SHALL retain one role; holding the quartermaster duties SHALL NOT make the admiral a second role, and a policy naming one agent as both admiral and quartermaster SHALL be refused with the remedy to omit the quartermaster.

Rationale: An armada can run without a dedicated quartermaster while preserving separate strategic and resource records.

### R-FLEET-147: Low-Work and Independent Duty Wake Triggers

Captain wakes SHALL follow R-FLEET-008 and [Wake Triggers](backend-capacity.md#wake-triggers).
An old policy containing `prompting.backlog_review_seconds`, `prompting.review_seconds`, or `gates.running_review_max_agents` SHALL load, and policy `check` and the daemon log SHALL name each as ignored.
The captain outcome check SHALL open only after a delivered wake below the minimum and not full, and its second window SHALL start on delivery of the reminder.

### R-FLEET-148: No Idleness Within Backend Limits

A captain SHALL NOT dispatch past its fleet's backend limit, counting its own subagents, and ready work waiting for a thread SHALL NOT count as idleness, amending R-FLEET-044 and R-FLEET-054.
The wake reminder, kickoff seed, and example captain instructions SHALL state that dispatch stays within backend limits.
Limits SHALL stay information only: tools SHALL NOT block dispatches.

### R-FLEET-149: Minimum Working Agents in Wakes

Every dispatch-encouraging wake SHALL show the number of working agents beside the minimum set by `gates.min_other_agents_working`, even with no backend lines.
The default SHALL be 1, and existing policies SHALL keep their explicit value.
The minimum SHALL be a floor, not a target, and a full fleet SHALL NOT trigger an under-dispatch alarm or a captain outcome miss.

### R-FLEET-150: Full Fleets Hold Low-Work Wakes

The daemon SHALL hold both `work-pending` and `backlog-review` while every backend the fleet can use is full or unavailable, and SHALL allow these wakes when fullness cannot be shown.
The tick log SHALL name each held reason as `work-pending: fleet full` or `backlog-review: fleet full`; with `gates.max_agents_working` set, a fleet with that many working agents SHALL also be full and the entry SHALL end `(<n> working, limit <m>)`, and an unset cap SHALL change nothing.
A held reason SHALL consume no cooldown and SHALL fire on the first tick after a thread frees when the captain is idle and the low-work state still holds; a released backlog review SHALL fire once.
Hourly duties and hang reasons SHALL keep their cadence, and the hourly wake SHALL list an empty board when applicable even while full.
A full fleet SHALL collect neither an under-dispatch alarm nor a captain outcome miss.

### R-FLEET-220: Seats With No Entry Are Counted by Kind

A live seat with no agents-map entry and no backend record SHALL be counted, in wakes and capacity views, on the one cloud registry entry whose `kinds` lists its detected agent kind, as R-FLEET-052 counts an entry that names no `backend`, and SHALL be counted as `unassigned` when no entry or more than one lists it.
A seat with a temporary-agent record (R-FLEET-221) SHALL belong to the recorded fleet.
Any other seat a fleet's worker workspaces or watched names already hold SHALL stay with that fleet.
Any other such seat SHALL belong to the only configured fleet when the host has one, else to the one fleet of the other agents in its herdr workspace.
A seat with no such fleet SHALL be reported as `unattributed`, by name, and SHALL NOT be counted against any fleet.
When a fleet's policy or agents map, or the temporary-agent records, cannot be read, no seat SHALL be placed by these rules, the reason SHALL be shown as a warning, and a start check SHALL go on as if no seat were placed rather than refuse.

Rationale: Temporary seats run with no entry, and counting them as `unassigned` hides real use of a cloud plan that their kind can only have come from.

### R-FLEET-221: Temporary-Agent Records

`fleet_agents.py agent temp NAME` SHALL record a live seat with no agents-map entry in the fleet as that fleet's temporary agent, with its fleet, agent name, herdr pane, and start time.
Only a caller allowed to launch the fleet's agents (a captain of the fleet, the quartermaster, the admiral, or the operator outside herdr) SHALL record one, and no agent SHALL record itself.
The record SHALL be kept in local state on the host, never in the fleet configuration.
A record SHALL match a live seat only by both agent name and pane, and every read that has the live herdr listing, except the read-only capacity view, SHALL remove, on disk, each record with no such seat, so the record ends with its seat and a later seat reusing the name is not held by it.
A seat with an agents-map entry in the fleet, or a seat that is not live, SHALL be refused.
A seat already recorded for a different fleet SHALL be refused unless the caller is the quartermaster or the operator.

Rationale: A captain knows which fleet a temporary seat serves, and a record that lives only as long as the seat keeps that knowledge out of committed files.

## Detected Agent Requirements

These requirements cover registration of named agents detected in the fleet's Herdr workspaces.
[Fleet Configuration and Agent File Layout](fleet-config.md#detected-agents) defines the exact entry points and ephemeral-name exclusion.

### R-FLEET-172: Detected Agent Registration

Tools reading Herdr's agent list SHALL add named agents in the fleet's resolved workspaces to the selected agents map when no key matches case-insensitively, except names matching the ephemeral kind-and-unit pattern.

### R-FLEET-173: Detected Entry Fields

An automatically added entry SHALL contain the detected Herdr kind and `lifetime: persistent`, and omit `role`.

### R-FLEET-174: Registration Writes

Automatic registration SHALL modify only the selected fleet mapping in an existing selected configuration.

### R-FLEET-175: Detected Agent Roles

The setup check SHALL ask for the role of an automatically detected persistent agent whose entry has no role.

## Decision Provenance Requirements

This requirement says where operator provenance is recorded.

### R-FLEET-176: Decision Log is the Sole Provenance Record

A fleet's decision log SHALL be the sole record of the provenance of that fleet's owner decisions, and no work product (code, requirements, specifications, feature files, or documentation) SHALL cite a decision-log card, letter, or ruling.
System budget and resource allocation is not a fleet decision and is recorded by the quartermaster or admiral, except when a fleet's captain also acts as quartermaster, in which case that fleet's decision log records it.
Every backend-capacity ruling SHALL be recorded in the backend registry configuration and the event log entry of the change that applies it, and decision-log entries and those backend-capacity event-log entries MAY cross-reference each other for discoverability and provenance reconciliation.

## Policy Captain Requirements

These requirements say which captains a fleet monitor policy may name, and when it may name none.
[Policy Captains](fleet-setup-check.md#policy-captains) describes how each requirement is met.

### R-FLEET-222: Policy Captain Names Match the Agents Map

Policy `check` and the fleet setup check SHALL report as an error a policy captain, or an admiral acting as captain, whose name has no entry in the agents map of its work area, SHALL say when that name is the seeded placeholder, and SHALL name the command that sets the right name.
A captain named `captain` whose map has that entry SHALL pass.
With no agents map to compare, policy `check` SHALL warn about a placeholder name and pass.
Other policy commands and the fleet monitor SHALL NOT refuse a policy for this, so a policy can be written before the map exists.

Rationale: A name with no seat behind it gets every launch refused, with nothing that points at the policy.

### R-FLEET-223: Admiral With No Captain and No Crew

A policy with an admiral, no captains, and none of the admiral's acting-captain settings SHALL be valid, and policy `check` SHALL note that the fleet monitor watches no task board for it.
A policy that sets only some of those settings SHALL be refused, naming the missing ones.

Rationale: An admiral can direct other fleets with no crew of its own, while a half-filled setting is a mistake.

## Peer Requirements

[Peer Agents in Lanes Requirements](peer-agents-requirements.md) owns lane folders, instruction order, folder identity, map membership, lane assignment, claims, addressing, and distinct peer tracking.
The layout replaces `agent_files/` for every fleet, with no fallback or move tool; the owner migrates the previous personal fleet manually.

# Agent Fleet Coordination Requirements

## Overview

This document defines the requirements for the autonomous agent fleet system, in which a supervisor (lead) agent coordinates multiple worker agents in herdr panes through file-based coordination and enforced safe-send gates.
The system builds on the herdr safe-send wrapper (`skills/herdr/scripts/herdr_send.py`) and the task board (`skills/task-management`) to prevent injection failures, eliminate wake starvation, and enforce rules mechanically rather than through agent memory.
The [Agent Fleet Coordination](agent-fleet.md) specification describes how the system meets each requirement.

## Architecture Requirements

These requirements define the core architecture for file-based agent coordination.

### R-FLEET-001: File-Based Coordination

The system SHALL coordinate agents entirely through files and scripts rather than through agent memory or status mirrors.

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

Each agent SHALL have its own home directory under a configured agent files root containing its own AGENTS.md and runtime working directory.
Agents SHALL be launched with their home directory as the working directory so the runtime auto-loads that agent's AGENTS.md.

### R-FLEET-004: Work Root Environment Variable

The system SHALL support an `AGENT_WORK_ROOT` environment variable that specifies the project work root.
Tools SHALL resolve the work root in this order: `AGENT_WORK_ROOT` when set, otherwise the nearest `agent_files/` found by walking up from cwd, otherwise an error naming both.
Nested work roots are not supported.
When `AGENT_WORK_ROOT` is required by a tool, that requirement SHALL be documented.

Rationale: Skills must not assume their own tree as the work area or they cannot operate on external project directories.

### R-FLEET-005: Fail-Closed Safe-Send Enforcement

All agent-to-agent and lead-to-agent sends typed into a pane SHALL go through the existing `herdr_send.py` safe-send gate from `skills/herdr`.
Native agent messaging SHALL be preferred when both sides support it, under the rules of R-FLEET-040, and `herdr_send.py` SHALL be the path for anything typed into a pane.
The safe-send gate SHALL refuse sends when the target has unsubmitted input text in its TUI input box, when the target is in a blocked approval dialog, or when the input frame cannot be verified.
The safe-send gate SHALL send to a working target by default, relying on the queuing or steering every supported agent applies to a message it receives while working, and no fleet caller SHALL force-refuse working targets or rebuild that queuing; refusing a working target SHALL be a rare explicit opt-in.
Multi-line messages, including the daemon's wake prompts, SHALL be delivered as file drops in the target's inbox directory, followed by a fixed single-line ping through the safe-send gate that carries no free text from the board or from pane output.
The daemon's wake ping SHALL be `WAKE <path>: <reason>, <reason>`, with the wake file path relative to the lead's work root, and SHALL be sent without the message header, since the reserved `leader-wake` role and the `WAKE` prefix identify it.
A wake file SHALL carry only what varies per wake (the reasons, any alarm, the evidence, the board-blocked items, any warnings, and duty results), with a one-line pointer to the lead's standing instructions in place of each fixed instruction paragraph.

Rationale: Pane injection failures (sending text while the operator is typing) fuse messages and submit corrupt input.

### R-FLEET-006: Inbox File-Drop Pattern

Each agent SHALL have an inbox directory for receiving structured reports and messages from other agents.
Senders SHALL write reports as files to the target's inbox directory, then send a single-line `REPORT:` ping through the safe-send gate to notify the target.
The target agent SHALL drain inbox files by moving them to a read subdirectory after processing.

## Lead Agent Requirements

These requirements define the lead agent's responsibilities and wake automation.

### R-FLEET-007: Leader-Wake Daemon

A standalone daemon SHALL monitor the fleet through herdr and prompt the lead agent only when wake conditions are met.
The daemon SHALL check wake preconditions before every prompt: lead is idle, done, or working with an empty, verified input box, lead is not blocked or in an unknown state, lead is not compacting, and at least one wake reason fires.
The daemon SHALL respect configurable cooldown and rate-limit policies to prevent prompt flooding.
The daemon SHALL validate its policy at write time, at daemon start, and on every hot reload, and SHALL keep running on the last good policy when a reload is invalid.
The daemon SHALL treat an unreachable herdr or a missing lead as a skip with backoff, not as a daemon exit, and SHALL stop only on configuration-fatal errors, with a distinct exit status that the service unit does not restart.
The daemon SHALL track agents for its hang and idle watch by agent name, and SHALL fall back to pane IDs when herdr loses agent detection for a kind.

### R-FLEET-008: Wake Reasons

The daemon SHALL recognize these wake reasons, each with configurable thresholds:

- work-pending: a pending actionable task exists on the task board with fewer than a configured minimum of worker agents (not counting the lead) running
- stall-likely: a working pane's output tail, after removing the agent kind's self-updating text, is unchanged for a configured duration (default 1800 seconds)
- blocked: any agent sits in herdr blocked state with an approval dialog
- backlog-review: actionable work count is zero (actionable work is a task with a configured open status, default pending or in_progress, assigned to a configured assignee kind, default agent; blocked never counts); fires on transition then periodically
- running-review: lead idle while few agents run; fires periodically
- stuck-input: lead's input box holds the same unsubmitted draft for multiple consecutive ticks; because the safe-send gate refuses such a target, this reason is an operator-facing signal and not a wake delivery
- board-blocked: task board contains items with status blocked
- hourly-duties: duties checklist fires periodically; never fires alone

### R-FLEET-009: Wake Procedure Enforcement

The lead agent's wake procedure SHALL enforce this order:

1. Mine the task board (including pending and blocked status items) and evergreen dispatch pool FIRST before any ledger.
2. Dispatch ungated work immediately; fewer than N agents running plus zero dispatch this wake SHALL trigger an alarm, recorded as the named line `ALARM: under-dispatch` in the lead's ledger for the wake and as an `alarm: under-dispatch` entry in the daemon's wake log.
3. Ledger remaining items with specific existing blockers; unnamable blocker means dispatch now, not block.
   A blocker that cites an operator letter SHALL be checked against the decision log, and only a result that the card is resolved or does not exist marks the blocker stale; a failed check is an error to report and never a finding that no blocker exists.
4. Resource caps SHALL require explicit GO-pings, never silent holds.
5. Every owner answer landing SHALL trigger a blocker-staleness scan.

### R-FLEET-010: Evergreen Dispatch Pool

The lead SHALL maintain a pool of pre-authorized, ungated, useful units as task-board tasks tagged `pool` (`tags: [pool]`), not as a separate pool file.
An unstarted pool unit is an open task tagged `pool` with no assignee.
The pool SHALL be kept at a configured minimum size of unstarted units (default 3), and the daemon SHALL warn when the count is below it.
Any eligible idle agent SHALL be assigned the top pool unit the same wake.

### R-FLEET-011: Operator Decision Queue

The lead SHALL keep the operator decision queue in a decision log with one card per open operator decision.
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

The system SHALL support multiple agent kinds including pi, claude, codex, cursor, agy, and xorc.
Agent-kind-specific behavior (task commands, relaunch commands, delivery commands) SHALL be defined in data files, not hardcoded.
Each kind's delivery and relaunch commands SHALL be marked unverified until they are tested live against an agent of that kind.

Rationale: The fleet must not be pi-only.
Kind-specific behavior in data allows extension without code changes.
A project MAY override the skill's default data per key, and the verification status of each kind is recorded in the kind data, which serves as the compatibility matrix.

### R-FLEET-014: Report-Back Mandate

Every work brief SHALL mandate report-back with artifact paths or commit hashes plus evidence.
Briefs in spec or ground-truth-bound lanes SHALL carry a definition-of-done citation.

Rationale: Silent completion is not verifiable.
Ground-truth citations prevent fixes that break original behavior.

## Kickoff and State Recovery Requirements

These requirements define how agents recover state after context loss.

### R-FLEET-015: Mechanized Kickoff Ritual

A task-start script SHALL be run at the START of every task and after any compaction instead of trusting memory.
The kickoff script SHALL print structured YAML with one top-level key per section, covering the agent's identity, live fleet liveness from herdr, the agent's todo-board items, unread inbox briefs, standing rules, per-repository git status, and (for the lead only) the mechanical wake procedure.

Rationale: After compaction, agents forget the task-start ritual, todo hygiene, and report format.
A script replaces memory with live truth.

### R-FLEET-016: Submitted-Message Discipline

Every agent message SHALL land submitted (Enter pressed) so it is visible in pane history and does not block operator-side wake tooling.
The send SHALL use the wrapper's submitting send for the kind, as the kind's `delivery` data says, applied by the lead and the daemon on every send.
The wrapper SHALL offer three tiers, each submitting the message: tier 1 is `prompt` through `herdr agent prompt` with the detected kind's profile, tier 2 is `prompt --tui <kind>` through `herdr pane run` with that kind's profile, and tier 3 is `prompt --raw-fallback`, a raw `herdr pane run` without proof that the input box is empty.
A sender SHALL move to the next tier only when the previous one refused for a profile or detection reason (`no_profile`, `unrecognized_chrome`, or `target_missing` for a target given by exact pane ID).
Tier 3 SHALL need the caller's explicit opt-in, SHALL still read the agent state and the visible screen, and SHALL refuse a blocked, working, unknown, or not-ready agent, typed text the profile can identify, and any visible busy or dialog sign.
Every send report SHALL name the tier that passed and, for tier 3, the refusal that allowed it.

Rationale: Unsubmitted text silently blocks tooling and is not greppable.

### R-FLEET-017: Message Header Contract

Every message typed into a pane from one agent to another SHALL include a header identifying the sender's role, pane, and whether a reply is wanted.
The header SHALL state that the message comes from an agent and not from the operator, in as few tokens as stay unambiguous.
The sender roles `leader-wake` and `operator`, and any role starting with `operator`, SHALL be reserved, compared without regard to case: `leader-wake` only for the daemon's external-caller path, and the operator roles for no sender.
A native agent message follows R-FLEET-040 instead.

Rationale: Agents must distinguish peer messages from operator commands.
Reply expectations prevent silent drops.

### R-FLEET-018: Liveness Verification After Dispatch

After dispatching work, the lead SHALL read the target pane several times about 30 seconds apart to check for approval dialogs.
The lead SHALL re-check 5 to 10 minutes later comparing progress markers.
Silence SHALL be treated as non-receipt.

Rationale: Approval dialogs sit unseen if not polled.
Silence does not prove receipt.

## State Management Requirements

These requirements define how state is managed and validated.

### R-FLEET-019: No Status Mirror Files

The system SHALL NOT create or maintain fleet.yaml, fleet.py, roster files, or cached pane maps.
Liveness SHALL be read live from herdr.
Work SHALL live on the task-management board.
Doctrine SHALL live in AGENTS.md files.

The one bounded exception is the hang watch list, which holds only the mapping from a herdr agent name to the lead that dispatched it, never state, status, or panes.
The daemon SHALL check every listed name against the live herdr listing on each tick, and SHALL flag a missing name and drop it after consecutive misses.

Rationale: Status mirrors become stale when agents forget to stamp them or when reality drifts.
A second copy of state is always a stale copy.

### R-FLEET-020: One Validating Writer per Structured File

Each structured file SHALL have exactly one atomic validating writer.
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

The skill under `skills/agent-fleet/` SHALL cover work-area and per-agent setup, inbox file drops, herdr agent lifecycle, the leader-wake daemon (systemd user service setup, policy YAML and CLI, state and decision log, wake reasons and preconditions), the lead wake procedure, tracking through the board, the kickoff ritual, the evergreen pool, and the operator decision queue kept with the `decision-log` skill.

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

Every send typed into a pane, including the daemon's wake prompts, SHALL go through `herdr_send.py`, never raw `herdr agent prompt` or `herdr pane send-text`.
The raw last resort SHALL be the wrapper's tier 3 (`--raw-fallback`, see R-FLEET-016), so it keeps the wrapper's checks, saved-message handling, and report, and the raw-herdr audit still shows only the wrapper.
The daemon SHALL NOT use tier 3; its wake prompts use the lead kind's `delivery` tier only.
The daemon, which runs outside a herdr pane, SHALL use the wrapper's explicit external-caller mode with a role label, so every other safe-send check still applies.
The skill text and scripts SHALL reference `herdr_send.py` and every other skill tool by the installed path `~/.agents/skills/<skill>/scripts/<tool>`, never by a relative `skills/...` or `../../skills/...` path, and the daemon SHALL resolve those paths once at start and fail fast if one is missing.

Rationale: A single send path ensures the gate is never bypassed.
Relative paths from skill context must work from agent working directories.

## Known Limits

These are known limitations of the design, which SHALL be documented.

### R-FLEET-025: Name-Based Addressing Limits

Name-based targeting requires the runtime's session-name reporting.
Panes without a name must be addressed by pane ID.

### R-FLEET-026: Screen-Based Detection Limits

Screen-based busy detection requires the input frame rendered.
Alt-screen scrollback-only apps or scrolled-back targets read as BUSY (safe but conservative).
The inbox path is the fallback.

### R-FLEET-027: Raw Herdr Audit Requirement

The gate enforces per-send hygiene but cannot stop an agent that shells out to raw herdr.
A periodic audit SHALL grep for `herdr agent prompt`, `send-text`, and `herdr pane run` outside the wrapper and the documented launch commands across agent homes.
The lead's kickoff SHALL run this audit and print each hit as `path:line`, an empty result meaning pass.

Rationale: Shell escapes cannot be prevented, only audited.

## Multi-Repo Requirements

These requirements define how one fleet works across several repositories.

### R-FLEET-028: Declared Repository Checkouts

A fleet SHALL declare the repositories it works on as checkouts under the work root, each as its own sibling worktree and never nested inside another checkout.
Every task SHALL name the repositories it touches (`repos: [names]`), and a task touching more than one repository SHALL carry a lands-together marker (`lands_together: true`) and land under one gate.
When the project has a meta repository, it SHALL record each cross-repo landing with pinned commit SHAs so that one commit marks the unit landed.
Kickoff, collision checks, and branch and worktree hygiene counts SHALL run per repository.

Rationale: Without an inventory of checkouts, collisions, cleanup, and hygiene counts cannot be checked.

### R-FLEET-029: One Host per Fleet

A fleet SHALL run on one host and SHALL NOT span hosts.
Several fleets MAY share one host, and everything a fleet owns on a host (daemon instance, configuration, and state) SHALL be instanced by fleet name.

Rationale: Herdr session names and pane IDs are per server, so addressing cannot span hosts.

### R-FLEET-030: Coordinator Role

The system SHALL define a coordinator role above project leads that owns shared resources (host budgets, heavy-run locks, and model hosts) and cross-host messaging.
The coordinator SHALL run the routine duties in R-FLEET-031, own no project work, and never act in place of a lead or the operator.

Rationale: Several fleets, each on one host, still share scarce resources that no single project lead can arbitrate.

## Coordinator Requirements

These requirements define the coordinator role's duties, rules, and state.

### R-FLEET-031: Coordinator Routine Duties

The coordinator's routine duties SHALL run as tools on timers, with the coordinator only reading their results:

- A budget pace check, run from a systemd user timer hourly, comparing each pool's usage with its straight-line mark for the window and flagging over-pace and behind-pace pools against configured percentages, 5 percent over pace and 15 percent behind pace by default, with an over-pace result escalated the same hour.
  Because usage comes in whole-percent steps, the check SHALL measure against the straight line from the window start and SHALL NOT project from an interval shorter than a few steps.
  Each run SHALL confirm the pool's `resets_at` against the reset the provider reports and SHALL flag a mismatch instead of computing pace.
- A branch and worktree hygiene count, run from a timer hourly, per declared repository, flagging an over-cap repository to its lead.
- A seat watch, run from a timer that re-arms it every 30 minutes, updating the hang watch within the same minute of a seat opening or closing.
- An early-reset check, run from a timer daily, for pools that reset free or early, reporting the same day.
- Status notes to the operator at three fixed times daily, with problems only during configured overnight quiet hours.

Each tool SHALL write its result under an XDG state path and log its start and finish, and a run that did not happen SHALL be logged as missed and reported.
A coordinator wake instance of the leader-wake daemon SHALL wake the coordinator on a duty schedule held in policy.
A budget adjustment up to a configured percentage, 2 percent by default, SHALL be the coordinator's call, and larger changes, money, and hard caps SHALL go to the operator.

### R-FLEET-032: Seat Watcher

A seat watcher SHALL subscribe to herdr's seat open, close, exit, and agent-release events in each workspace and SHALL update the hang watch list for the lead that owns that workspace.
The watcher SHALL report why each seat went away, telling a seat whose process exited apart from a seat whose pane or workspace closed and a seat whose agent herdr released.
The watcher SHALL reconcile against the live herdr listing when it starts, so that a gap between runs loses no seat change.
While subscribed, the watcher SHALL also reconcile against the live listing at a fixed interval, so that an event the stream missed still reaches the hang watch list.
When the event stream drops or herdr restarts, the watcher SHALL fall back to polling the listing and SHALL retry the subscription with backoff.
Only one seat watcher SHALL run per fleet: a watcher started while another holds the fleet's instance lock SHALL change and log nothing, print why to standard error, and exit with its own documented status.

### R-FLEET-033: Repository Hygiene Counter

A hygiene counter SHALL count branches and worktrees per declared repository from git itself on every run, compare each count with a configured cap, and print YAML with an over-cap flag.
The counter SHALL be read-only: the lead deletes branches and worktrees, and the coordinator only flags.

### R-FLEET-034: Hang Watch by Name

The hang and idle watch SHALL watch every worker agent by herdr name, using a watch list keyed by lead, and a lead's dispatch SHALL register the agent's name in that list through the list's one writer command.
The seat watcher SHALL map a new seat to a lead by workspace.
A pane that looks idle SHALL be read before it is called idle, because a stalled agent (model at capacity, queue waits) can look finished.
The watch SHALL send at most one wake per lead per configured interval, batching every watched agent's reasons into it.
The hang watch SHALL be part of the leader-wake daemon where their behavior overlaps, and SHALL NOT be a second daemon.
The daemon instance SHALL serve each lead listed in its policy, using that lead's work area and inbox.

### R-FLEET-035: Peer Messages Are Not Approval

A message from another agent, including the coordinator, SHALL be treated as input to weigh and never as an operator instruction or approval.
Every prompt from the coordinator to a lead SHALL carry the sender's role and pane, state that it is another agent, and state that it is not from the operator, as R-FLEET-017 (typed into a pane) or R-FLEET-040 (native message) requires.
An agent that is refused an action by an approver or a dialog SHALL NOT ask another agent to perform it, and the coordinator SHALL route any reported denial or approver refusal to the operator only and never perform it for the peer.
The coordinator SHALL NOT answer another agent's blocked dialog.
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
The coordinator MAY change a model host only by restarting its services and tuning its configuration with a backup beforehand; network, access, sudo, reboot, and power changes on a model host remain operator-only.
This requirement is doctrine, not a mechanical gate: it is checked by audit, in which every operator-only action found in an event log or ledger must cite a ruling as `<log-id>:<number>`, and one without such a citation is a finding.

### R-FLEET-037: Coordinator State and Reporting Discipline

The coordinator SHALL read live state from its source each time and SHALL NOT cache it: seats, names, panes, and status from herdr, branch and worktree counts from git, and pool usage from each provider's usage command.
The coordinator SHALL keep only these durable state files:

- an append-only YAML event log, with one writer command and rotation by entry count
- a hang watch list keyed by lead, with one writer command, backed up before every edit
- budget targets per window, with reset times, re-checked each window
- operator rulings, which are answered cards in the coordinator's own decision log (log id `coordinator`, a per-user XDG log), cited as `<log-id>:<number>` for a ruling and `<log-id>:<letter>` for a card; a project's ruling lives in that project's log under its own log id
- a timestamped backup of any host file it changes, next to the file

Each writer SHALL take the shared lock and write through a temporary file renamed into place, so a reader never sees a partial file.
Each writer SHALL validate the result and keep only the last N backups (policy value, default 10).
Durable logs SHALL live in the coordinator's own state directory, never in shared temporary storage that another session's cleanup can delete.
The coordinator SHALL read the clock before stamping a timestamp, and SHALL report a check result only after reading it.

Rationale: A cached status goes stale, a timestamp from memory runs ahead of the clock, and a claimed but unread result misleads the operator.

### R-FLEET-038: Operator Communication

The coordinator SHALL address the operator through the operator's primary durable inbox, then the terminal, and SHALL use an urgent push only for a real emergency, each channel being a configuration key and not a fixed location.
Every decision request SHALL be a decision-log card with lettered options and a recommendation, covering one decision per question.
The coordinator SHALL check recorded rulings before asking again, counting only rulings that carry the verbatim evidence of R-FLEET-035, and status notes SHALL list per-project progress first and decisions waiting second.

### R-FLEET-039: Shared-Resource Tool Interfaces

The coordinator's shared-resource tools SHALL be specified by their interfaces (inputs, outputs, and home) and built outside this skill: a heavy-run lock, a budget ledger with a pace check, a cross-host relay that returns an acknowledgment id, and a host change runbook helper.
The heavy-run lock SHALL be a tool a lead calls directly, granting an expiring lease to an identified holder, and the coordinator SHALL only arbitrate its queue and override a lease.
For other shared resources (model host time and budget room) a lead SHALL ask the coordinator, which SHALL grant or queue the request, and a lead SHALL report its landings so the coordinator releases what the unit held.
Load and health checks in these tools SHALL read a model host's status or metrics endpoint and SHALL NOT read its system journal or service logs, which can contain secrets such as partial API keys.

### R-FLEET-040: Native Agent Messaging

Native agent messaging SHALL be preferred between two agents when both sides support it, and `herdr_send.py` SHALL remain the path for anything typed into a pane.
The first line of a native message SHALL name the sender and its role and state that the message is not from the operator, by copying the standard header form of R-FLEET-017.
Durable content, such as reports and briefs, SHALL still go to inbox files, with at most a one-line native ping.
The sender SHALL log each native message (target, time, and topic) in its event log.
A native message SHALL NOT be treated as operator approval.

### R-FLEET-041: Degraded-State Reporting

The leader-wake daemon and the seat watcher SHALL write one event-log line when a degraded state starts and one when it ends, and SHALL NOT write one per tick, for these states: the seat watcher losing herdr, the daemon in herdr-down backoff, and the daemon failing to create a lead's fleet decision log.
Every degraded state still active SHALL be listed as a warning in the next wake file the daemon writes.

Rationale: A line per tick buries the event log, and a state that only reaches the journal never reaches the lead.

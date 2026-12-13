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

Each agent SHALL have its own home directory, placed by the agents file template of R-FLEET-068 and by default under the configured agent files root, containing its own AGENTS.md and runtime working directory.
Agents SHALL be launched with their home directory as the working directory so the runtime auto-loads that agent's AGENTS.md.

### R-FLEET-004: Work Root Environment Variable

The system SHALL support an `AGENT_WORK_ROOT` environment variable that specifies the project work root.
Tools SHALL resolve the work root in this order: `AGENT_WORK_ROOT` when set, otherwise the directory found by the fleet configuration discovery of R-FLEET-070, which with no fleet configuration is the nearest directory holding `agent_files/` found by walking up from cwd, otherwise an error naming both.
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

Each agent SHALL have an inbox directory, placed by the inbox template of R-FLEET-068, for receiving structured reports and messages from other agents.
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
When a lead's policy configures no coordinator, that lead SHALL take the coordinator's small calls for its own fleet, as R-FLEET-051 states, and SHALL read the timed check results as the coordinator would.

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

## No-Idle Requirements

These requirements define how leads and the coordinator avoid ending a wake idle, how the daemon checks the outcome, and how notional work is bounded by backends and budgets.

### R-FLEET-044: No Idleness

A lead or the coordinator SHALL NOT end a wake idle with nothing in motion.
When a lead is woken for `backlog-review` and its board has no actionable work, it SHALL, in that same wake, reach one of these outcomes:

- refill the board from directed sources, which are operator decisions, open issues, approved plans and specifications, and review findings on its own work;
- queue notional work under R-FLEET-046;
- record a `blocked: need direction` card in the decision log and escalate to the coordinator and the operator.

For a `running-review` wake, work already in motion SHALL count as an outcome.
A wake that ends with none of these outcomes SHALL be a protocol violation.
Workers SHALL NOT be bound by this requirement: a worker that finishes reports done and waits, and keeping workers fed stays the lead's duty under R-FLEET-010.

Rationale: A lead that acknowledges a wake and returns to idle leaves the fleet stalled with no signal to anyone.

### R-FLEET-045: Never Invent Directed Work

A lead SHALL NOT invent directed work to satisfy R-FLEET-044.
Work that does not trace to a directed source SHALL be either labeled notional work under R-FLEET-046 or not started.

Rationale: Invented work looks like an operator decision on the board and is acted on as one.

### R-FLEET-046: Notional Work Limits

Notional work is speculative work a lead proposes on its own initiative.
Notional work SHALL be allowed only when both hold:

- its output lands as a separate branch, draft, or report that the operator can reject without unwinding anything else, and it never merges, publishes, or changes shared state on its own;
- it runs on a seat backed by local inference, or on a cloud-backed seat only inside a budget allowance or operator grant under R-FLEET-056 and R-FLEET-057.

Notional work SHALL be labeled as notional on the board and in its output, and SHALL yield at once when directed work arrives.

Rationale: Notional work must be cheap to review and discard and must not spend metered budget the operator has not opened.

### R-FLEET-047: Single Home for the No-Idle Wording

The no-idle rule's full wording SHALL live once, as a "No idleness" rule in the `agent-fleet` skill.
The daemon's default review prompts, the violation prompt, the kickoff seed text, and the example `AGENTS.md` SHALL carry a short form that points to that rule.
An existing fleet policy SHALL keep its old prompt text until its prompt keys are cleared, the upgrade note SHALL say so, and kickoff SHALL seed new leads with the new text.

Rationale: One wording cannot drift from itself.

### R-FLEET-048: Lead Outcome Checks

After every `backlog-review` and `running-review` wake, the daemon SHALL check for a visible outcome within a configured window, 10 minutes by default.
A visible outcome SHALL be any of: a board change, a dispatch, a notional-work entry, or a `blocked: need direction` card.
For `running-review`, work already in motion SHALL also count as a visible outcome, so a miss means nothing is moving and the lead did nothing.
The daemon's outcome check SHALL stay independent of the lead and SHALL NOT be judged by the lead.
An outcome SHALL be work evidence and never pane status, and a wake deferred for an occupied input box SHALL NOT count as a miss.

Rationale: A check that depends on the lead's own claim cannot catch a lead that does nothing.

### R-FLEET-049: Lead Escalation Ladder

A window that closes with no visible outcome SHALL be a miss, and the daemon SHALL climb this ladder:

1. First miss: wake the lead again with a firmer no-idle violation prompt that names the outcome it missed.
2. Second miss: alert the coordinator, who MAY steer or restart the lead.
3. Third miss, or a lead pane that is hung or unreadable: alert the operator.

A lead SHALL have one ladder across both review wake reasons and the violation wake, a miss SHALL be recorded once per outcome window and not per delivery attempt, and a violation wake blocked by wake preconditions SHALL be retried on later eligible ticks.
A rotation of the event log SHALL NOT restart a ladder below its last recorded rung, and each rotation SHALL carry each ladder's newest miss or outcome-check line forward into the new log, marked as carried and otherwise unchanged.
The daemon SHALL NOT answer an approval dialog, which is a blocked state carded to the operator.
A lead or coordinator pane SHALL count as hung or unreadable when herdr reports it blocked or unknown, or a read fails, continuously for one outcome window.
A lead that stays missing, not found by name in its workspace, for one full outcome window SHALL raise one operator alert per episode whether or not an outcome check is open, naming the cause and the remedy, and finding the lead SHALL end the episode.
Before a lead counts as missing, the daemon SHALL fall back to matching the lead's name against the seat's tab label and terminal title, SHALL accept exactly one matching seat with a visible warning, and SHALL treat more than one match as missing and never guess.
A wake that finds a lead or a watched seat only by fallback or missing by name SHALL carry the herdr rename fix for the lead to run, and the fix SHALL end once the names are fixed.
Amended: a missing-lead operator card SHALL fire at the first full outcome window regardless of backoff and SHALL re-fire every four hours by default while the episode stays open, and the card and wake SHALL give the rename remedy only when the installed herdr has `herdr agent rename`, and otherwise say to restart the agent under the name.
Amended: a lead pane that is hung or unreadable for one outcome window before any delivered wake, so with no outcome check open, SHALL raise the same operator alert, one per episode, unless the lead is missing, which has its own alert.
Amended: a coordinator pane that is hung or unreadable for one outcome window before any delivered duty wake SHALL likewise raise the coordinator's operator alert, one per episode, and each such alert SHALL write its operator-rung miss line before it acts, counted in the ladder like any miss.
Amended: for a lead or coordinator hung before any delivered wake, a card or alert that fails SHALL be logged and retried on a later tick, and the episode SHALL stay open until it succeeds.
A visible outcome SHALL reset the ladder, and every rung SHALL be written to the fleet event log.
The miss count SHALL be read back from the fleet event log, where the daemon records each review wake and its outcome.

Rationale: Escalating by steps gives a lead one firmer chance before a human is pulled in.

### R-FLEET-050: Coordinator Outcome Checks

The daemon SHALL check every coordinator duty wake for a visible outcome within the same window as R-FLEET-048.
A visible outcome SHALL be an outcome line the coordinator itself records in the fleet event log, naming the duty wake and stating that it acted, escalated, or found nothing needed doing; lines the daemon writes SHALL NOT count.
A none-needed line SHALL count only for a duty wake that carried no flag needing action, a duty wake being flagged when a duty result it carries reports a flag or a due result is missing or stale, as read by the daemon from the result files.
An unknown flag value, a malformed flag field, or an unreadable result file SHALL count as a flag.
The daemon SHALL write one operator alert per escalation episode and not one per window.
The coordinator's ladder SHALL be:

1. First miss: wake the coordinator again with a firmer no-idle violation prompt.
2. Second miss, or a coordinator pane that is hung or unreadable: alert the operator through the coordinator's operator inbox, and through an urgent push only where the policy already uses one for a real emergency.

A coordinator's misses SHALL end with the operator, since no one sits above it.

Rationale: A coordinator that goes quiet needs the same check, and only the operator sits above it.

### R-FLEET-051: Self-Coordinating Lead

A lead whose policy points to no coordinator inbox has no coordinator, and nothing SHALL be inferred from what happens to be running.
Without a coordinator, the lead SHALL take the coordinator's small calls for its own fleet: pool target adjustments within the small-adjustment limit of R-FLEET-031, and reading the timed budget pace and backend check results as the coordinator would.
The small-adjustment limit SHALL cover pool targets only.
Allowances, reserves, reset-eve windows, and grants SHALL be operator settings that neither a coordinator nor a self-coordinating lead changes.
Larger calls, money, hard caps, and grants SHALL still go to the operator.
On the ladder of R-FLEET-049, the coordinator rung SHALL be skipped for such a lead, so a second miss, or a hung or unreadable pane, goes to the operator.

Rationale: A fleet with no coordinator still needs its small calls made, and it must not widen settings only the operator owns.

### R-FLEET-052: Local Seats Marked in Policy

The fleet policy SHALL say which seats run on local inference and on which backend, matched by agent kind plus model or by a seat-name pattern, and SHALL be set through `leader-wake-policy`.
A seat's backend SHALL be derived live by matching its kind and model against the policy, and not recorded in fleet state.
A seat the policy does not mark as local SHALL count as cloud, so a missing or wrong entry can only block local notional work.

Rationale: Treating an unmarked seat as cloud errs toward spending nothing.

### R-FLEET-053: Backend Registry

A plain YAML backend registry SHALL list, for each backend, its endpoint, the models it serves, its total lanes (the concurrent requests it can serve), its status (available, reserved, away, or suspect), and the lane limits the operator sets for each host or fleet that shares it, each citing the ruling behind it.
The registry SHALL be configuration, like the policy, and not fleet state.
The real registry SHALL belong to the private configuration, because it names private hosts and endpoints, and the public repository SHALL carry only its schema and an example.

Rationale: Backend addresses and limits are private and change by host, so they belong in configuration and not in the public repository.

### R-FLEET-054: Lane Limits Are Visibility Only

The fleet SHALL give leads visibility into backends and SHALL NOT provide a checkout mechanism.
Several backends MAY serve local models, each with its own limits such as the concurrent requests or threads it can serve, and the fleet policy and backend registry SHALL take those limits into account.
Several fleets on one host MAY share a backend, and each lead SHALL see the backend's live load, which includes the other fleets' use.
The daemon SHALL NOT lease, lock, or refuse a dispatch by backend capacity.
A lead SHALL stay within its fleet's lane limit on each backend, nothing SHALL enforce it, and a wake SHALL mark a fleet that is over its limit.
Backend use SHALL be read from the backend's own reported load and not from seat processes, because an idle local seat keeps its process but uses no lanes.
Capacity shares between fleets SHALL stay operator rulings, and a lead that needs more than its share SHALL ask through the decision log.

Rationale: Leads, not the daemon, know their work, so visibility lets them stay within a share without a lock that can strand work.

### R-FLEET-055: Backend Section in Review Wakes

Every `backlog-review` and `running-review` wake SHALL carry a short backend section with one line per backend the fleet uses.
Each line SHALL give the backend's status, its live load read from the backend's own status endpoint within a short timeout or `load unknown` when no endpoint answers, and this fleet's seats on it against this fleet's lane limit there.

Rationale: A lead can only stay within its share if each wake shows the backend's real load and its own seats on it.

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

Rationale: Closing seats at a hard cap overshoots it, and a leftover allocation that expires at reset is free to spend.

### R-FLEET-057: Operator Grants and Lower-Only Overrides

An operator grant SHALL be a time-boxed decision card naming a pool, an amount, and an expiry, and SHALL cite its ruling as `<log-id>:<number>` under the evidence rule of R-FLEET-035.
A grant SHALL replace the reserve, pace gate, and reset-eve limits, and only those, for its pool, amount, and expiry.
Notional work under a grant SHALL still use only the pool's cheap models, unless the grant itself names models, and the burn check SHALL stay in force.
A grant whose recorded start baseline is missing SHALL be treated as fully spent, and a grant on a pool whose meter cannot be read SHALL NOT start.
A fleet MAY lower a pool's allowance and SHALL NOT raise it.

Rationale: A grant needs a recorded ruling so spending beyond the allowance stays an operator decision, and a fleet that can only lower an allowance cannot widen it.

### R-FLEET-058: Never-Automatic Notional Work

Notional work SHALL run on these only under an operator grant and never automatically:

- a money pool, such as paid extra usage or API credit;
- a pool whose meter cannot be read or reads stale;
- an overnight or quiet-hours burst with no one watching.

Rationale: Spending money or working blind on usage, or with no one watching, is the operator's call each time.

### R-FLEET-059: Budget Meter Reader

Each budget pool in the policy SHALL name the command that prints its usage, and the fleet SHALL provide one meter reader that runs it within a timeout and records the reading with a timestamp as an entry in the fleet event log, without adding a state file.
The pace gate, the budget pace check, and a self-coordinating lead SHALL share that reader.
A failed command, or a reading older than a configured age, SHALL count as unreadable, meaning no notional work on that pool.
Usage SHALL be read from each provider's own meter, and pace decisions SHALL use the window's straight-line mark and not the short-term rate, because meters move in whole-percent steps.

Rationale: A guessed or stale reading can overspend a budget the operator did not open.

## Liveness and Board Integrity Requirements

These requirements define how a silent daemon is detected and how malformed board tags fail safe.

### R-FLEET-060: Daemon Heartbeat

The leader-wake daemon SHALL record a heartbeat in an existing record at the end of every completed tick, including a tick that completes with a skip, so that a heartbeat means the daemon is alive and ticking.
A heartbeat older than two tick intervals SHALL be flagged by a status command and in every wake the daemon writes.
Amended: the daemon SHALL record its planned next wake with the heartbeat, and a heartbeat SHALL count as stale once it is older than that planned sleep plus one tick interval, the sleep counted as at least one tick interval and at most one hour, so a herdr backoff never reads as a stalled daemon.

Rationale: A daemon that stays alive but fires no wakes silently disables every no-idle check.

### R-FLEET-061: Outside Watchdog

A watchdog run by the platform scheduler, and not by the daemon, SHALL be installed alongside the daemon unit.
The watchdog SHALL raise one operator alert per stale episode, as a keyed file in the operator inbox whose open file is the episode record, when the heartbeat is older than two tick intervals or when the daemon is not running while enabled, and SHALL note recovery.
The watchdog SHALL NOT restart or kill the daemon.

Amended: the watchdog SHALL also raise one card per episode when the daemon is running or enabled and the herdr server stays unreachable for one outcome window, SHALL NOT card on herdr's own service unit state, and SHALL NOT start or restart anything.
Amended: a fresh heartbeat SHALL count as a live daemon for the herdr-unreachable alert, so a scheduler that cannot answer or does not manage the daemon SHALL NOT suppress that alert.

Every operator alert file SHALL carry a key in its name and content.

Rationale: A check inside the daemon cannot see that the daemon has stopped checking.

### R-FLEET-062: Well-Formed Board Tags

Board task tags SHALL be a list of strings, and the task tool SHALL refuse to write a tag value that is not a list of strings.
A task whose tags are malformed SHALL be warned about visibly in the lead's wake, SHALL NOT count as a pool task, and SHALL count as notional work on every pool when it is an in-progress task on a non-local seat.

Rationale: A malformed tag must only ever block work and never hide spend.

### R-FLEET-063: Desktop Notification of Operator Cards

Every operator card or alert the fleet raises, such as for a missed outcome, a hung or missing lead, a stuck input, a coordinator alert, or a stale daemon, SHALL send one desktop notification when the card is raised, once per episode and never per tick, and the end of a missing-lead or watchdog episode SHALL send one recovered notification.
The notification SHALL be sent without a shell, bounded by a timeout, with text sanitized to one line and length-capped, and SHALL name the fleet, the lead, the reason, and where the card is.
Delivery SHALL work on freedesktop desktops, macOS, and Windows under WSL, and desktop notification SHALL be configurable as auto, on, or off, SHALL be best-effort, and SHALL never block or delay the card, with one degraded warning per episode when the notifier fails.

Amended: the notifier's success or failure SHALL be recorded for each card, a failed notification SHALL NOT be treated as delivered, and quiet hours SHALL suppress notifications except those for daemon-down and herdr-unreachable cards.

Rationale: Repeated failures that sit in a log go unseen, and the card stays the record of truth.

### R-FLEET-064: Lead Lookup Order

The daemon SHALL find a lead's seat by herdr agent name in the workspace matched by its label, then by a remembered anchor of pane, terminal, kind, and working directory taken from the last name match and valid only for the same herdr server instance, then by the name, tab label, and terminal title fallback, and otherwise treat the lead as missing.
A changed agent session on a matching anchor SHALL still be the lead and SHALL be logged and not treated as missing.
Fallback lookups SHALL exclude worker kinds and SHALL strip control characters and spinner glyphs from titles before matching.

Rationale: Herdr workspace ids and agent names do not survive a server restart, so a lead needs identity that does.

### R-FLEET-065: Wake Identity

Every wake SHALL carry a unique wake id, and the lead SHALL acknowledge a wake by echoing its id to the fleet event log.
A retry after an ambiguous send, a timeout or a result that cannot be classified as delivered or not delivered, SHALL reuse the same id and SHALL be recognizable as a retry, so that outcome checks and miss counts count a wake once.
An acknowledgement SHALL NOT count as an outcome.

Rationale: Without an id, a retried wake looks like a second wake and doubles the miss count.

### R-FLEET-066: Safe Board and State Writes

Every board write, including the todos tool's, and the daemon's state writes SHALL go through the one shared YAML writer for each file.
The board and the daemon's state file SHALL be written only through the YAML writer, to a temporary file that is parsed back before it is renamed into place, keeping the last good copy.
A board that fails to parse SHALL raise one operator card per episode, the daemon SHALL keep using the last good copy and say so as degraded in each wake, and it SHALL NOT skip the board silently.

Rationale: A half-written or hand-damaged board must not stop the fleet, and the stoppage must not go unseen.

## Agent File Layout Requirements

These requirements define the configurable file layout of agent homes and inboxes, and the fleet configuration file that holds it.

### R-FLEET-067: Fleet Configuration File

The system SHALL read fleet configuration from a file named `fleet-config.yaml`, which replaces the former `agent-kinds.yaml` override.
The file SHALL accept these keys: `root`, the agent root directory relative to the work root; `layout.agents_file` and `layout.inbox`, the path templates of R-FLEET-068; and `kinds`, the agent-kinds map of the former override.
Every key SHALL be optional, and an absent key SHALL take the built-in default that reproduces the layout the system had before the file existed.
Entries under `kinds` SHALL merge over the built-in agent kinds key by key, as the former override did.

Rationale: One file for every fleet setting removes the fixed location that tied the layout to `agent_files/`.

### R-FLEET-068: Configurable Agent File Layout

The system SHALL resolve each agent's `AGENTS.md` path from the `layout.agents_file` template, and each agent's inbox directory from the `layout.inbox` template, both relative to the work root.
A template SHALL accept only the placeholders `{Name}`, `{name}`, and `{root}`, and any other placeholder SHALL be a configuration error.
The `root` value and each resolved template SHALL stay inside the work root, and an absolute path or any `..` escape SHALL be a configuration error that names the key.
The inbox SHALL keep a fixed `read/` subfolder of the resolved inbox directory for drained items, and that subfolder SHALL NOT be configurable.
An agent's home, its working directory, SHALL be the directory part of its resolved agents file path.

Rationale: A project can keep agent homes and inboxes where its own conventions put them, such as `agents/{Name}/AGENTS.md` with inboxes at `agent_files/_inbox/{name}/`.

### R-FLEET-069: Case-Insensitive Folder Matching

The system SHALL match agent folders case-insensitively, so a folder found on disk matches whichever case a template placeholder or a caller supplies.
When two folders that a lookup could match differ only in case, the system SHALL stop with a hard error that names both folders.
Kickoff `--as` SHALL accept the agent name in any case.
Kickoff SHALL infer the agent from the working directory by matching the directory part of the agents file template, in reverse and case-insensitively, against the working directory and its ancestors.

Rationale: Case-preserving and case-folding filesystems must give one answer, and a name typed in a different case must still reach the same agent.

### R-FLEET-070: Fleet Configuration Discovery and Precedence

The system SHALL find the project fleet configuration by walking up from the working directory, and the first directory that holds `fleet-config.yaml`, or `agent_files/fleet-config.yaml`, or the legacy file of R-FLEET-071, SHALL be the work root.
The system SHALL accept a `--config` flag and an `AGENT_FLEET_CONFIG` environment variable that name the project configuration file directly.
The system SHALL also read an optional user-wide file at `${XDG_CONFIG_HOME:-~/.config}/agent-fleet/fleet-config.yaml` as a base layer, and the project file SHALL merge over it key by key.
Precedence SHALL be, highest first: the flag, the environment variable, the project file, the user-wide file, and the built-in defaults.
The user-wide file alone SHALL be enough to activate a layout.
With no project file, no flag, and no environment variable, the system SHALL behave as it did before the configuration file existed, apart from any user-wide file.
The `AGENT_WORK_ROOT` variable of R-FLEET-004 SHALL still name the work root when set.

Rationale: A person can set one layout for every project they work in and let a single project differ.

### R-FLEET-071: Legacy Kinds File Fallback

When a work root holds no `fleet-config.yaml`, the system SHALL read the legacy `agent-kinds.yaml` override in its place, taking its agent-kinds map as `kinds`.
Each use of the fallback SHALL print a visible deprecation warning in the kickoff output.
When a work root holds both `fleet-config.yaml` and `agent-kinds.yaml`, the system SHALL stop with a hard error.
The fallback SHALL stay until a later, separate change removes it.

Rationale: Existing fleets keep working while they move to the new file, and a half-migrated fleet is reported and not guessed at.

### R-FLEET-072: Layout-Driven Agent Discovery

The audit SHALL discover agents from the `layout.agents_file` template, by matching the directory part of the template as a glob, and SHALL NOT assume a fixed `agent_files/` location.
The audit SHALL skip discovered names that start with an underscore.

Rationale: A fleet with a custom layout must be audited where its agents live.

### R-FLEET-073: Task Board Path is Independent of the Layout

The task board path SHALL stay governed by the fleet policy value `work.todos`, and the layout configuration SHALL NOT hold a board path.
When `work.todos` is not set, the board path SHALL default to `{root}/_todos/todos.yaml` under the work root, with `root` from the fleet configuration.

Rationale: The board is shared across agents and has one existing owner, so a second source for its path would let the two disagree.

### R-FLEET-074: Decision Log Follows the Layout

The decision log's default file SHALL be `{root}/lead/decisions.yaml` under the work root, with `root` taken from the fleet configuration, and the fleet configuration SHALL be found by the discovery and precedence of R-FLEET-070, including the user-wide file.
An explicit `--file` or `DECISION_LOG_FILE` SHALL still win over the default.
A decision log with no fleet configuration SHALL keep today's default of `agent_files/lead/decisions.yaml`.

Rationale: The log lives in the agent root, so moving the root must move the log with it.

### R-FLEET-075: Agent Identity Follows the Layout

The agent recorded in a decision-log answer SHALL be the agent whose home, as the agents file template of R-FLEET-068 places it, holds the current directory, and a name that starts with an underscore SHALL NOT be recorded.

### R-FLEET-076: Derived Lead Inbox Follows the Layout

The default inbox derived for a lead in the leader-wake policy SHALL be the `layout.inbox` template of R-FLEET-068, resolved for the lead's name under the lead's work area.
An inbox set explicitly in the policy SHALL be kept as written.

Rationale: A lead's wake files belong in the same inbox place as every other agent's reports.

## Tolerant CLI Requirements

These requirements make every command-line tool that an agent invokes from a published skill forgiving of the slips an agent makes, and only of those slips.
The [Tolerant CLI](cli-tolerance.md) specification describes how each requirement is met.
The tools in scope are `decision_log.py`, `herdr_send.py`, `todos.py`, `kickoff.py`, `leader_wake_policy.py`, `meter_reader.py`, `event_log.py`, `leader_wake.py`, `leader_wake_watchdog.py`, `seat_watch.py`, and `repo_hygiene.py`.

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
Prefix abbreviation of switches SHALL stay exactly as the standard argument parser provides it, and no tool SHALL add abbreviation matching of its own.

Rationale: A wrong guess runs the wrong command; an error costs one retry.

### R-FLEET-084: One Shared Helper

The tolerance behavior of R-FLEET-077 through R-FLEET-083 SHALL be implemented once, in a shared standard-library-only helper under `skills/_lib`, and no tool SHALL carry its own copy.
Each tool SHALL supply only its synonym table, its letter arguments, and its derived defaults.

Rationale: One mechanism per concern keeps every tool's tolerance identical and testable once.

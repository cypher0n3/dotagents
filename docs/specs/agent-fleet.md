# Agent Fleet Coordination

## Overview

This specification describes the autonomous agent fleet system, in which a supervisor (lead) coordinates multiple worker agents in herdr panes through file-based coordination.
The system builds on `skills/herdr/scripts/herdr_send.py` for safe sends and `skills/task-management` for work tracking.
The `agent-fleet` skill covers fleet setup, the leader-wake daemon, the kickoff ritual, and the dispatch protocol.
The operator decision queue is kept with the standalone `decision-log` skill, which the [Decision Log](decision-log.md) specification defines; this specification depends on it without defining it.

Traces To: R-FLEET-001 through R-FLEET-041 in [Agent Fleet Coordination Requirements](agent-fleet-requirements.md)

## Directory Layout

Traces To: R-FLEET-002, R-FLEET-003, R-FLEET-004, R-FLEET-006, R-FLEET-010, R-FLEET-011, R-FLEET-019, R-FLEET-028

A project work area using the agent fleet system organizes files as:

```text
<work-root>/
  AGENTS.md                       fleet-wide rules (auto-loaded by every agent)
  repos/
    <name>/                       declared repository checkout (sibling worktree, never nested inside another checkout)
  agent_files/
    <agent-name>/                 per-agent home: AGENTS.md + runtime dir
    _todos/todos.yaml             task board (THE work source, including evergreen pool tasks, managed by task-management CLI)
    _inbox/<target>/              inbox for file drops, one directory per agent
      read/                       drained inbox items
    agent-kinds.yaml              optional per-project agent-kinds override (merged key by key)
    lead/
      dispatch-protocol.md        standing dispatch mechanics for lead
```

The layout has no `lead/evergreen-units.md` and no `lead/decision-queue.md`.
Evergreen pool units are board tasks tagged `pool` (`tags: [pool]`), because the task board is already the single work source and a second work list would duplicate it.
The operator decision queue is a decision log kept by the `decision-log` skill at `agent_files/lead/decisions.yaml`, as the [Decision Log storage rules](decision-log.md#storage) define.

Durable agent material lives in `agent_files/`, never in the repo and never in `/tmp`.
Agents are launched with cwd set to their home directory so the runtime auto-loads that agent's AGENTS.md.
Briefs carry only current state plus task; doctrine lives in AGENTS.md files and skill references.

The system deliberately does NOT create or maintain `fleet.yaml`, `fleet.py`, roster files, or cached pane maps:

- Liveness comes from `herdr agent list` and `herdr agent get`, read live.
- Work comes from `agent_files/_todos/todos.yaml`, managed by `skills/task-management`.
- Doctrine comes from AGENTS.md files, skill references, and `dispatch-protocol.md`.
- Repository inventory comes from the declared `repos/<name>/` checkouts (see Multi-Repo Fleets).
- Pane addressing comes from herdr session names and pane IDs.

The `AGENT_WORK_ROOT` environment variable specifies the project work root.
Tools resolve the work root in this order: `AGENT_WORK_ROOT` when set, since an explicit setting beats inference, otherwise the nearest `agent_files/` found by walking up from cwd (which works from agent homes and from inside `repos/<name>/` checkouts), otherwise an error naming both.
Nested work roots are not supported; the sibling-worktree rule prevents them.

## Skill Structure

Traces To: R-FLEET-022, R-FLEET-023, R-FLEET-024

The skill under `skills/agent-fleet/` covers the complete fleet lifecycle.
The skill name `agent-fleet` describes its purpose: coordinating a fleet of autonomous agents.
The skill DEPENDS ON but does NOT duplicate `skills/herdr`, `skills/task-management`, and `skills/decision-log`.

The skill covers:

- Fleet and per-agent setup (work-area layout, agent homes with AGENTS.md, inbox directories).
- Agent lifecycle in herdr (launch, relaunch with continuity, addressing, teardown).
- Leader-wake daemon (setup as systemd user service, policy file and CLI, wake reasons and preconditions).
- Lead wake procedure (order of operations, evergreen pool as marked board tasks, dispatch mechanics).
- Kickoff ritual (task-start script invocation, state recovery after compaction).
- Tracking work through the task board (task-management CLI usage).
- Operator decision queue (use of the `decision-log` skill: cards, silent defaults, staleness checks).
- Multi-agent-kind support (agent-kind-specific task delivery and relaunch).
- Multi-repo fleets (declared checkouts, per-repo checks, lands-together tasks) and the coordinator role (rules, routine duties, and the seat watcher and hygiene counter tools).

The skill's SKILL.md follows repository skill authoring standards: imperatives, one H1, no bold lead-ins, no fragments, no embedded examples.
Supporting material (policy schema, agent-kinds data, example AGENTS.md, decision-log card reference, kickoff usage, fleet and leader-wake setup, coordinator interfaces, and systemd unit templates) lives in `skills/agent-fleet/references/`.

The kickoff entry point is `skills/agent-fleet/scripts/kickoff.py`, a thin script with its logic in the `agent_fleet_lib/` package, matching the herdr skill's `herdr_send.py` and `herdr_lib/` layout.
Agents run it from their home directory as `python3 ~/.agents/skills/agent-fleet/scripts/kickoff.py`, so one installed copy serves every project, no stale per-project copy exists, and no `PYTHONPATH` setup is needed.

The fleet tools are Python with the standard library only, as defined in Shared Libraries.

## Shared Libraries

Traces To: R-FLEET-020, R-FLEET-023

The fleet tools are Python with the standard library only, with no `requirements.txt` and no `pip install`.
Two shared in-repository resources replace the third-party packages the task-management tool uses:

- A round-trip YAML subset library at `skills/_lib/yaml_lite/`, inside the existing `python_roots`.
  It handles only the YAML our tools write: block mappings and sequences, plain and quoted scalars, `|` block scalars, comments, and the empty flow forms `[]` and `{}`.
  It preserves comments and key order on rewrite and rejects anything outside that subset with a clear error rather than misreading it.
  It grew from the parser in `.ci_scripts/agent_front_matter.py`, and [YAML Lite and Schema Lite](yaml-lite.md) defines the subset.
  It is not `ruamel.yaml`, which is not vendored.
- A small hand-written validator for the JSON Schema subset the fleet schemas use, kept beside the YAML library, since `jsonschema` cannot be vendored (its `rpds-py` dependency is Rust).

The skill validators must skip `_`-prefixed skill folders, because `skills/_lib/` is a shared library and not a skill.
The task-management `todos.py` tool uses the same library and has no `requirements.txt`.
The in-repository library counts as part of the repository, not as a dependency, so R-FLEET-023 keeps its stdlib-only rule.

## Safe-Send Integration

Traces To: R-FLEET-005, R-FLEET-016, R-FLEET-024, R-FLEET-040

The system uses the existing `skills/herdr/scripts/herdr_send.py` for every agent-to-agent send typed into a pane.
Native agent messaging is preferred when both sides support it (R-FLEET-040): the first line of a native message copies the standard header form, `[agent <role>@<pane id>, not operator]`, durable content such as reports and briefs still goes to inbox files, and the sender logs each native message (target, time, and topic) in its event log.
The herdr skill implements:

- Busy detection: empty input box verified from visible screen.
- Fail-closed policy: unverifiable input frame, unsubmitted text, or blocked dialog all refuse the send.
- Working target handling: working targets are allowed by default, because every supported agent queues or steers a message it receives while working, so senders rely on that built-in handling and never rebuild queuing on top.
  Only `--disable-working` refuses them with exit 12; it is a rare opt-in, not for routine use, and no caller in this repository passes it.
- Multi-line refusal: only single-line sends are allowed; long content goes to file drops.
  The daemon's wake prompts follow this rule too: the wake body is a file drop and the typed line is a fixed one-liner (see Leader-Wake Daemon).
- Wait and retry: `--wait SECONDS` retries while busy up to a timeout.

Sends follow three tiers, each tried only when the one before refused for a profile or detection reason ([Safe Sends](../../skills/herdr/references/safe-send.md) is authoritative):

1. Tier 1, `herdr_send.py prompt <target>`: the detected kind's TUI profile proves the input box empty, then `herdr agent prompt` sends and submits.
2. Tier 2, `herdr_send.py prompt <target> --tui <kind>`: that kind's profile proves the input box empty, then `herdr pane run` types the text and presses Enter; Xorc, which herdr cannot prompt, always uses this tier.
3. Tier 3, `herdr_send.py prompt <target> --tui <kind> --raw-fallback`: the caller opts in, and the wrapper sends through `herdr pane run` without that proof.

Tier 3 applies only when the checks refused with `no_profile`, `unrecognized_chrome` (an empty prompt row above a line the profile does not know, such as a new status bar), or `target_missing` for a target given by exact pane ID (herdr lost detection of the agent).
It never applies after `typed_text`, `blocked`, `working`, a state change, or any target or herdr error.
Before sending it still reads the agent state, when herdr detects one, and the visible screen; it refuses a blocked, working, unknown, or not-ready agent, typed text the profile can identify, and busy or dialog signs such as `esc to interrupt`, `ctrl+c to stop`, queued messages, `(y/n)`, and trust prompts.
Tier 3 saves the message and delivers older saved messages first, like the other tiers.
Every report carries `tier` (1, 2, or 3) and `raw_fallback_reason`, so the lead's log records which tier delivered and why.
Raw `herdr agent prompt` and `herdr pane send-text` calls stay outside the send path entirely, so the raw-herdr audit still shows only the wrapper.
The daemon never passes `--raw-fallback`; a lead uses it only by hand, after tiers 1 and 2 refused, and notes the tier in its ledger.

The agent-fleet skill REFERENCES the herdr skill's safe-send capability but does NOT reimplement it.
Agents and the daemon use the wrapper by its installed path, `python3 ~/.agents/skills/herdr/scripts/herdr_send.py`, from any working directory.
This installed-path style is used for every skill tool (`~/.agents/skills/<skill>/scripts/<tool>`); relative `skills/...` and `../../skills/...` forms are not used.
The daemon resolves each tool's absolute path once at start and fails fast, as a configuration-fatal error, if one is missing.

The wrapper's commands are `check`, `prompt`, `run`, `pending list`, and `pending drop`.

The herdr skill provides two things the daemon needs:

- `--external-caller` skips only the `HERDR_ENV` check, requires `--from-role` so every external send is labeled, and skips the own-pane check because an external caller has no pane; every other check (target state, input box, TUI profiles, and saved-message handling) still applies.
- Saved messages store the sender's `--from-role`, and `pending list` and `pending drop` accept `--target` and `--from-role` filters.

The `HERDR_ENV` guard confirms that the caller runs inside a herdr pane, where the environment is controlled; it does not check that the herdr server is reachable, which a `herdr` CLI failure (exit 20) reports.
The daemon is a legitimate external caller that invokes the `herdr` CLI, which finds its server on its own, so the explicit flag documents the exception and keeps the guard for normal agent-to-agent sends.
The daemon does not run inside a dedicated herdr pane, because a pane is fragile for a background service that should restart automatically, and the service unit does not set `HERDR_ENV=1`, because that would sidestep the guard's intent.

Three guards tighten the external-caller mode:

- `--external-caller` is refused when `HERDR_ENV=1` or a pane ID is present in the environment, so a caller inside a pane cannot use it to skip the pane checks.
- `leader-wake` is a reserved role, accepted for `--from-role` only together with `--external-caller`, so an agent in a pane cannot claim it.
- `operator`, and any role starting with `operator`, is reserved for no sender, with or without `--external-caller`, so no agent message can pose as the operator.
  Both reservations compare the role without regard to case.
- A role-filtered `pending drop --target <name> --from-role <role>` grants nothing beyond what `pending drop --target <name> --all` already grants; the filter only narrows.

The `check` and `prompt` commands accept `--wait SECONDS` (default: 0 for `check`, 180 for `prompt`).
On a refusal, the command backs off and retries with exponential delays: starting from `--interval` (default 2s), doubling up to 30s, with +/-20% jitter.
Exits 10 (except `no_profile` reason), 11, and 12 trigger retries; exits 13, 14, 20, 21, and the `no_profile` reason stop immediately.
Once environment, validation, and target resolution succeed, `prompt` saves the message first, then waits for delivery.
On timeout or refusal, the message stays saved and `prompt` returns the last refusal code (not 0).
A later `prompt` to the same target delivers saved messages oldest first.

Exit codes are:

- 0: delivered (not merely saved)
- 2: usage error (fix the command)
- 10: unsubmitted input, missing TUI profile, input frame or prompt row, state change during checks, or another caller is sending this message now (missing TUI profile fails at target resolution before the save; other cases save before waiting; on timeout the exit is the last refusal's code; check with `pending list`)
- 11: blocked dialog (ask the user)
- 12: working target with `--disable-working`, `unknown` state, missing state field, or `interactive_ready` false (message saved if applicable)
- 13: missing, ambiguous, own-pane, wrong-kind, or agent-owned `run` target, or another caller dropped or expired the message (result `dead`, nothing to drop) (fix the target or resend)
- 14: not inside herdr (stop; external callers such as the leader-wake daemon use `--external-caller`)
- 20: herdr command failure (inspect the error)
- 21: invalid message text, missing header part, unreadable `--file`, or `pending drop` usage error (fix the input)

For reports: write the file to `agent_files/_inbox/<target>/<date>-<sender>-<topic>.md`, then send one `REPORT: <path>` ping through the wrapper.
The target drains the inbox by moving read files to `_inbox/<target>/read/`.

## Task Delivery

Traces To: R-FLEET-008, R-FLEET-012, R-FLEET-013, R-FLEET-014, R-FLEET-017

Work dispatch uses goal-loop commands, not plain prompts.
Plain prompts are reserved for non-work traffic such as acknowledgments, coordination, and close-outs.
The system enforces command-first discipline: slash commands must be the first characters of the send.
A kind without a goal loop (`goal_loop: false` in its agent-kinds data) cannot receive a slash command, so work dispatch for it is a plain prompt whose first characters are the fixed prefix token `TASK:`.
This is the only exception to goal-loop dispatch, and the fixed prefix keeps such dispatches greppable in pane history.

The system supports multiple agent kinds (pi, claude, codex, cursor, agy, xorc).
Agent-kind-specific behavior is defined in a configuration file at `skills/agent-fleet/references/agent-kinds.yaml`.
A project may add an optional override at `agent_files/agent-kinds.yaml`, which is merged over the skill default key by key, so common kinds work out of the box and a project can override them for a custom runtime or command.
The reference template is at `skills/agent-fleet/references/agent-kinds.yaml`.

Each agent kind defines:

- Task commands: templates for new precise brief, new draft, redirect running goal, resume idle goal.
- Relaunch command: template for relaunch with continuity (session preservation).
  The `{pane}` value comes from `herdr agent get <name>`.
  The `{session_uuid}` value comes from the kind's `session_source`, which names a `herdr agent get` field or a regex matched against the pane's resume line.
  When the session value is absent, the relaunch is refused with an `Error:` line, nothing is started without continuity, and the lead escalates to the operator.
- Delivery: how the kind's messages are sent through the wrapper, either tier 1 (`prompt`) or tier 2 (`prompt` plus a `tui` profile; see Safe-Send Integration).
  Both the lead and the daemon apply it on every send to that kind (see R-FLEET-016); it replaces any per-kind send flags.
- Goal loop: whether the kind has goal-loop commands.
- `compacting`: a regex matched against the pane tail that identifies a compacting agent, used by the wake precondition (see Leader-Wake Daemon).
- State field: which herdr field holds the agent state.
- `stall_ignore`: regexes for self-updating text (elapsed-time counters, spinners, token counts) removed from a pane's output tail before the stall hash.

A kind's delivery and relaunch commands count as verified only after a live run against a test agent of that kind, which catches integration problems that mock profiles miss.
The verification agent runs those live checks, may propose changes to the kinds or commands, and accepted proposals are folded into `agent-kinds.yaml`.
Each kind's `verified` flag and `notes` in `agent-kinds.yaml` are the compatibility matrix; pi, claude, codex, cursor, agy, and xorc are all verified.
A kind may be marked `verified: true` only when its `stall_ignore` list is non-empty or a `stall_ignore_reason` records why none is needed.

Agent-to-agent messages include a header, written by `herdr_send.py` on the same line as the one-line message:

```text
[agent <role>@<pane id>, not operator] <message>
[agent <role>@<pane id>, not operator, reply wanted] <message>
```

The second form is used when the sender passes `--reply`.
A sender outside any pane with `--external-caller` shows `<role>@ext` in place of `<role>@<pane id>`.

The header states that the message comes from an agent and not from the operator, and whether a reply is wanted, in as few tokens as stay unambiguous.

Every work brief mandates report-back: artifact paths or commit hashes plus evidence.
Briefs in spec or ground-truth-bound lanes carry a definition-of-done citation.

## Kickoff Ritual

Traces To: R-FLEET-004, R-FLEET-015, R-FLEET-027, R-FLEET-028

A task-start script is run at the START of every task and after any compaction instead of trusting memory.
The kickoff rules carry one canonical send line, `python3 ~/.agents/skills/herdr/scripts/herdr_send.py prompt <target> --text "<one line>" --from-role <role>`.
The usage reference is at `skills/agent-fleet/references/kickoff-usage.md`.
The script is `skills/agent-fleet/scripts/kickoff.py` with logic in `agent_fleet_lib/`.

The kickoff script prints YAML, which people read as easily as plain text and tests parse to check that every section is present, produced with the in-repository YAML library, one top-level key per section, with rules as block scalars and "read the file" pointers as path values:

1. Agent identity (from launch cwd `agent_files/<name>/` or `--as <name>`)
2. Live fleet liveness from `herdr agent list` (authoritative; never cached)
3. The agent's todo-board items from `agent_files/_todos/todos.yaml`, or from the fleet policy's `work.todos` as described below
4. Unread lead briefs in `agent_files/_inbox/<name>/`
5. Standing rules: submitted messages, todo hygiene, reporting and pane-send gate, persistence, commit style, plus a pointer to the fleet rules and dispatch-protocol
6. In-flight repo work so agents don't collide: git status, collision checks, and branch and worktree hygiene counts per declared repository under `repos/<name>/`, summarized to keep output short
7. `evergreen` block: for the lead only (chosen with `--lead-name`, else the fleet policy's lead for this work root, else `lead`), a pointer to the pool tasks on the board plus a wake-discipline summary, and the raw-herdr audit result (greps across agent homes for `herdr agent prompt`, `send-text`, and `herdr pane run` outside the wrapper and the documented launch commands, printed as `path:line` hits, empty meaning pass)

The script uses `AGENT_WORK_ROOT` when it is set; otherwise it walks up from cwd to the nearest `agent_files/`; if both fail it exits with an error naming both.
Because the walk-up works from inside `repos/<name>/` checkouts, the script runs there as well as from agent homes.
When a fleet is named with `--fleet` or `LEADER_WAKE_FLEET` and one of its leads has the work root as its `work_area`, the script takes the lead name and the board path, the policy's `work.todos`, from that fleet's policy; a work root no lead of the fleet uses keeps the defaults, and a missing or invalid policy is an `Error:` line, with the defaults applied.
The top-level keys are `kickoff`, `liveness`, `todos`, `inbox`, `rules` (which also holds `gates` and `task_start_ritual`), `repos`, `evergreen` for the lead, `decision_log` only when `agent_files/lead/decisions.yaml` is missing, and `done`.
Liveness is skipped with a note outside herdr (`HERDR_ENV` not `1`), and the script exits 1 when any section failed, still printing the YAML.
The script is pure reads, with truncation and explicit "read the file" pointers.

## Leader-Wake Daemon

Traces To: R-FLEET-005, R-FLEET-007, R-FLEET-008, R-FLEET-009, R-FLEET-010, R-FLEET-020, R-FLEET-024, R-FLEET-029, R-FLEET-041

A standalone daemon watches the fleet through herdr and prompts the lead only when conditions say it should act.
Detection is deterministic; every prompt tells the lead to verify before acting.

Two executables, `leader_wake.py` (the daemon, called `leader-wake` below) and `leader_wake_policy.py` (the config CLI, called `leader-wake-policy`), both in `skills/agent-fleet/scripts/` and invoked by their installed path under `~/.agents/skills/agent-fleet/scripts/`:

- `leader-wake`: the daemon.
  One tick = read the fleet, evaluate wake conditions, maybe deliver one prompt, always log the decision.
- `leader-wake-policy`: CRUD for the policy file (show, get, set, prompt, check); every knob documented in the policy schema; the daemon hot-reloads the policy at the next tick.
  `set <key> <value>` takes single-line values and `set <key> --file <path>` takes multi-line values such as prompt templates.

Both take `--fleet <name>` (or the `LEADER_WAKE_FLEET` environment variable), and everything the daemon owns is instanced by fleet name so several fleets can share one host.

Both executables are Python with the standard library only and read and write YAML through the in-repository YAML library.
Policy validation runs at three points:

- Write time: `leader-wake-policy set` refuses invalid values.
- Daemon start: an invalid policy fails fast with a clear error, visible through systemd.
- Hot reload: an invalid edit is rejected, the daemon keeps running on the last good policy, and the error is recorded in `wake_log.yaml`.

The CLI is the one validating writer for the policy (R-FLEET-020).
An operator's direct hand edit of `policy.yaml` is outside that rule and is not a supported path, but it is covered by the start and hot-reload validation, so an invalid edit never takes effect.
When a reload changes a lead's `work_area` or `name`, the daemon resets that lead's state (see Restart and growth below), since the old state describes a different fleet or lead.

XDG layout:

- Config: `~/.config/leader-wake/<fleet>/policy.yaml` (plus seeded `policy.schema.json`)
- State: `state.yaml` (per-agent output hashes keyed by agent name with a pane-ID fallback, cadence timestamps, cooldown and rate-limit clocks) and the decision log `wake_log.yaml` under `~/.local/state/leader-wake/<fleet>/`
- Systemd user template unit `leader-wake@<fleet>.service` (`After=herdr.service`, `Restart=on-failure`, `RestartPreventExitStatus=78`), started by hand and not enabled at login by default.
  Fleet setup does not install or enable the unit, because a user service persists across sessions and starting a daemon should be an explicit operator choice, not a side effect of setup.

The policy has a `leads` list, one entry per lead with its `name`, `work_area`, `inbox`, `workspace_id`, and `worker_workspace_id`; the todos path is relative to each lead's `work_area`, so the installed daemon needs nothing from any checkout.
Lead names and `worker_workspace_id` values are each unique across the list, and a lead added with `set leads.<next index>.work_area` is seeded with the first unused name of `lead`, `lead2`, and so on and the first unused workspace of `w1`, `w2`, and so on.
A one-lead fleet has a list of one, and the daemon rejects an empty list.
Every lead in the list gets the full wake evaluation against its own board, with its own state, cooldown, and rate limit, and its wake files go to its own `inbox`.
List items are addressed by index in `leader-wake-policy set`, for example `leads.0.name`.
A fleet stays on one host, so each fleet's daemon instance watches one herdr server.
Several fleets may share a host, each with its own instance, policy, and state.

The daemon's hang and idle watch tracks agents by name, with leads reporting renames, and falls back to pane IDs when herdr loses agent detection for a kind.
Two mechanisms make that concrete:

- Rename handling: state is keyed by agent name and also records the pane ID.
  When a name disappears from `herdr agent list` but a tracked pane ID persists under a new name, the daemon carries the state over to the new name.
  When both the name and the pane are gone, the state is dropped.
- Pane-ID fallback: when a tracked pane still exists in herdr's pane listing but herdr's agent list no longer shows an agent for it (herdr lost agent detection for the kind), the daemon keeps tracking that pane by ID and reads its output directly until the agent reappears, then returns to name tracking.

Hang watch (R-FLEET-034) is part of this daemon and not a second daemon.
The hang watch reuses the stall hash with each kind's `stall_ignore`, the name map with rename handling and the pane-ID fallback, the `blocked` reason, and the skip and backoff behavior, and adds the following:

- A hang watch list, keyed by lead and holding the herdr names that lead dispatches, at `~/.config/leader-wake/<fleet>/hang_watch.yaml` (format in the coordinator interfaces reference); an entry is a herdr name, or `pane:<pane id>` for a seat herdr cannot name.
  Beside the listed names, the daemon also watches every non-lead seat in the lead's `worker_workspace_id`.
  This is the one bounded exception to the no-roster rule (R-FLEET-019): the list holds only the name-to-lead mapping, never status, panes, or other state.
  Every tick the daemon checks each listed name against the live herdr listing, flags a missing name with a `watch-miss: <name>` warning in that tick's `wake_log.yaml` entry, and drops it, with a `watch-drop: <name>` warning, through the writer after `hang_watch.miss_ticks` consecutive misses (default 3).
  The mapping rule: a lead's dispatch registers the agent's name with `leader-wake-policy watch add <lead> <name>`, and `seat-watch` maps a new seat to a lead by the seat's workspace, matching `leads[].worker_workspace_id`.
  A lead renames an entry when it relaunches an agent.
  `leader-wake-policy watch add <lead> <name>`, `watch remove <lead> <name>`, and `watch show` are the one writer command for the list: each edit takes the shared lock, writes a temporary file and renames it into place, copies the old file to `hang_watch.yaml.bak-<timestamp>-<tag>`, validates the result, and keeps only the last `backups.keep` backups (default 10).
- An instance serves every lead in its `leads` list, which is how the coordinator watches every lead on a host; each lead's wake files go to that lead's `inbox`.
- Wakes are batched per lead: every stall and blocked reason for that lead's watched agents in a tick goes into one wake file, and the daemon sends at most one wake per lead per `hang_watch.min_minutes_between_wakes` (default 30).
  A pane that looks idle is read before it is called idle, since a stalled agent can look finished.

A coordinator wake instance is an instance whose policy has a `coordinator` object and a `schedule` of duties.
Each timed duty's tool runs from a systemd user timer and writes its result file under an XDG state path; the daemon only wakes the coordinator on the schedule, with a wake file that points to the result files, and the coordinator only reads them.
A duty with `every_minutes` is due that long after its last wake; a duty with `at` times is due when the most recent occurrence of any of them at or before now, on whatever day it falls, came after its last wake, so a duty missed across midnight still fires.
An `at` time is local wall-clock time: a time the spring DST change skips fires just after the gap, and a time the autumn change repeats fires on its first pass only.
A result file older than its duty's `max_age_minutes` is a missed run: when the duty is due, the daemon adds a `<duty>: missed` warning to that tick's `wake_log.yaml` entry and names it in the next wake file.

Evergreen pool size is policy: `evergreen.min_units` defaults to 3, which suits most fleets, and fleets of other sizes or workloads tune it.
Each tick the daemon counts the unstarted pool units, which are open tasks tagged `pool` (`tags: [pool]`) with no assignee.
When the count is below `evergreen.min_units`, the daemon records a warning in the tick's `wake_log.yaml` entry and adds a pool-low line to any wake file it writes; the warning is not a wake reason on its own.

Wake preconditions (all must hold):

- Lead is herdr `idle`, `done`, or `working`; a `blocked`, `unknown`, or other state skips as `lead-<state>`.
  A working lead is woken like an idle one, since its agent queues or steers the wake line itself.
- Lead's input box is empty.
- Lead is not compacting: the lead kind's `compacting` pattern from agent-kinds data does not match the pane tail, or herdr reports no compacting state.
  For a kind with neither, the precondition cannot be checked and is treated as satisfied; the log entry records `compacting-unverified`.
- At least one wake reason fires.
- Subject to `prompting.cooldown_seconds` and `prompting.max_prompts_per_hour`.
  A wake carrying a hang reason (`stall-likely` or `blocked`) is exempt from `max_prompts_per_hour`, since `hang_watch.min_minutes_between_wakes` already limits those wakes.

Wake prompts are multi-line but the gate allows single-line sends only, so a wake is a file drop plus a ping (R-FLEET-005):

1. The daemon writes the wake body to `agent_files/_inbox/<lead-name>/<timestamp>-wake.md`.
2. It sends the fixed one-liner `WAKE <path>: <reason>, <reason>`, with the path relative to the lead's work root (the folder holding `agent_files/`), and absolute only when the inbox lies outside any work root.

The wake body carries only what varies per wake, in this order: the line `WAKE: <reasons>`, a verify pointer, any `ALARM:` line, the evidence (for a coordinator duty wake, the duty result lines), the board-blocked items, any running-review and hourly-duties markers, and any warnings, such as the pool-low line.
The fixed instructions (verify before acting, chase board blockers, the running-review recipe, and the hourly-duties checklist) are standing lead instructions in the lead's `AGENTS.md` under "Handling a WAKE".
A section that would carry one of them gets a pointer line, such as `Running review: see AGENTS.md "Handling a WAKE".`, in its place.
The policy's `prompt` keys are optional overrides that default to empty strings: an empty key writes no text, a set key is written in place of its pointer line, and a set `header` adds a first line above `WAKE: <reasons>`.

Evidence and board reasons appear only in the wake file, never in the typed line.
The typed line is a fixed template: reason names come from the enumerated wake reasons below, or `duty:<name>` for a coordinator duty wake, written as `<reason>` or `<reason>:<agent>`, and an agent name is included only when it matches `[a-z][a-z0-9_-]{0,31}` (otherwise the pane ID is used).
The daemon invokes `herdr_send.py` with an argv list and never through a shell, so nothing from the board or from pane output can be interpreted as shell syntax.

The wake file's lifecycle:

- The lead drains it like any inbox file, by moving it to `_inbox/<lead-name>/read/`.
- When a send is not delivered, the daemon deletes the wake file it just wrote, since the next tick rewrites it.
- At startup and before each wake, the daemon moves any unread wake file older than `prompting.wake_file_ttl_seconds`, or superseded by the new wake, into `read/`, and deletes wake files in `read/` older than `prompting.wake_file_retention_days`.
  Files are matched by the `-wake.md` suffix, which also matches the earlier `-leader-wake-wake.md` names, so files written before the rename are still swept.

The send is `python3 ~/.agents/skills/herdr/scripts/herdr_send.py prompt <lead-name> --text "WAKE <path>: <reasons>" --from-role leader-wake --external-caller --no-header --wait 0`, applying the lead kind's `delivery` setting.
The `--no-header` flag drops the agent header, since the reserved `leader-wake` role and the `WAKE` prefix identify the ping; the saved message still records `--from-role`, so the sweep by role below still drops it.
The `--external-caller` flag skips only the `HERDR_ENV` check, since the daemon runs as a systemd user service outside any herdr pane; every other check still applies.
The `--wait 0` flag ensures the daemon does not block for the default 180s wait.
The daemon never passes `--disable-working`: a working lead gets the wake, and its agent queues or steers it through its own handling, which the daemon does not duplicate.

On any non-zero exit whose report has `kept: true`, the daemon runs `python3 ~/.agents/skills/herdr/scripts/herdr_send.py pending drop <message_id>` so a stale wake is never delivered later.
`kept` is true only while the message is still saved; it is false or absent when the failure came before the save (exit 10 no_profile, most exit 13 cases, exit 14, exit 21), when the send itself failed (the message goes to `dead/` as `send_failed` and is never resent, since herdr may have typed it), and when another caller dropped or expired it (`result: dead`).
The `pending drop <message_id>` command drops exactly that one message and does not call the `HERDR_ENV` check.

Any saved `leader-wake` message for the lead is stale by definition, because the daemon re-decides every tick.
The daemon therefore sweeps with `python3 ~/.agents/skills/herdr/scripts/herdr_send.py pending drop --target <lead-name> --from-role leader-wake` at startup and before each wake, which closes the crash gap where a daemon that dies between `prompt` and `pending drop` loses the message id, without any daemon-side state.
This sweep relies on the herdr skill storing `--from-role` on saved messages; a sender-pane match would not work, because a systemd daemon has no `HERDR_PANE_ID`.

The daemon sorts every failure into one of three classes:

- Skip: log the skip, do NOT consume the cooldown, and retry at the next tick.
- Backoff: herdr is unreachable (the `herdr` CLI fails persistently on the fleet read).
  The daemon skips ticks and retries with exponential backoff starting at `tick_seconds` and doubling up to 3600 seconds.
  While herdr is down it sends nothing, sweeps nothing, consumes no cooldown, and logs each skip.
  On the first successful read after it returns, the backoff resets, the startup sweep runs again, and stall baselines are re-established (an agent's unchanged-output clock restarts) so downtime is never read as a stall.
  systemd does not restart the daemon for this, because it keeps running.
  A `herdr` CLI call that runs longer than 30 seconds is killed together with every process it started and counts as herdr unreachable, for the daemon and the seat watcher alike.
  A `herdr_send.py` or decision-log call that runs longer than 120 seconds is killed the same way and reported as exit 124, which the daemon logs as a skip.
  These limits are fixed rather than policy keys, because the seat watcher and the herdr reader are built before any policy is read.
- Config-fatal: the daemon logs the error and stops, meaning it exits with status 78.
  The unit lists `RestartPreventExitStatus=78`, so systemd does not restart it and the error stays visible in the journal until the operator fixes the configuration.
  Other unexpected exits are restarted by `Restart=on-failure`.

A stop signal, SIGTERM or SIGINT, only requests a stop.
The daemon lets the send under way finish, wakes no further lead, cuts its sleep short, logs `stopping: <signal>`, saves its state, and exits 0; a second signal changes nothing.

Degraded states (R-FLEET-041) are the daemon in herdr-down backoff, the daemon failing to create a lead's fleet decision log, and the seat watcher with the herdr listing unavailable or with no event subscription, polling the listing instead.
Each tool writes one line to the fleet's event log through the event log writer when a state starts, `DEGRADED <component>: <what>; <detail>`, and one when it ends, `RECOVERED <component>: <what>`, with `leader-wake` or `seat-watch` as the component.
The per-tick `wake_log.yaml` entries and the `seat-watch:` standard output lines stay as they are.
The event log is the only record of which states are active, so the daemon sees the seat watcher's states without a status file; a tool that finds a state already active writes nothing, and a state whose DEGRADED line has rotated out of the log is written again when next seen.
Every state still active is listed in the next wake file under `Warnings:` as `degraded: <component>: <what>`.
When the daemon cannot write the event log, it records an `error` entry in `wake_log.yaml` and keeps running.

The daemon handles `herdr_send.py` exit codes as follows (derived from `skills/herdr/scripts/herdr_lib/checks.py` and `commands.py`; [Safe Sends](../../skills/herdr/references/safe-send.md) is the authoritative list):

- Exit 0 (`EXIT_SUCCESS`): Prompt delivered successfully.
  The daemon starts the cooldown timer and continues ticking.
- Exit 2 (`EXIT_USAGE_ERROR`): The command is misconfigured.
  The daemon logs a config-fatal error and stops.
  Operator action: fix the command in the daemon or policy configuration.
- Exit 10 (`EXIT_BUSY`): One of: unsubmitted input text in the target pane, missing input frame, missing input prompt row, state sequence changed during checks, another caller is sending this message now, or missing TUI profile.
  Missing TUI profile fails at target resolution before the save and carries no `message_id`.
  The daemon logs a config-fatal error and stops without dropping anything.
  Other exit 10 cases save the message before waiting.
  On timeout the exit is the last refusal's code (10, 11, or 12).
  The daemon drops the saved wake as above, logs the skip, does NOT consume the cooldown, and retries at the next tick.
  Operator action: check the lead pane for stuck input or scrolled screen, or add missing TUI profile.
- Exit 11 (`EXIT_BLOCKED`): Target is showing an approval dialog.
  The message is saved before waiting.
  The daemon drops the saved wake as above, logs it, does NOT consume the cooldown, and retries at the next tick.
  Operator action: answer the dialog in the lead pane.
- Exit 12 (`EXIT_WORKING_REFUSED`): One of: `unknown` agent status, `interactive_ready` is `False`, missing `state_change_seq` field, or missing `agent_status` field.
  The daemon never passes `--disable-working`, so a working lead is not an exit 12 for it.
  The message is saved before waiting (the state check runs after save).
  The daemon drops the saved wake as above, logs the skip, does NOT consume the cooldown, and retries at the next tick.
  Operator action: investigate if `unknown` or missing fields persist.
- Exit 13 (`EXIT_TARGET_ERROR`): One of: no agents found, target not found, target ambiguous, cannot send to own pane, wrong agent kind, agent-owned `run` target, or another caller dropped or expired the message.
  Most failures happen before save and carry no `message_id`.
  When another caller dropped or expired the message, the report has `result: dead` and `kept: false`; the message is already in `dead/` and there is nothing to drop.
  For the dropped/expired case the daemon logs the skip and retries at the next tick.
  When the lead is missing or not found (no agents found, target not found), the daemon treats it as a skip: it logs it and retries with backoff until the lead returns.
  For the remaining exit 13 cases (ambiguous target, wrong agent kind, agent-owned `run` target, own pane) the daemon logs a config-fatal error and stops.
  Operator action: for dropped/expired, nothing to do (resend if still needed); for a missing lead, start or rename the lead agent; for other cases, fix the target name in policy configuration.
- Exit 14 (`EXIT_NOT_IN_HERDR`): `HERDR_ENV != 1`.
  Failure before save; no `message_id` and nothing to drop.
  Because the daemon always passes `--external-caller`, which skips this check, it never sees exit 14 from a current herdr skill; seeing it means the installed herdr skill predates the flag.
  The daemon logs a config-fatal error and stops.
  Operator action: update the herdr skill to a version that has `--external-caller`; do not set `HERDR_ENV` in the service unit.
- Exit 20 (`EXIT_HERDR_ERROR`): The `herdr` CLI call failed: agent list, agent get, pane read, or other herdr command.
  May be before or after save depending on which call failed; a failed send moves the message to `dead/` as `send_failed`.
  The daemon drops the saved wake only if the report has `kept: true`.
  The daemon logs the error, does NOT consume the cooldown, and retries at the next tick; a persistent failure of the fleet read is the Backoff class above.
  Operator action: check herdr server status and daemon logs for the herdr error message.
- Exit 21 (`EXIT_INVALID_INPUT`): The typed line is invalid, the message file is unreadable, or `pending drop` usage error.
  Failure before save; no `message_id` and nothing to drop.
  The daemon logs a config-fatal error and stops.
  Because the typed line is a fixed template, this exit indicates a daemon defect or a changed herdr skill, not a policy problem.
  Operator action: check the daemon and herdr skill versions.
- Any other exit, such as 1 from a crashed `herdr_send.py` or a negative code from a signal, is not a configuration problem.
  The daemon drops the saved wake only if the report has `kept: true`, logs the skip with the exit code, does NOT consume the cooldown, and retries at the next tick.
  Operator action: read the logged detail; a persistent code points at a herdr skill defect.

A failed prompt delivery (any exit other than 0) does NOT consume the cooldown.
Unsubmitted input in the target pane is busy (exit 10), not working.
This is the same rule the safe-send gate enforces, so the daemon and the send-gate never fight the operator.

Wake reasons (each tick may carry several):

- `work-pending`: at least one actionable task has status `pending` while fewer than `gates.min_other_agents_working` worker agents are running.
  The lead is not counted as a worker, so "other" means other than the lead.
- `stall-likely: <agent>`: a working pane's output tail is unchanged for `stall.seconds` (default 1800; hash of tail lines after removing the kind's `stall_ignore` patterns, falling back to the raw tail hash for a kind with none, so stalls may never be detected for it); evidence ships inside the wake file.
  The threshold is one fixed policy value rather than an adaptive per-agent one, which would need history tracking; an operator tunes it when needed.
  Agent TUIs redraw while working (elapsed-time counters, spinners, token counts), so a raw tail hash changes every tick and a stuck agent would never read as stalled; only real new output, such as tool calls and text, counts as progress.
  Only agents of kinds with confirmed `stall_ignore` (`verified: true`) are evaluated, and the live verification runs confirm each kind's patterns.
- `blocked: <agent>`: any agent sits in herdr `blocked` (approval or question dialog), or is idle or done while its pane matches the kind's `blocked_pattern`, for kinds whose dialogs herdr does not detect.
- `backlog-review`: actionable-work count is zero; on the first tick and on the transition, then per `prompting.backlog_review_seconds`.
  The transition stays pending until a wake carrying `backlog-review` is delivered, so a tick that cannot wake the lead, such as one in cooldown, does not lose it; actionable work returning clears it.
- `running-review`: lead idle while few agents (at least 1, under `gates.running_review_max_agents`) run; per `prompting.review_seconds`.
- `stuck-input`: the lead's input box holds the SAME unsubmitted draft for `prompting.stuck_input_ticks` consecutive ticks.
  The gate refuses a target with unsubmitted input (exit 10), so this reason can never be delivered to the lead.
  Instead it is an operator-facing signal: the daemon writes a `stuck-input` entry in `wake_log.yaml` and opens one decision-log card, once per stuck draft, asking the operator to clear or submit the lead's input; the silent default is that the daemon keeps re-checking each tick and closes the card itself once the input box is empty.
  The daemon runs the decision-log CLI with `--fleet`, `AGENT_WORK_ROOT` set to the lead's work area, and `DECISION_LOG_FILE` removed from its environment, so the card always lands in that work area's fleet log.
  A card is used, rather than only the log line or a board task, because it reaches the operator, is de-duplicated by its key, and carries a silent default.
  There is no precondition exception for a stuck draft.
- `board-blocked`: board todos with status `blocked`, any assignee kind; listed with reasons in the wake file.
- `hourly-duties`: duties checklist appended to any wake per `prompting.duty_seconds`; never fires alone.

Actionable work has one definition, used by `work-pending` and `backlog-review`: a board task whose status is in `work.statuses` (default `pending` and `in_progress`) and whose assignee kind is in `work.assignee_kinds` (default `agent`).
Status `blocked` is never actionable; blocked tasks are counted only by `board-blocked`, which is their own reason.
`in_progress` counts so that work under way keeps `backlog-review` quiet.
Queued work is an actionable task with status `pending`.
A todo with no explicit status counts as `pending`.
Unassigned pool tasks are not actionable work; they are counted against `evergreen.min_units`.

The policy schema reference is at `skills/agent-fleet/references/policy-schema.yaml`.

The daemon logs every tick (wake or skip, with reasons) to `wake_log.yaml` so "why didn't the lead move for two hours" is answerable.

The decision log is a YAML list of entries, newest last, one per lead per tick, each with these keys, empty ones left out: `time`, `lead`, `decision` (`wake`, `skip`, or `error`), `reasons`, `skip_reason`, `send` (exit code, `kept`, and `tier`), `wake_file`, `warnings`, and `alarm`.
When the log exceeds `log.max_entries`, the daemon renames it to `wake_log.1.yaml`, replacing any earlier rotation, and starts a new file.
When the log does not parse, the daemon renames it to `wake_log.bad-<UTC timestamp>.yaml` and starts a new file whose first entry is an `error` naming that file, then keeps running.
When a wake fires `work-pending` and the previous wake also did, with no increase in running workers between them, the entry carries `alarm: under-dispatch`; the lead's own ledger for that wake carries the line `ALARM: under-dispatch` (R-FLEET-009).

Restart and growth:

- At start the daemon loads `state.yaml`; agents in it that herdr no longer lists are dropped.
- The cooldown and rate-limit clocks and the cadence timestamps survive restarts because they are stored as timestamps, so a restart never causes an early repeated wake.
- When a reload changes a lead's `work_area` or `name`, that lead's state is reset.

## Lead Wake Procedure

Traces To: R-FLEET-009, R-FLEET-010, R-FLEET-011, R-FLEET-018

A wake may end "no action" only after this order:

1. Mine the task board plus markers plus the evergreen pool tasks FIRST.
2. Decompose gated parents; dispatch the ungated parts (mechanical subsets under established rules, pre-staged manifests or decision packets).
3. Ledger, as proof of empty: each remaining item must name a specific existing blocker (an operator letter that exists in the decision log, checked with `decision-log check <letter>`, or a named artifact).
   Only `check` exit 3 (the card is resolved) or exit 4 (no such card) marks the blocker stale; exit 0 keeps it, and exit 1 is an error to report, never evidence that no blocker exists.
   An unnamable blocker is not a blocker: dispatch now.
4. Alarm threshold: fewer than N eligible agents running plus zero dispatch this wake.
   The alarm is the named line `ALARM: under-dispatch` in the lead's ledger for the wake, matching the daemon's `alarm: under-dispatch` log entry.
5. Resource caps get explicit GO-pings, never silent holds.
6. Every operator answer landing re-opens a scan: blockers go stale.

Evergreen pool (board tasks tagged `pool`; there is no pool file):

- Pre-authorized, ungated, useful units, managed with the task-management CLI.
- Keep at least `evergreen.min_units` unstarted, meaning open and unassigned (policy setting, default 3).
- Any eligible idle agent gets the top unit the same wake.
- Refill by decomposing gated parents and mining "should also..." notes in reports, adding each new unit as a pool-marked task.
- Marking pool tasks uses the task-management `tags` field (`tags: [pool]`).

Liveness after dispatch:

- Read the pane 3 to 5 times about 30 seconds apart (approval dialogs sit unseen).
- Re-check 5 to 10 minutes later comparing progress markers.
- Silence is not receipt.

## Operator Decision Queue

Traces To: R-FLEET-011

The operator decision queue is kept with the `decision-log` skill, a standalone CLI over one YAML file that is neither part of `agent-fleet` nor an extension of task-management, so any project or agent can use it:

- One card per open operator decision, holding a letter, the question, its options, a recommendation, a silent default (what happens if the answer never arrives), a status, and the answer.
- Silence must never strand work silently.
- The lead's blocker ledger check is `decision-log check <letter>`.

Every cut re-checks cards against landed work before publishing.
An audit that copies a NEEDS-OWNER verdict without grepping the owning unit for a RESOLVED section ships phantom decisions.

Every landed answer triggers the blocker-staleness scan.

The card-field reference for the decision log is at `skills/agent-fleet/references/decision-log-card-reference.md`.
It is fleet usage guidance only; the [Decision Log](decision-log.md) specification is the authority for the card schema and commands.

## Per-Agent `AGENTS.md` Structure

Traces To: R-FLEET-003

Each agent home contains its own AGENTS.md with agent-specific instructions.
The structure reference is at `skills/agent-fleet/references/example-agents-md.md`.

Each agent's AGENTS.md includes:

- Role summary
- Responsibilities
- Task pickup and completion procedures
- Inbox handling
- Reporting conventions
- Escalation paths
- Tool and skill usage
- Specific constraints for the role

The runtime auto-loads the AGENTS.md from the agent's launch cwd, so briefs need not repeat standing instructions.

## Multi-Repo Fleets

Traces To: R-FLEET-004, R-FLEET-015, R-FLEET-028, R-FLEET-029

One fleet works over a declared set of repository checkouts.
One fleet per repository stays the model only between unrelated projects.
Repository paths in task metadata alone are not enough, because without an inventory of checkouts, collisions, cleanup, and hygiene counts cannot be checked.

- The work root declares its checkouts as `repos/<name>/`, sibling worktrees that are never nested inside a checkout.
- Kickoff, collision checks, and branch and worktree hygiene counts run per repository, and kickoff summarizes them to keep output short.
- Every task names the repositories it touches.
  A multi-repo task carries a lands-together marker (`lands_together: true`) and lands under one gate.
  The repository names (`repos: [names]`) and the marker (`lands_together: bool`) are task-management task fields, beside the `tags` field that marks pool tasks.
- When the project has a meta repository, it records each cross-repo landing with pinned SHAs, so one commit marks the unit landed.
- A fleet stays on one host, since herdr names and pane IDs are per server.
  This does not forbid several fleets on one host; each has its own daemon instance (`leader-wake@<fleet>.service`) and its own config and state directories.
- The daemon's hang and idle watch tracks agents by name and falls back to pane IDs (see Leader-Wake Daemon).

## Coordinator Role

Traces To: R-FLEET-030, R-FLEET-031, R-FLEET-032, R-FLEET-033, R-FLEET-034, R-FLEET-035, R-FLEET-036, R-FLEET-037, R-FLEET-038, R-FLEET-039, R-FLEET-040, R-FLEET-041

A coordinator role sits above project leads.
It owns shared resources (host budgets, heavy-run locks, and model hosts) and cross-host messaging, which a single-host fleet cannot do for itself, and it owns no project work.
The coordinator is itself an agent, so every general rule for agents in this specification applies to it.
The reference [Coordinator Interfaces](../../skills/agent-fleet/references/coordinator-interfaces.md) holds the file formats and the interfaces of the tools built elsewhere.

### Routine Duties

The routine duties run as tools on timers, and the coordinator only reads their results (R-FLEET-031).
Timing is tool behavior: a systemd user timer fires the tool, the tool writes its result file under an XDG state path (for example `~/.local/state/coordinator/pace.yaml`) and logs its start and finish, and a run that did not happen is logged as missed.
The coordinator wake instance (see Leader-Wake Daemon) wakes the coordinator on the duty schedule in policy and reports any result older than its `max_age_minutes`.

- Budget pace check, hourly timer: for each pool, compare usage with the straight-line mark for the window, and flag over-pace and behind-pace pools against `coordinator.budget.over_pace_percent` (default 5) and `behind_pace_percent` (default 15).
  Each budget key is optional and takes its default when missing.
  An over-pace result is escalated the same hour.
  A change up to `coordinator.budget.small_adjustment_max_percent` (default 2) is the coordinator's call, and larger changes, money, and hard caps go to the operator.
- Hygiene count, hourly timer: `repo-hygiene` per declared repository against `coordinator.hygiene.branch_cap` and `worktree_cap`; the coordinator flags an over-cap repository to its lead, and the lead deletes.
- Seat watch: a timer re-arms `seat-watch` every 30 minutes, and it updates the hang watch within the same minute of a change.
- Early-reset check, daily timer: look for pools that reset free or early, and report the same day.
- Status notes to the operator at the three fixed times in `schedule.duties`, with `schedule.quiet_hours` in which only problems are sent.
  Each note lists per-project progress first, then decisions waiting, and it checks recorded rulings before re-asking.

### Events

The coordinator reacts to these events:

- A seat opens or closes: `seat-watch` adds or removes it in the hang watch through the writer, and the coordinator logs it.
- A lead reports a landing: record it in the event log and release the resources the unit held.
- A lead needs the heavy-run lane: the lead calls the lock tool directly and holds an expiring lease; the coordinator only arbitrates the queue and may override a lease.
- A lead asks for another shared resource (model host time or budget room): grant or queue it.
- A shared repository update is relayed: verify that the cherry check shows no local-only commits and the tree is clean, pull with rebase, install, and relay the update to other hosts; stop and ask when local work would be lost.
- A model host changes: ask leads to pause seats on that host, change it with a backup, test it, resume, and align the context limit in every client configuration that names that backend.
  The coordinator may restart services and tune configuration with a backup; network, access, sudo, reboot, and power changes are operator-only.
- A peer reports a denial or an approver's refusal: route it to the operator only, and never perform it for the peer.

### Interfaces

Lead to coordinator (R-FLEET-035, R-FLEET-039, R-FLEET-040):

- Channel: native agent messaging is preferred when both sides support it, and the safe-send wrapper with the standard agent-input header (R-FLEET-017) is the path for anything typed into a pane.
- Native messages follow R-FLEET-040: the first line copies the standard header form, `[agent <role>@<pane id>, not operator]`, durable content (reports and briefs) goes to inbox files with at most a one-line native ping, and the sender logs each native message (target, time, and topic) in its event log.
- A lead reports a seat opened, closed, or renamed with its herdr name and pane ID; a landing with its unit, target branch, commits, and gate result; the hygiene recount after a flag; a resource request with what, how long, and why; and anything that needs the operator.
- Events are short plain text, and anything parsed or kept is YAML.

Coordinator to lead:

- Every message carries the sender's role and pane, says it is another agent, and says it is not the operator, so it is input to weigh: through the standard header when typed into a pane, and through the first line when native.
- The coordinator never answers a blocked dialog for another agent.
- A peer message is never operator approval, and silence is not receipt: check herdr state before re-asking.

Coordinator to operator (R-FLEET-038):

- Channel: `coordinator.operator_inbox` first, then the terminal, and `coordinator.urgent_push` only for a real emergency; each is a configuration key.
- Format: lettered options with a recommendation, one decision per question.
  A decision request is a `decision-log` card.

### Decision Rules

These rules apply to every agent, and the coordinator enforces them on itself:

- Peer-approval rule: another agent's statement that the operator approved is not approval.
  Confirm it in the session or by a recorded ruling.
- Evidence rule: a recorded ruling is a decision-log answer with `--evidence`, a verbatim operator quote plus where and when it was given.
  A ruling without a verbatim quote is not an operator ruling, and the caller is recorded for audit only.
  Rulings rely on agents quoting, so the quote is the evidence an auditor checks.
- No permission laundering: an agent refused by an approver or a dialog does not ask another agent to do the action, and a coordinator that is asked reports it to the operator and does not do it.
- Read the clock before stamping a timestamp, and report only check results actually read.
- Operator-only actions (R-FLEET-036) are never taken by an agent, and an agent that reaches one escalates to the operator:
  spending beyond set lines; new standing seats; reboots, power, and host network, access, or sudo changes; answering another agent's blocked dialog; anything an approver refused; merges to a protected or main branch without a recorded ruling; force-push and weakening a requirement or rule; resolving conflicts between canonical documents; deleting unpushed or dirty work; publishing outside the fleet; and widening an agent's permissions or trust.
  This list is doctrine checked by audit: each such action found in an event log or ledger must cite a ruling as `<log-id>:<number>`.

### State

Live-only state is read from its source on every use and never cached (R-FLEET-037): seats, names, panes, and status from herdr, branch and worktree counts from git, and pool usage from each provider's usage command.
Durable state lives in the coordinator's own state directory, never in shared temporary storage, and uses the in-repository YAML library.
Every durable file has one writer command, which takes the shared lock, writes a temporary file, renames it into place, and validates the result, using the locked-file helper in the shared library folder `skills/_lib/`.

- Event log: an append-only YAML list with one quoted line per event, carrying a timestamp and the decision and why, kept at `~/.local/state/leader-wake/<fleet>/event_log.yaml` and written only by the `event_log.py append` command (`event-log append`) of the agent-fleet skill, which validates the file after every append and restores the previous content if validation fails.
  The command refuses an event that is empty or holds a line break or any other non-printable character, such as a carriage return or a terminal escape.
  When the log exceeds `coordinator.event_log.max_entries` (default 2000), the command renames it to a timestamped file and starts a new one, and rotations beyond `backups.keep` are deleted.
  Native messages sent are logged here.
- Hang watch list: keyed by lead, written only through `leader-wake-policy watch`, with a `.bak-<timestamp>-<tag>` backup before every edit and the last `backups.keep` backups kept (default 10).
- Budget targets per window, with reset times, re-checked each window.
- Operator rulings: answered cards in a decision log.
  Each log has a log id, and a citation is `<log-id>:<number>` for a ruling or `<log-id>:<letter>` for a card.
  The coordinator's own cards live in its per-user XDG decision log, whose log id is `coordinator`, and a project's cards live in that project's log under its own id.
  A ruling carries a durable ruling number ([Decision Log rulings](decision-log.md#rulings)) and the evidence of the Decision Rules above; when a project keeps a separate record repository, the ruling is also committed there, append-only, and the card's answer cites it in its `record` field.
  Checking recorded rulings before re-asking is a lookup of answered cards with `decision-log list --status answered --search TEXT`.
- A timestamped backup of any host file the coordinator changes, next to the changed file, with the reason in its name.

### Tooling Placement

Built in the agent-fleet skill, each a script in `skills/agent-fleet/scripts/` (`seat_watch.py`, `repo_hygiene.py`, and `event_log.py`) named below by its command name:

- Seat watcher, `seat-watch`: subscribes to herdr's socket API seat events (`pane.created`, `pane.closed`, `pane.exited`, `pane.agent_detected`, `workspace.closed`), reconciles with a full `herdr agent list` diff every 60 seconds while subscribed, and falls back to diffing the listing every 10 seconds when the stream drops, retrying the subscription with a delay that starts at the poll interval and doubles up to 300 seconds.
  It subscribes through the herdr skill's event-stream client, `skills/herdr/scripts/herdr_lib/events.py`, which the agent-fleet library imports from the sibling herdr skill.
  A closed pane, an exited pane, a closed workspace, and an agent herdr released are each reported gone with that reason (`closed`, `exited`, or `released` with the final status when herdr gives one), and any other event rereads the listing.
  A seat that only the listing lost, with no closed, exited, or released event, is reported gone after `hang_watch.miss_ticks` consecutive listings without it, the same count the daemon uses, so one incomplete listing never drops a live seat.
  It runs for a bounded lease (default 30 minutes) from a systemd user timer that re-arms it, reconciles against the live herdr listing at start, maps a new seat to a lead by workspace, updates the hang watch list through `leader-wake-policy watch`, and logs each change to the event log.
  While herdr is unreachable it keeps the last known seats and resumes when the listing returns.
  It holds the fleet's instance lock, `~/.local/state/leader-wake/<fleet>/seat-watch.lock`, for the whole lease, taken without waiting through the same lock helper as the daemon's `daemon.lock`.
  A watcher that finds the lock held writes nothing, prints `Error: another seat-watch already watches fleet <fleet>; this one exits without watching (<reason>)` to standard error, and exits 3; it exits 0 after a lease and 1 on a bad fleet name or policy.
- Hygiene counter, `repo-hygiene`: for each declared repository, counts branches with `git for-each-ref refs/heads` and worktrees with `git worktree list`, compares them with a cap (from `coordinator.hygiene` in `--fleet` mode, default 20 each), and prints YAML with an over-cap flag, run from an hourly timer; it exits 0, 3 when a repository is over cap, or 1 when a count fails, and skips linked-worktree checkouts under `repos/`.
  It is read-only, and kickoff's per-repo hygiene counts use the same library.
- Event log writer, `event-log append`.
- Hang watch: folded into the leader-wake daemon as described there, with the lead-keyed watch list and its writer, multi-lead instances through the `leads` list, miss handling, and batched wakes limited to one per lead per interval.
- Coordinator wake instance: a daemon instance with a `coordinator` object and a duty `schedule` in policy.

Specified here only as interfaces (inputs, outputs, and home), and built outside this skill:

- Heavy-run lock, a tool the lead calls directly, with an expiring lease and a holder identity.
- Budget ledger and pace check.
- Cross-host relay with an acknowledgment id.
- Host change runbook helper.

The interfaces are in the coordinator interfaces reference.

## Failure Modes and Mechanisms

Traces To: R-FLEET-001, R-FLEET-005, R-FLEET-009, R-FLEET-010, R-FLEET-015, R-FLEET-016, R-FLEET-019, R-FLEET-021, R-FLEET-028, R-FLEET-031, R-FLEET-033, R-FLEET-034, R-FLEET-035, R-FLEET-037

This list maps failure classes to the mechanisms that prevent them:

- Send collides with operator typing: safe-send visible-screen busy check, fail closed, multi-line ban.
- Prompt sent but never submitted: submitted-only rule; the wrapper's three submitting tiers (`prompt`, `prompt --tui <kind>`, `prompt --raw-fallback`) as the only send path.
- A TUI profile falls behind the agent's screen, such as a new status bar, and every send is refused: the refusal reads `unrecognized_chrome`, and the sender moves to tier 2, then tier 3, which still refuses on typed text or busy signs; the profile is fixed afterwards.
- Herdr loses detection of an agent and tiers 1 and 2 refuse: tier 3 by exact pane ID, which still reads the screen for busy and dialog signs.
- A raw fallback types into a busy pane: tier 3 needs the opt-in, accepts only profile and detection refusals, refuses identified typed text, a working or blocked state, and visible busy signs, and reports the tier and reason.
- Report floods a pane or gets lost: inbox file-drop plus one-line `REPORT:` ping; drain on wake.
- Wake ends "no action" while work is queued: wake procedure plus written ledger plus evergreen pool of at least `evergreen.min_units` (default 3) marked board tasks.
- Silent hold at a resource cap: caps require explicit GO-pings.
- Rules re-forgotten after compaction: kickoff script replaces memory.
- Prose rule ignored under pressure: the rule lives in the send/start scripts, not only in AGENTS.md.
- Half-remembered fleet state: kickoff prints live truth (herdr plus board); no cached status file.
- Status mirror file goes stale: fleet-style status files retired (liveness from pane manager, work from board, doctrine from AGENTS.md).
- Work dispatch invisible in history: goal-loop-only dispatch, COMMAND FIRST.
- Stale "blocked on owner" parking: per-wake ledger with quotable blockers; staleness scan.
- Phantom queue items from audits: re-verify against the owning unit's RESOLVED sections.
- Fixes that break ground truth: definition-of-done citation in bound-lane briefs.
- Durable artifacts evaporating: scratch dirs banned as staging; artifacts land in final location incrementally (doctrine only, with no mechanical check).
- Collisions and drift across several repositories: declared `repos/<name>/` checkouts with per-repo kickoff, collision, and hygiene checks; lands-together tasks under one gate; meta-repo landing records with pinned SHAs.
- Stuck wake messages after a daemon crash: role-based sweep of `leader-wake` messages at startup and before each wake.
- A lead acts on a peer's claim that the operator approved: peer messages are never approval; confirm in the session or by a recorded ruling.
- An agent asks another agent to do an action it was denied: denials go to the operator only, and the coordinator never performs them for a peer.
- Workers look done but are stalled (model at capacity, queue waits): read the pane before calling an agent idle, and hash the tail with the kind's `stall_ignore` patterns.
- Hung agents go unnoticed (blocked dialogs): hang watch on every worker by name, with leads sending names at dispatch.
- Herdr loses detection of a kind mid-session: pane-ID fallback, with the lead renaming the entry on relaunch.
- Too many branches or worktrees, or nested worktrees swept into tooling: an hourly hygiene count against a cap, and sibling worktrees only.
- Budget over-pace noticed late: an hourly pace check with same-hour escalation.
- A status note re-asks a ruled item: check recorded rulings first.
- Timestamps ahead of the clock: read the clock before stamping.
- A check result is claimed before it was read: report only results actually read.
- A ruling is claimed without a verbatim operator quote: a ruling is a decision-log answer with `--evidence` (quote, where, when); without it the claim is not an operator ruling, and the caller is recorded for audit only.
- A watch list drifts into a roster: it holds only name-to-lead mappings, and the daemon flags and drops names herdr no longer lists.
- A timed duty silently stops: tools run from timers, log start and finish, and a result older than its maximum age is logged as missed and reported.
- A model host service hits its start limit after repeated restarts: reset the failed state and then start it, and count restarts in the runbook.
- A server's context limit is lowered while clients keep a higher one: update every client configuration that names that backend.
- A session's task outputs are deleted by another session's temporary-file cleanup: keep durable logs in the owner's own state directory, never in shared temporary storage.

## Known Limits

Traces To: R-FLEET-025, R-FLEET-026, R-FLEET-027

Name-based targeting requires the runtime's session-name reporting.
Panes without a name must be addressed by pane ID.

Screen-based busy detection requires the input frame rendered.
Alt-screen scrollback-only apps or scrolled-back targets read as BUSY (safe but conservative).
The inbox path is the fallback.

The gate enforces per-send hygiene but cannot stop an agent that shells out to raw herdr.
Audit periodically: greps for `herdr agent prompt`, `send-text`, and `herdr pane run` outside the wrapper and the documented launch commands across agent homes should only ever show the wrapper.
The lead's kickoff runs this audit and prints each hit as `path:line`; an empty result means pass.

## Traceability

Each section above traces to its requirements.
Every requirement from R-FLEET-001 through R-FLEET-041 is covered by at least one specification section.

# Agent Fleet Coordination

## Overview

This specification describes the autonomous agent fleet system, in which a supervisor (lead) coordinates multiple worker agents in herdr panes through file-based coordination.
The system builds on `skills/herdr/scripts/herdr_send.py` for safe sends and `skills/task-management` for work tracking.
The `agent-fleet` skill covers fleet setup, the fleet-monitor daemon, the kickoff ritual, and the dispatch protocol.
The operator decision queue is kept with the standalone `decision-log` skill, which the [Decision Log](decision-log.md) specification defines; this specification depends on it without defining it.

Traces To: R-FLEET-001 through R-FLEET-124 in [Agent Fleet Coordination Requirements](agent-fleet-requirements.md)

## Directory Layout

Traces To: R-FLEET-002, R-FLEET-003, R-FLEET-004, R-FLEET-006, R-FLEET-010, R-FLEET-011, R-FLEET-019, R-FLEET-028, R-FLEET-067, R-FLEET-068

A project work area using the agent fleet system organizes files as follows, with the built-in defaults of the [Fleet Configuration and Agent File Layout](#fleet-configuration-and-agent-file-layout) section; a project can move agent homes and inboxes there:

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
    fleet-config.yaml             optional per-project fleet configuration (root, layout, kinds)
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
- Work comes from the task board (default `{root}/_todos/todos.yaml`, so `agent_files/_todos/todos.yaml`), managed by `skills/task-management`.
- Doctrine comes from AGENTS.md files, skill references, and `dispatch-protocol.md`.
- Repository inventory comes from the declared `repos/<name>/` checkouts (see Multi-Repo Fleets).
- Pane addressing comes from herdr session names and pane IDs.

The `AGENT_WORK_ROOT` environment variable specifies the project work root.
Tools resolve the work root in this order: `AGENT_WORK_ROOT` when set, since an explicit setting beats inference, otherwise the directory the fleet configuration discovery finds by walking up from cwd (which works from agent homes and from inside `repos/<name>/` checkouts), otherwise an error naming both.
With no fleet configuration anywhere, discovery finds the nearest directory holding `agent_files/`, as before.
Nested work roots are not supported; the sibling-worktree rule prevents them.

## Fleet Configuration and Agent File Layout

Traces To: R-FLEET-003, R-FLEET-004, R-FLEET-006, R-FLEET-067, R-FLEET-068, R-FLEET-069, R-FLEET-070, R-FLEET-071, R-FLEET-072, R-FLEET-073, R-FLEET-076

The [Fleet Configuration and Agent File Layout](fleet-config.md) specification defines `fleet-config.yaml`, its schema, path resolution, discovery, precedence, and the legacy kinds file, which this section used to hold.
This document's other sections use the default layout in their examples, and each place that names an agent home, an inbox, or the work root resolves it through that specification.

## Skill Structure

Traces To: R-FLEET-022, R-FLEET-023, R-FLEET-024

The skill under `skills/agent-fleet/` covers the complete fleet lifecycle.
The skill name `agent-fleet` describes its purpose: coordinating a fleet of autonomous agents.
The skill DEPENDS ON but does NOT duplicate `skills/herdr`, `skills/task-management`, and `skills/decision-log`.

The skill covers:

- Fleet and per-agent setup (work-area layout, agent homes with AGENTS.md, inbox directories).
- Agent lifecycle in herdr (launch, relaunch with continuity, addressing, teardown).
- Fleet monitor daemon (setup as systemd user service, policy file and CLI, wake reasons and preconditions).
- Lead wake procedure (order of operations, evergreen pool as marked board tasks, dispatch mechanics).
- Kickoff ritual (task-start script invocation, state recovery after compaction).
- Tracking work through the task board (task-management CLI usage).
- Operator decision queue (use of the `decision-log` skill: cards, silent defaults, staleness checks).
- Multi-agent-kind support (agent-kind-specific task delivery and relaunch).
- Multi-repo fleets (declared checkouts, per-repo checks, lands-together tasks) and the coordinator role (rules, routine duties, and the seat watcher and hygiene counter tools).

The skill's SKILL.md follows repository skill authoring standards: imperatives, one H1, no bold lead-ins, no fragments, no embedded examples.
Supporting material (policy schema, agent-kinds data, example AGENTS.md, decision-log card reference, kickoff usage, fleet and fleet-monitor setup, coordinator interfaces, and systemd unit templates) lives in `skills/agent-fleet/references/`.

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

Traces To: R-FLEET-005, R-FLEET-006, R-FLEET-016, R-FLEET-017, R-FLEET-024, R-FLEET-027, R-FLEET-040, R-FLEET-092, R-FLEET-097, R-FLEET-119

This section is the single authority for fleet message routing and content placement (R-FLEET-119).
Dependent skills, examples, and generated instructions link here; [Safe Sends](../../skills/herdr/references/safe-send.md) owns the wrapper's low-level checks and command syntax.

Choose the route in this order for every fleet message, including dispatch, reports, coordination, and wakes:

1. Use native agent-to-agent messaging when the sender and recipient support the same reachable native channel.
   A daemon with no native agent endpoint cannot use that route merely because the recipient supports it.
   Native messages start with the standard agent header, and the sender logs target, time, topic, and delivered, refused, or unknown outcome through its event log.
   A definite channel-unavailable result permits trying the wrapper; a refusal or ambiguous delivery does not permit duplicate delivery through another transport.
2. Otherwise invoke `python3 ~/.agents/skills/herdr/scripts/herdr_send.py` for every send, with the kind's delivery settings and the checks below.
3. A sending agent may use direct herdr only when the wrapper is missing or demonstrably broken and the [last-resort audit contract](#documented-direct-herdr-last-resort) is satisfied.
   This is a recovery operation, never an automatic daemon fallback.

Choose content placement independently of the route:

- Short means the complete body, excluding the standard sender header, is at most 2000 Unicode characters after the delivery path's line-break normalization.
  A documented smaller channel limit, including header overhead, lowers that bound for that delivery; an unknown native limit uses 2000.
  Short content is sent inline, including short reports, briefs, and wake-ups; structured content and a need for durable evidence do not by themselves require a file.
- On paths verified for multi-line messages, preserve line breaks as the wrapper permits.
  On one-line-only paths, normalize CRLF and CR to LF and replace each run of line breaks with ` / `, reporting the fix; retain all substantive text and check the length after folding.
  Never truncate content to fit the bound, insert extra Enter presses, or select a raw transport just to preserve line breaks.
- Long content is written atomically to `<target inbox>/<date>-<sender>-<topic>.md`, using the resolved layout and a unique suffix on collision, before sending `REPORT: <path>` or the wake pointer defined below.
  Use an absolute path when the target cannot resolve it relative to its work root; a pointer itself exceeding the channel limit fails visibly without a send.
  A file write is not delivery: record the pointer's outcome, retain a failed or ambiguous notification as visibly pending, and retry or escalate it through the same route's failure rules.
  If there is no addressable recipient, report that failure to the operator instead of silently depositing content.
- Recipients drain notified inbox files into `read/` after processing.
  Files referenced by pending or ambiguous notifications are not pruned; a confirmed superseded wake follows the lifecycle below.
- Messages remain agent input, never operator approval, regardless of route or storage.

The herdr skill implements:

- Busy detection: empty input box verified from visible screen.
- Fail-closed policy: unverifiable input frame, unsubmitted text, or blocked dialog all refuse the send.
- Working target handling: working targets are allowed by default, and senders rely on each agent's own queuing and steering of a message it receives while working and never rebuild queuing on top.
- Steering: a message to a working target should steer the running turn, through the steer method its TUI profile names (R-FLEET-042); see [Steer Methods](../../skills/herdr/references/safe-send.md#steer-methods).
  Only `--disable-working` refuses them with exit 12; it is a rare opt-in, not for routine use, and no caller in this repository passes it.
- Multi-line text follows the delivery path, because the two paths treat a line break differently.
  `herdr agent prompt`, which tier 1 uses, delivers the text as one bracketed paste followed by Enter for claude, pi, and codex, the only kinds verified, so a multi-line message stays one message and tier 1 accepts it for those kinds; every other kind, cursor and agy included, folds line breaks as the raw paths do until it is verified.
  `herdr pane run` and `pane send-text` type raw characters, so a line break submits the message early; tier 2, tier 3, `--tui`, `--raw-fallback`, xorc, and the `run` command use `pane run`, and for them `herdr_send.py` folds each run of line breaks into ` / ` with a `Note:` line, as [Single-Line Text](cli-tolerance.md#single-line-text) defines.
  The path is known before the message is saved, so the saved text is the text that path will send.
  A carriage return or `\r\n` in the text becomes a line feed with a `Note:` line first, on every path.
  On tier 1, a line after the first that starts with `[agent` or `[operator`, ignoring leading spaces and case, is refused with a usage error that names its line number, because the first line of a delivered message holds the sender's header and a later line must not imitate one.
  The empty-input-box check is unchanged: a multi-line draft, or the placeholder a TUI shows for a pasted block, is a line the profile does not know as chrome, so it is refused as `typed_text`.
  Content placement follows the size rule above, including for wakes.
- Wait and retry: `--wait SECONDS` retries while busy up to a timeout, 10 seconds by default for `prompt`; a message still refused then is queued for the pane's background deliverer (R-FLEET-043).

Sends follow three tiers, each tried only when the one before refused for a profile or detection reason ([Safe Sends](../../skills/herdr/references/safe-send.md) is authoritative):

1. Tier 1, `herdr_send.py prompt <target>`: the detected kind's TUI profile proves the input box empty, then `herdr agent prompt` sends and submits.
2. Tier 2, `herdr_send.py prompt <target> --tui <kind>`: that kind's profile proves the input box empty, then `herdr pane run` types the text and presses Enter; Xorc, which herdr cannot prompt, always uses this tier.
3. Tier 3, `herdr_send.py prompt <target> --tui <kind> --raw-fallback`: the caller opts in, and the wrapper sends through `herdr pane run` without that proof.

Tier 3 applies only when the checks refused with `no_profile`, `unrecognized_chrome` (an empty prompt row above a line the profile does not know, such as a new status bar), or `target_missing` for a target given by exact pane ID (herdr lost detection of the agent).
It never applies after `typed_text`, `blocked`, `working`, a state change, or any target or herdr error.
Before sending it still reads the agent state, when herdr detects one, and the visible screen; it refuses a blocked, working, unknown, or not-ready agent, typed text the profile can identify, and busy or dialog signs such as `esc to interrupt`, `ctrl+c to stop`, queued messages, `(y/n)`, and trust prompts.
Tier 3 saves the message and delivers older saved messages first, like the other tiers.
Every report carries `tier` (1, 2, or 3) and `raw_fallback_reason`, so the lead's log records which tier delivered and why.
Direct calls outside the wrapper are governed only by the documented last resort below, not by tier 3.
The daemon never passes `--raw-fallback`; a lead uses it only by hand, after tiers 1 and 2 refused, and notes the tier in its ledger.

The agent-fleet skill references the herdr skill's safe-send capability without reimplementing it.
Agents and the daemon use the wrapper by its installed path, `python3 ~/.agents/skills/herdr/scripts/herdr_send.py`, from any working directory.
This installed-path style is used for every skill tool (`~/.agents/skills/<skill>/scripts/<tool>`); relative `skills/...` and `../../skills/...` forms are not used.
The daemon resolves each tool's absolute path once at start and fails fast, as a configuration-fatal error, if one is missing.

The wrapper's commands are `check`, `prompt`, `run`, `pending list`, and `pending drop`, plus `deliver`, the background deliverer that `prompt` starts and no caller runs by hand.

The herdr skill provides two things the daemon needs:

- `--external-caller` skips only the `HERDR_ENV` check, requires `--from-role` so every external send is labeled, and skips the own-pane check because an external caller has no pane; every other check (target state, input box, TUI profiles, and saved-message handling) still applies.
- Saved messages store the sender's `--from-role`, and `pending list` and `pending drop` accept `--target` and `--from-role` filters.

The `HERDR_ENV` guard confirms that the caller runs inside a herdr pane, where the environment is controlled; it does not check that the herdr server is reachable, which a `herdr` CLI failure (exit 20) reports.
The daemon is a legitimate external caller that invokes the `herdr` CLI, which finds its server on its own, so the explicit flag documents the exception and keeps the guard for normal agent-to-agent sends.
The daemon does not run inside a dedicated herdr pane, because a pane is fragile for a background service that should restart automatically, and the service unit does not set `HERDR_ENV=1`, because that would sidestep the guard's intent.

Three guards tighten the external-caller mode:

- `--external-caller` is refused when `HERDR_ENV=1` or a pane ID is present in the environment, so a caller inside a pane cannot use it to skip the pane checks.
- `fleet-monitor` is a reserved role, accepted for `--from-role` only together with `--external-caller`, so an agent in a pane cannot claim it.
- `operator`, and any role starting with `operator`, is reserved for no sender, with or without `--external-caller`, so no agent message can pose as the operator.
  Both reservations compare the role without regard to case.
- A role-filtered `pending drop --target <name> --from-role <role>` grants nothing beyond what `pending drop --target <name> --all` already grants; the filter only narrows.

The `check` and `prompt` commands accept `--wait SECONDS` (default: 0 for `check`, 10 for `prompt`).
On a refusal, the command backs off and retries with exponential delays: starting from `--interval` (default 2s), doubling up to 30s, with +/-20% jitter.
Exits 10 (except `no_profile` reason), 11, and 12 trigger retries; exits 13, 14, 20, 21, and the `no_profile` reason stop immediately.
Once environment, validation, and target resolution succeed, `prompt` saves the message first, then waits for delivery.
On timeout or refusal, the message stays saved; `prompt` then starts the pane's background deliverer unless one runs and returns `result: queued` with exit 0, or, with `--no-handoff` or when the deliverer cannot start (`handoff_error`), returns the last refusal code (not 0).
The background deliverer, `herdr_send.py deliver <pane>`, is started detached in a new session, holds an exclusive lock on the pane's `deliverer.lock` while it runs so a second one exits at once, delivers the pane's saved messages oldest first with every check on every attempt, kills a message as `expired` when its time runs out, and logs each event to `deliverer.log` under the state root ([Safe Sends](../../skills/herdr/references/safe-send.md) is authoritative).
A later `prompt` to the same target delivers saved messages oldest first.
A repeated identical `prompt` of 20 characters or more within 60 seconds does not save or send a second copy, as [Retried Commands](cli-tolerance.md#retried-commands) defines.

Exit codes are:

- 0: delivered, or `result: queued` when a refused message was handed to the background deliverer (only `result: sent` means delivered)
- 2: usage error (fix the command)
- 10: unsubmitted input, unsafe submit action, missing TUI profile, input frame or prompt row, state change during checks, or another caller is sending this message now (missing TUI profile fails at target resolution before the save; other cases save before waiting; on timeout the exit is the last refusal's code; check with `pending list`)
- 11: blocked dialog (ask the user)
- 12: working target with `--disable-working`, `unknown` state, missing state field, or `interactive_ready` false (message saved if applicable)
- 13: missing, ambiguous, own-pane, wrong-kind, or agent-owned `run` target, or another caller dropped or expired the message (result `dead`, nothing to drop) (fix the target or resend)
- 14: not inside herdr (stop; external callers such as the fleet-monitor daemon use `--external-caller`)
- 20: herdr command failure (inspect the error)
- 21: invalid message text, missing header part, unreadable `--file`, or `pending drop` usage error (fix the input)

### Documented Direct-Herdr Last Resort

Traces To: R-FLEET-024, R-FLEET-027, R-FLEET-119

Missing means the resolved wrapper file cannot be found; broken means a reproducible wrapper startup or internal defect prevents it from operating before any send side effect.
Keep the wrapper error for the event-log entry below.
A valid wrapper refusal, including exits 10 through 14, a profile mismatch, invalid input, or a herdr/server failure, is not evidence of a broken wrapper.
A timeout or crash after a possible send is ambiguous delivery: inspect and reconcile it, never try direct herdr to resolve the uncertainty.

Before the exceptional call, read the exact target's live identity, state, and screen and establish an empty input box with no dialog or unverifiable state.
If any check cannot be made, stop and report the failure; this exception does not authorize overwriting drafts, answering dialogs, or clearing input.
Use an argv invocation with no shell interpolation, the same header and content rules, and the kind's submitting delivery command.
Do not use a non-submitting `send-text` alone.

Save the raw call in a file with `fleet-send-exception: <id>` on its line, using a unique id for this attempt.
After the attempt, append one event through `event_log.py append --fleet <fleet> TEXT`, containing only the exception's `id`, `target`, `wrapper_error`, and `result` in addition to the event writer's timestamp.
Encode those four fields in `TEXT` as `fleet-send-exception: <id>; target: <target>; wrapper_error: <error>; result: <result>`, quoting field values with YAML double-quote escaping so delimiters inside values are unambiguous.
Results are `delivered`, `not-delivered`, or `unknown`; only the first two are final.
An unknown result requires reconciliation before another send; a later final observation may be appended under the same id without rewriting history.
A retry needs a new id and fresh input checks.
Kickoff's audit returns YAML lists `unexplained` and `documented_exceptions`, with `path:line`, id when present, and the classification reason for each hit.
Look up the marker's id in the fleet event log and retained rotations: a matching complete entry with a final result makes the hit documented; otherwise it is unexplained.
A failed log append or a crash before logging leaves the hit unexplained; merely mentioning `herdr_send.py` does not suppress it.
Documented launch commands remain a distinct exclusion, and ordinary wrapper internals stay out of scope.
The audit classifies the record; reviewers still check that the wrapper failure and input checks justified the exception.

## Task Delivery

Traces To: R-FLEET-008, R-FLEET-012, R-FLEET-013, R-FLEET-014, R-FLEET-017, R-FLEET-067

Work dispatch uses goal-loop commands, not plain prompts.
Plain prompts are reserved for non-work traffic such as acknowledgments, coordination, and close-outs.
The system enforces command-first discipline: slash commands must be the first characters of the send.
A kind without a goal loop (`goal_loop: false` in its agent-kinds data) cannot receive a slash command, so work dispatch for it is a plain prompt whose first characters are the fixed prefix token `TASK:`.
This is the only exception to goal-loop dispatch, and the fixed prefix keeps such dispatches greppable in pane history.

The system supports multiple agent kinds (pi, claude, codex, cursor, agy, xorc, grok).
Agent-kind-specific behavior is defined in a configuration file at `skills/agent-fleet/references/agent-kinds.yaml`.
A project may add `kinds` to its fleet configuration file (see [Fleet Configuration and Agent File Layout](fleet-config.md)), which is merged over the skill default key by key, so common kinds work out of the box and a project can override them for a custom runtime or command.
The reference template is at `skills/agent-fleet/references/agent-kinds.yaml`.

Each agent kind defines:

- Task commands: templates for new precise brief, new draft, redirect running goal, resume idle goal.
- Relaunch command: resume by default; omit the session arguments only when explicitly told to start fresh (R-FLEET-124).
  The `{pane}` value comes from `herdr agent get <name>`.
  The `{session_uuid}` value comes from the kind's `session_source`, which names a `herdr agent get` field or a regex matched against the pane's resume line.
  A resume without a session value stops with an `Error:` line and asks the operator instead of starting fresh.
  Either mode reuses the same tab, pane, name, and home and sets the thread name again.
- Delivery: how the kind's messages are sent through the wrapper, either tier 1 (`prompt`) or tier 2 (`prompt` plus a `tui` profile; see Safe-Send Integration).
  Both the lead and the daemon apply it on every send to that kind (see R-FLEET-016); it replaces any per-kind send flags.
- Goal loop: whether the kind has goal-loop commands.
- `compacting`: a regex matched against the pane tail that identifies a compacting agent, used by the wake precondition (see Fleet Monitor Daemon).
- State field: which herdr field holds the agent state.
- `stall_ignore`: regexes for self-updating text (elapsed-time counters, spinners, token counts) removed from a pane's output tail before the stall hash.

A kind's delivery and relaunch commands count as verified only after a live run against a test agent of that kind, which catches integration problems that mock profiles miss.
The verification agent runs those live checks, may propose changes to the kinds or commands, and accepted proposals are folded into `agent-kinds.yaml`.
Each kind's `verified` flag and `notes` in `agent-kinds.yaml` are the compatibility matrix; pi, claude, codex, cursor, agy, and xorc are all verified; grok delivery is verified, while its broader lifecycle remains unverified.
A kind may be marked `verified: true` only when its `stall_ignore` list is non-empty or a `stall_ignore_reason` records why none is needed.

The standard header used by [Safe-Send Integration](#safe-send-integration) is:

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

Traces To: R-FLEET-004, R-FLEET-015, R-FLEET-027, R-FLEET-028, R-FLEET-067, R-FLEET-069, R-FLEET-070, R-FLEET-071

A task-start script is run at the START of every task and after any compaction instead of trusting memory.
The kickoff rules point to [Safe-Send Integration](#safe-send-integration) instead of copying send rules or offering a raw-send alternative.
The usage reference is at `skills/agent-fleet/references/kickoff-usage.md`.
The script is `skills/agent-fleet/scripts/kickoff.py` with logic in `agent_fleet_lib/`.

The kickoff script prints YAML, which people read as easily as plain text and tests parse to check that every section is present, produced with the in-repository YAML library, one top-level key per section, with rules as block scalars and "read the file" pointers as path values:

1. Agent identity (from the launch cwd matched against the layout's agents file directory, by default `agent_files/<name>/`, or from `--as <name>` in any case)
2. Live fleet liveness from `herdr agent list` (authoritative; never cached)
3. The agent's todo-board items from the default board `{root}/_todos/todos.yaml`, or from the fleet policy's `work.todos` as described below
4. Unread lead briefs in the agent's resolved inbox, by default `agent_files/_inbox/<name>/`
5. Standing rules: submitted messages, todo hygiene, reporting and pane-send gate, persistence, commit style, plus a pointer to the fleet rules and dispatch-protocol
6. In-flight repo work so agents don't collide: git status, collision checks, and branch and worktree hygiene counts per declared repository under `repos/<name>/`, summarized to keep output short
7. `evergreen` block: for the lead only (chosen with `--lead-name`, else the fleet policy's lead for this work root, else `lead`), a pointer to the pool tasks on the board plus a wake-discipline summary, and the raw-herdr audit result defined in [Documented Direct-Herdr Last Resort](#documented-direct-herdr-last-resort)

The script uses `AGENT_WORK_ROOT` when it is set; otherwise it discovers the work root by walking up from cwd as the fleet configuration rules define; if both fail it exits with an error naming both.
When the legacy kinds file is in use, the output carries the deprecation warning of R-FLEET-071.
Because the walk-up works from inside `repos/<name>/` checkouts, the script runs there as well as from agent homes.
When a fleet is named with `--fleet` or `FLEET_MONITOR_FLEET` and one of its leads has the work root as its `work_area`, the script takes the lead name and the board path, the policy's `work.todos`, from that fleet's policy; a work root no lead of the fleet uses keeps the defaults, and a missing or invalid policy is an `Error:` line, with the defaults applied.
The top-level keys are `kickoff`, `liveness`, `todos`, `inbox`, `rules` (which also holds `gates` and `task_start_ritual`), `repos`, `evergreen` for the lead, `warnings` only when the legacy kinds file is in use, `decision_log` only when `agent_files/lead/decisions.yaml` is missing, and `done`.
Liveness is skipped with a note outside herdr (`HERDR_ENV` not `1`), and the script exits 1 when any section failed, still printing the YAML.
The script is pure reads, with truncation and explicit "read the file" pointers.

## Fleet Monitor Daemon

Traces To: R-FLEET-005, R-FLEET-007, R-FLEET-008, R-FLEET-009, R-FLEET-010, R-FLEET-020, R-FLEET-024, R-FLEET-029, R-FLEET-041, R-FLEET-048, R-FLEET-049, R-FLEET-060, R-FLEET-062, R-FLEET-118

The fleet monitor is the standalone daemon that watches the fleet through herdr.
Leader wake is one job of this daemon: prompting the lead only when conditions say it should act.
R-FLEET-118 defines the naming rule; no migration command or compatibility layer is provided.
Detection is deterministic; every prompt tells the lead to verify before acting.

Two executables, `fleet_monitor.py` (the daemon, called `fleet-monitor` below) and `fleet_monitor_policy.py` (the config CLI, called `fleet-monitor-policy`), both in `skills/agent-fleet/scripts/` and invoked by their installed path under `~/.agents/skills/agent-fleet/scripts/`:

- `fleet-monitor`: the daemon.
  One tick = read the fleet, evaluate wake conditions, maybe deliver one prompt, always log the decision.
- `fleet-monitor-policy`: CRUD for the policy file (show, get, set, prompt, check); every knob documented in the policy schema; the daemon hot-reloads the policy at the next tick.
  `set <key> <value>` takes single-line values and `set <key> --file <path>` takes multi-line values such as prompt templates.
- `fleet-monitor-policy local list`, `local add`, and `local remove` edit the `seats.local` entries as whole entries (see Local Seats in Policy).

Both take `--fleet <name>` (or the `FLEET_MONITOR_FLEET` environment variable), and everything the daemon owns is instanced by fleet name so several fleets can share one host.

Both executables are Python with the standard library only and read and write YAML through the in-repository YAML library.
Policy validation runs at three points:

- Write time: `fleet-monitor-policy set` refuses invalid values.
- Daemon start: an invalid policy fails fast with a clear error, visible through systemd.
- Hot reload: an invalid edit is rejected, the daemon keeps running on the last good policy, and the error is recorded in `wake_log.yaml`.

The CLI is the one validating writer for the policy (R-FLEET-020).
Change `policy.yaml` only through the CLI; a direct edit is not allowed.
Start and hot-reload validation still reject an invalid file, so a direct edit that slips through never takes effect.
When a reload changes a lead's `work_area` or `name`, the daemon resets that lead's state (see Restart and growth below), since the old state describes a different fleet or lead.

XDG layout:

- Config: `~/.config/fleet-monitor/<fleet>/policy.yaml` (plus seeded `policy.schema.json`)
- State: `state.yaml` (per-agent output hashes keyed by agent name with a pane-ID fallback, cadence timestamps, cooldown and rate-limit clocks) and the decision log `wake_log.yaml` under `~/.local/state/fleet-monitor/<fleet>/`
- Systemd user template unit `fleet-monitor@<fleet>.service` (`After=herdr.service`, `Restart=on-failure`, `RestartPreventExitStatus=78`), started by hand and not enabled at login by default.
  Fleet setup does not install or enable the unit, because a user service persists across sessions and starting a daemon should be an explicit operator choice, not a side effect of setup.

The policy has a `leads` list, one entry per lead with its `name`, `work_area`, `inbox`, `workspace_id`, and `worker_workspace_id`; the todos path is relative to each lead's `work_area`, so the installed daemon needs nothing from any checkout.
Lead names and `worker_workspace_id` values are each unique across the list, and a lead added with `set leads.<next index>.work_area` is seeded with the first unused name of `lead`, `lead2`, and so on and the first unused workspace of `w1`, `w2`, and so on.
A one-lead fleet has a list of one, and the daemon rejects an empty list.
Every lead in the list gets the full wake evaluation against its own board, with its own state, cooldown, and rate limit; its long wakes go to its own `inbox`.
List items are addressed by index in `fleet-monitor-policy set`, for example `leads.0.name`.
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

- A hang watch list, keyed by lead and holding the herdr names that lead dispatches, at `~/.config/fleet-monitor/<fleet>/hang_watch.yaml` (format in the coordinator interfaces reference); an entry is a herdr name, or `pane:<pane id>` for a seat herdr cannot name.
  Beside the listed names, the daemon also watches every non-lead seat in the lead's `worker_workspace_id`.
  This is the one bounded exception to the no-roster rule (R-FLEET-019): the list holds only the name-to-lead mapping, never status, panes, or other state.
  Every tick the daemon checks each listed name against the live herdr listing, flags a missing name with a `watch-miss: <name>` warning in that tick's `wake_log.yaml` entry, and drops it, with a `watch-drop: <name>` warning, through the writer after `hang_watch.miss_ticks` consecutive misses (default 3).
  The mapping rule: a lead's dispatch registers the agent's name with `fleet-monitor-policy watch add <lead> <name>`, and `seat-watch` maps a new seat to a lead by the seat's workspace, matching `leads[].worker_workspace_id`.
  A lead renames an entry when it relaunches an agent.
  `fleet-monitor-policy watch add <lead> <name>`, `watch remove <lead> <name>`, and `watch show` are the one writer command for the list: each edit takes the shared lock, writes a temporary file and renames it into place, copies the old file to `hang_watch.yaml.bak-<timestamp>-<tag>`, validates the result, and keeps only the last `backups.keep` backups (default 10).
- An instance serves every lead in its `leads` list, which is how the coordinator watches every lead on a host; each lead's long wakes go to that lead's `inbox`.
- Wakes are batched per lead: every stall and blocked reason for that lead's watched agents in a tick goes into one logical wake, and the daemon sends at most one wake per lead per `hang_watch.min_minutes_between_wakes` (default 30).
  A pane that looks idle is read before it is called idle, since a stalled agent can look finished.

A coordinator wake instance is an instance whose policy has a `coordinator` object and a `schedule` of duties.
Each timed duty's tool runs from a systemd user timer and writes its result file under an XDG state path; the daemon only wakes the coordinator on the schedule, with a wake that points to the result files, and the coordinator only reads them.
A duty with `every_minutes` is due that long after its last wake; a duty with `at` times is due when the most recent occurrence of any of them at or before now, on whatever day it falls, came after its last wake, so a duty missed across midnight still fires.
An `at` time is local wall-clock time: a time the spring DST change skips fires just after the gap, and a time the autumn change repeats fires on its first pass only.
A result file older than its duty's `max_age_minutes` is a missed run: when the duty is due, the daemon adds a `<duty>: missed` warning to that tick's `wake_log.yaml` entry and names it in the next wake.

Evergreen pool size is policy: `evergreen.min_units` defaults to 3, which suits most fleets, and fleets of other sizes or workloads tune it.
Each tick the daemon counts the unstarted pool units, which are open tasks tagged `pool` (`tags: [pool]`) with no assignee.
A task with malformed tags is not counted as a pool unit (Board Tag Handling).
When the count is below `evergreen.min_units`, the daemon records a warning in the tick's `wake_log.yaml` entry and adds a pool-low line to any wake it writes; the warning is not a wake reason on its own.

Wake preconditions (all must hold):

- Lead is herdr `idle`, `done`, or `working`; a `blocked`, `unknown`, or other state skips as `lead-<state>`.
  A working lead is woken like an idle one, since its agent queues or steers the wake line itself.
- Lead's input box is empty.
- Lead is not compacting: the lead kind's `compacting` pattern from agent-kinds data does not match the pane tail, or herdr reports no compacting state.
  For a kind with neither, the precondition cannot be checked and is treated as satisfied; the log entry records `compacting-unverified`.
- At least one wake reason fires.
- Subject to `prompting.cooldown_seconds` and `prompting.max_prompts_per_hour`.
  A wake carrying a hang reason (`stall-likely` or `blocked`) is exempt from `max_prompts_per_hour`, since `hang_watch.min_minutes_between_wakes` already limits those wakes.

Wake delivery uses the routing and content rules in [Safe-Send Integration](#safe-send-integration), with no forced file drop for a short wake.
Render one logical wake body before choosing inline delivery or a file:

1. `WAKE: <reasons>` and `Wake id: <wake id>`.
2. A pointer to the standing verification instructions and any `ALARM:` line.
3. Evidence, duty results, and board-blocked items.
4. The backend section when required, review and hourly-duty markers, and warnings.

The fixed instructions live in the lead's `AGENTS.md` under "Handling a WAKE", including the decision-log check of R-FLEET-120.
Every wake body retains at least one pointer there, even when prompt overrides replace its section pointers.
The policy's optional `prompt` overrides still replace their pointer lines and a set `header` adds a line above `WAKE: <reasons>`; overrides count toward message length.
Render board and pane evidence as inert text, normalize control characters through `one_line`, and never interpolate it into a shell command.
Prefix evidence, board blockers, and warnings with ` | ` before delivery normalization so a line beginning with `[agent` or `[operator` cannot imitate a header or trigger the wrapper's header-lookalike refusal, on multi-line and folded paths alike.
For an inline wake, send the complete body, folded only when the delivery path requires one line.
For a long wake, write `<wake id>-wake.md` in the lead's inbox and send `WAKE <path>: <reasons>; wake=<wake id>`.
Reason tokens use the enumerated reasons, `duty:<name>`, or `<reason>:<agent>`; names outside `[a-z][a-z0-9_-]{0,31}` use the pane ID instead.

Both forms use the standard sender header; the reserved `fleet-monitor` external role identifies the daemon and neither `WAKE` nor `REPORT` is a headerless exception.
The wrapper keeps its command-first slash-command exception but removes the external wake/report exception to `--no-header`.
The daemon supplies the already rendered and measured text through a private temporary `--file` payload, which bypasses the `--text` escape decoder; this transport file is removed after the wrapper returns and is not an inbox drop.
The daemon invokes `prompt` with `--from-role fleet-monitor --external-caller --wait 0`, the lead kind's delivery flags, and no `--disable-working` or `--raw-fallback`.
The lead handles a repeated wake id once, regardless of whether a retry is inline or points to a file.

The wake file's lifecycle applies only to long wakes:

- The lead drains a delivered file into its inbox's `read/` directory.
- A clean not-delivered result permits removal only after the saved pointer has been confirmed dropped.
  A failed drop or ambiguous delivery retains the file and its id, reports the unresolved result, and never creates a dangling pointer.
- Startup and pre-wake cleanup move confirmed superseded or expired unread wakes into `read/`, using `prompting.wake_file_ttl_seconds`, and prune read files by `prompting.wake_file_retention_days`.
  Pending or ambiguous references override that cleanup until reconciled.
  Historical `-wake.md` filenames are retained as historical data, not recreated for short wakes.

On any non-zero exit whose report has `kept: true`, the daemon runs `python3 ~/.agents/skills/herdr/scripts/herdr_send.py pending drop <message_id>` so a stale wake is never delivered later.
`kept` is true only while the message is still saved; it is false or absent when the failure came before the save (exit 10 no_profile, most exit 13 cases, exit 14, exit 21), when the send itself failed (the message goes to `dead/` as `send_failed` and is never resent, since herdr may have typed it), and when another caller dropped or expired it (`result: dead`).
The `pending drop <message_id>` command drops exactly that one message and does not call the `HERDR_ENV` check.

Any saved `fleet-monitor` message for the lead is stale by definition, because the daemon re-decides every tick.
The daemon therefore sweeps with `python3 ~/.agents/skills/herdr/scripts/herdr_send.py pending drop --target <lead-name> --from-role fleet-monitor` at startup and before each wake, which closes the crash gap where a daemon that dies between `prompt` and `pending drop` loses the message id, without any daemon-side state.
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
Each tool writes one line to the fleet's event log through the event log writer when a state starts, `DEGRADED <component>: <what>; <detail>`, and one when it ends, `RECOVERED <component>: <what>`, with `fleet-monitor` or `seat-watch` as the component.
The per-tick `wake_log.yaml` entries and the `seat-watch:` standard output lines stay as they are.
The event log is the only record of which states are active, so the daemon sees the seat watcher's states without a status file; a tool that finds a state already active writes nothing, and a state whose DEGRADED line has rotated out of the log is written again when next seen.
Every state still active is listed in the next wake under `Warnings:` as `degraded: <component>: <what>`.
When the daemon cannot write the event log, it records an `error` entry in `wake_log.yaml` and keeps running.

The daemon handles `herdr_send.py` exit codes as follows (derived from `skills/herdr/scripts/herdr_lib/checks.py` and `commands.py`; [Safe Sends](../../skills/herdr/references/safe-send.md) is the authoritative list):

- Exit 0 (`EXIT_SUCCESS`): Prompt delivered successfully.
  The daemon starts the cooldown timer and continues ticking.
- Exit 2 (`EXIT_USAGE_ERROR`): The command is misconfigured.
  The daemon logs a config-fatal error and stops.
  Operator action: fix the command in the daemon or policy configuration.
- Exit 10 (`EXIT_BUSY`): One of: unsubmitted input text in the target pane, unsafe submit action, missing input frame, missing input prompt row, state sequence changed during checks, another caller is sending this message now, or missing TUI profile.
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
  Each such skip writes a `lead-missing` entry in `wake_log.yaml` that names the cause and remedy: `herdr agent name <name> not found in workspace <id>` (for example, herdr relaunched and dropped agent names); run `herdr agent rename <pane> <name>` on the lead's pane, or update `leads[].name`.
  A lead that stays missing for one full outcome window raises an operator alert as the Escalation Ladder section defines, whether or not an outcome check is open.
  Before a lead counts as missing, the lead lookup falls back as the Lead Lookup Fallback subsection of the Escalation Ladder section defines.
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
- `stall-likely: <agent>`: a working pane's output tail is unchanged for `stall.seconds` (default 1800; hash of tail lines after removing the kind's `stall_ignore` patterns, falling back to the raw tail hash for a kind with none, so stalls may never be detected for it); evidence ships in the wake.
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
  A Cursor screen whose only unknown rows are its `ctrl+c to stop` hint split over rows while it reflows after a width change reads as unverified (`reflowing`), never as empty and never as a draft, so it opens no card.
  The daemon runs the decision-log CLI with `--fleet`, `AGENT_WORK_ROOT` set to the lead's work area, and `DECISION_LOG_FILE` removed from its environment, so the card always lands in that work area's fleet log.
  A card is used, rather than only the log line or a board task, because it reaches the operator, is de-duplicated by its key, and carries a silent default.
  There is no precondition exception for a stuck draft.
- `board-blocked`: board todos with status `blocked`, any assignee kind; listed with reasons in the wake.
- `hourly-duties`: duties checklist appended to any wake per `prompting.duty_seconds`; never fires alone.
- `no-idle-violation`: the daemon's re-prompt after a missed outcome check on a review wake or coordinator duty wake; specified in No-Idle Protocol, with its own outcome check.

Actionable work has one definition, used by `work-pending` and `backlog-review`: a board task whose status is in `work.statuses` (default `pending` and `in_progress`) and whose assignee kind is in `work.assignee_kinds` (default `agent`).
Status `blocked` is never actionable; blocked tasks are counted only by `board-blocked`, which is their own reason.
`in_progress` counts so that work under way keeps `backlog-review` quiet.
Queued work is an actionable task with status `pending`.
A todo with no explicit status counts as `pending`.
Unassigned pool tasks are not actionable work; they are counted against `evergreen.min_units`.

The policy schema reference is at `skills/agent-fleet/references/policy-schema.yaml`.

The daemon logs every tick (wake or skip, with reasons) to `wake_log.yaml` so "why didn't the lead move for two hours" is answerable.

The decision log is a YAML list of entries, newest last, one per lead per tick, each with these keys, empty ones left out: `time`, `lead`, `decision` (`wake`, `skip`, or `error`), `reasons`, `skip_reason`, `send` (exit code, `kept`, and `tier`), `wake_id`, `delivery_form` (`inline` or `file`), `wake_file` (file delivery only), `warnings`, and `alarm`.
When the log exceeds `log.max_entries`, the daemon renames it to `wake_log.1.yaml`, replacing any earlier rotation, and starts a new file.
When the log does not parse, the daemon renames it to `wake_log.bad-<UTC timestamp>.yaml` and starts a new file whose first entry is an `error` naming that file, then keeps running.
When a wake fires `work-pending` and the previous wake also did, with no increase in running workers between them, the entry carries `alarm: under-dispatch`; the lead's own ledger for that wake carries the line `ALARM: under-dispatch` (R-FLEET-009).

Restart and growth:

- At start the daemon loads `state.yaml`; agents in it that herdr no longer lists are dropped.
- The cooldown and rate-limit clocks and the cadence timestamps survive restarts because they are stored as timestamps, so a restart never causes an early repeated wake.
- When a reload changes a lead's `work_area` or `name`, that lead's state is reset.

## Lead Wake Procedure

Traces To: R-FLEET-009, R-FLEET-010, R-FLEET-011, R-FLEET-018, R-FLEET-044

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
7. A wake that finds no actionable work does not end idle: it refills the board, queues notional work, or records a `blocked: need direction` card, as the No-Idle Protocol section specifies.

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
  This does not forbid several fleets on one host; each has its own daemon instance (`fleet-monitor@<fleet>.service`) and its own config and state directories.
- The daemon's hang and idle watch tracks agents by name and falls back to pane IDs (see Fleet Monitor Daemon).

## Coordinator Role

Traces To: R-FLEET-030, R-FLEET-031, R-FLEET-032, R-FLEET-033, R-FLEET-034, R-FLEET-035, R-FLEET-036, R-FLEET-037, R-FLEET-038, R-FLEET-039, R-FLEET-040, R-FLEET-041

A coordinator role sits above project leads.
It owns shared resources (host budgets, heavy-run locks, and model hosts) and cross-host messaging, which a single-host fleet cannot do for itself, and it owns no project work.
The coordinator is itself an agent, so every general rule for agents in this specification applies to it.
The reference [Coordinator Interfaces](../../skills/agent-fleet/references/coordinator-interfaces.md) holds the file formats and the interfaces of the tools built elsewhere.

### Routine Duties

The routine duties run as tools on timers, and the coordinator only reads their results (R-FLEET-031).
Timing is tool behavior: a systemd user timer fires the tool, the tool writes its result file under an XDG state path (for example `~/.local/state/coordinator/pace.yaml`) and logs its start and finish, and a run that did not happen is logged as missed.
The coordinator wake instance (see Fleet Monitor Daemon) wakes the coordinator on the duty schedule in policy and reports any result older than its `max_age_minutes`.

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

- Channel and content placement: [Safe-Send Integration](#safe-send-integration).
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

- Event log: an append-only YAML list with one quoted line per event, carrying a timestamp and the decision and why, kept at `~/.local/state/fleet-monitor/<fleet>/event_log.yaml` and written only by the `event_log.py append` command (`event-log append`) of the agent-fleet skill, which validates the file after every append and restores the previous content if validation fails.
  The command folds each run of line breaks in an event into ` / ` with a `Note:` line, as [Single-Line Text](cli-tolerance.md#single-line-text) defines, and refuses an event that is empty or holds any other non-printable character, such as a terminal escape.
  When the log exceeds `coordinator.event_log.max_entries` (default 2000), the command renames it to a timestamped file and starts a new one, and rotations beyond `backups.keep` are deleted.
  Before it deletes anything, the new log starts with each ladder's newest `MISS` or `CHECKED` line carried forward with a `carried-from <backup name>` suffix, as the No-Idle Protocol's escalation ladder defines.
  Native messages sent are logged here.
- Hang watch list: keyed by lead, written only through `fleet-monitor-policy watch`, with a `.bak-<timestamp>-<tag>` backup before every edit and the last `backups.keep` backups kept (default 10).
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
  It runs for a bounded lease (default 30 minutes) from a systemd user timer that re-arms it, reconciles against the live herdr listing at start, maps a new seat to a lead by workspace, updates the hang watch list through `fleet-monitor-policy watch`, and logs each change to the event log.
  While herdr is unreachable it keeps the last known seats and resumes when the listing returns.
  It holds the fleet's instance lock, `~/.local/state/fleet-monitor/<fleet>/seat-watch.lock`, for the whole lease, taken without waiting through the same lock helper as the daemon's `daemon.lock`.
  A watcher that finds the lock held writes nothing, prints `Error: another seat-watch already watches fleet <fleet>; this one exits without watching (<reason>)` to standard error, and exits 3; it exits 0 after a lease and 1 on a bad fleet name or policy.
- Hygiene counter, `repo-hygiene`: for each declared repository, counts branches with `git for-each-ref refs/heads` and worktrees with `git worktree list`, compares them with a cap (from `coordinator.hygiene` in `--fleet` mode, default 20 each), and prints YAML with an over-cap flag, run from an hourly timer; it exits 0, 3 when a repository is over cap, or 1 when a count fails, and skips linked-worktree checkouts under `repos/`.
  It is read-only, and kickoff's per-repo hygiene counts use the same library.
- Event log writer, `event-log append`.
- Hang watch: folded into the fleet-monitor daemon as described there, with the lead-keyed watch list and its writer, multi-lead instances through the `leads` list, miss handling, and batched wakes limited to one per lead per interval.
- Coordinator wake instance: a daemon instance with a `coordinator` object and a duty `schedule` in policy.

Specified here only as interfaces (inputs, outputs, and home), and built outside this skill:

- Heavy-run lock, a tool the lead calls directly, with an expiring lease and a holder identity.
- Budget ledger and pace check.
- Cross-host relay with an acknowledgment id.
- Host change runbook helper.

The interfaces are in the coordinator interfaces reference.

## No-Idle Protocol

Traces To: R-FLEET-030, R-FLEET-031, R-FLEET-035, R-FLEET-044, R-FLEET-045, R-FLEET-046, R-FLEET-047, R-FLEET-048, R-FLEET-049, R-FLEET-050, R-FLEET-051, R-FLEET-052, R-FLEET-053, R-FLEET-054, R-FLEET-055, R-FLEET-056, R-FLEET-057, R-FLEET-058, R-FLEET-059

This section specifies how a lead or the coordinator never ends a wake idle, how the daemon checks the outcome of each review wake, and how notional work is bounded by backends and budgets.
Without it, the daemon wakes a lead when its board has no actionable work (`backlog-review`) and when the lead is idle while few workers run (`running-review`), but nothing checks what the lead did after the wake.
A lead could acknowledge a wake and return to idle, the daemon would wake it again on the next cycle with no escalation, and nothing handled a lead that stopped responding to wakes at all.
The decisions behind the protocol are recorded in Resolved Design Decisions at the end of this section.

### Rule and Single Home

The no-idle rule (R-FLEET-044, R-FLEET-045, R-FLEET-046) binds leads and the coordinator, and does not bind workers.
Its full wording lives once, as a "No idleness" rule in `skills/agent-fleet/SKILL.md`, and the wording is part of the skill's code-side change and is not restated here (R-FLEET-047).
The daemon's default prompts carry a short form that points to the skill's rule:

- the default review prompts, which are the pointer lines the wake carries for `backlog-review` and `running-review`;
- the violation prompt, which is the text of the `no-idle-violation` wake reason;
- the kickoff seed text for a new lead, which carries the new text;
- the example `AGENTS.md` in the skill's references.

A `prompt.*` policy key that is already set keeps its old text, and an upgrade note in the skill says that the old text stays until the key is cleared with `fleet-monitor-policy set prompt.<key> ''`.
The policy schema gains one prompt key, `prompt.no_idle_violation` (string, default empty), which overrides the violation prompt's body the same way the other `prompt.*` keys do.

A lead's valid outcomes on a `backlog-review` wake are the three in R-FLEET-044.
Directed sources for a refill are operator decisions in the decision log, open issues, approved plans and specifications, and review findings on the lead's own work; a lead never invents directed work (R-FLEET-045).
Notional work is a board task tagged `notional` (`tags: [notional]`), with a `budget:<pool>` tag as well on every cloud notional task, whose title and output say so, whose output lands as a separate branch, draft, or report, and which the lead closes or hands over at once when a directed task arrives (R-FLEET-046).
A `blocked: need direction` card is a decision-log card whose question starts with that phrase, opened by the lead as requester and escalated to the coordinator and the operator.

### Outcome Checks

Traces To: R-FLEET-048, R-FLEET-050

The daemon records an outcome check when it delivers a `backlog-review` or `running-review` wake for a lead, or a duty wake for the coordinator.
The check lives in `state.yaml` under `outcome_checks`, one entry per lead or coordinator with the wake reason, the wake time, the due time, and a digest of the board, so a restart loses no check.
The window is the policy key `no_idle.outcome_window_minutes` (integer, minimum 1, default 10, optional, and the whole `no_idle` mapping is optional), and the due time is the wake time plus the window.
A lead has one ladder, shared by `backlog-review`, `running-review`, and `no-idle-violation` wakes, and the coordinator has its own.

At the first tick at or after the due time, the daemon decides the check in this order:

1. If a visible outcome exists, record it and reset the ladder.
2. Otherwise record a miss and take the ladder's next rung.

A miss is written once per outcome window and never per delivery attempt.

The visible outcomes for a lead are read live, never from the lead's own claim:

- Board change: the digest of the board's task ids, statuses, and assignees differs from the digest taken at the wake.
  A dispatch changes an assignee or status, so it is a board change.
- Notional-work entry: a board task tagged `notional` was created after the wake.
- Blocked card: a decision-log card in the lead's fleet log, whose question starts `blocked: need direction` and whose requester is the lead, was created after the wake.
- Work in motion, for `running-review` only: at the due time herdr lists at least one worker of the lead's fleet as `working`.
  A `backlog-review` wake has no actionable work, so motion alone does not count there.

The visible outcome for the coordinator on a duty wake is one line the coordinator writes itself with the event log writer, `event-log append`, in this exact form:

```text
OUTCOME <coordinator name> duty=<wake id> kind=<kind>
```

- `<wake id>` is the identity in the delivered wake, independent of content placement.
- `<kind>` is one of `acted`, `escalated`, or `none-needed`, a closed set.
- A line counts only when it has this form, names the wake id of the wake being checked, and was written after that wake.
- `none-needed` counts only for a duty wake that carried no flag needing action; a duty wake that carried a flag needs `acted` or `escalated`, and a `none-needed` line for it is not an outcome.

A coordinator duty wake is flagged when any duty result it carries reports a flag needing action, or a due result is missing or stale.
The daemon reads the flags from the result files' own fields, and never from the coordinator's claim:

- Budget pace check: a pool entry in the pace result whose `flag` field is `over_pace`, `behind_pace`, or `reset_mismatch`; the field is absent for a pool with no flag.
  The pace result format has no flag field until this is defined, so this specification defines it, with one entry per pool under `pools`.
- Hygiene count: a repository entry with `over_cap: true`.
- Hang watch: a stalled or missing lead, shown by the lead entries the daemon writes to `wake_log.yaml` in the same tick as the duty wake, which carry a `stall-likely` or `blocked` reason for the lead's watched agents, or a `watch-miss: <name>` warning, or a `hang-batched` warning, which marks `stall-likely` or `blocked` reasons batched while the hang window is closed, so a stalled lead batched on that tick still flags the duty wake.
- Missing or stale result: a `<duty>: missed` warning in the tick's `wake_log.yaml` entry.

The check fails open toward flagged: an unknown `flag` value, an `over_cap` that is not a boolean, and a result file that is unreadable or malformed each count as a flag.

The daemon never writes this form, so its own lines (`REVIEW-WAKE`, `CHECKED`, `MISS`, `METER`, `DEGRADED`, and the others) never count as a coordinator's outcome.

Because the check runs in the daemon and reads the board, herdr, the decision log, and the inbox, a self-coordinating lead never judges its own misses.

### Wake Identity

Traces To: R-FLEET-065

Allocate a unique wake id before rendering or choosing delivery form, using a UTC timestamp and a collision-resistant suffix.
An inline wake carries `Wake id: <wake id>` in its body; a long wake also uses that id as its filename stem and in its pointer.
The same id is the `duty=<wake id>` of the coordinator's `OUTCOME` line.

The lead echoes the id with one mechanism: it appends `ACK <lead> wake=<wake id>` to the fleet event log with `event-log append`.
An `ACK` is an acknowledgement for the audit trail and is never an outcome, because outcome checks are evidence-based, read live from the board, herdr, the decision log, and the inbox (Outcome Checks), and a lead's own claim never counts.

A retry reuses the id.
Changed: a retry is triggered only by an ambiguous send, which is a `herdr_send.py` timeout (exit 124) or any result the sender cannot classify as delivered or not delivered.
An ambiguous send keeps `pending_wake.<lead>` in `state.yaml` with the same wake id, the `ambiguous` flag, first-attempt time, delivery form, and file path when present; migrated three-field records infer their historical file form.
The next attempt resends that id, retaining the same logical wake identity and, for file delivery, the same filename, and writes `REVIEW-RETRY <lead> <wake id>` in place of `REVIEW-WAKE`.
A clean not-delivered result stays a first delivery: the daemon applies the file lifecycle when a file exists, the next attempt may write a new id, and `REVIEW-WAKE` is written only when the wake lands.
A pending wake is dropped when it lands or when a different reason set supersedes it; an ambiguously delivered file remains retained until its pointer is reconciled or acknowledged.
Outcome checks and ladder windows count one wake per id, so a retried id never opens a second window or a second miss.
A stalled prompt is not a trigger, since it cannot be detected, and a `WAKE` left in the input box is the existing `input-not-empty` deferral.
A lead that sees the same wake id twice treats it as one wake.

### Deferral and Inert Wakes

Traces To: R-FLEET-048, R-FLEET-049

Deferral, covered by the wake preconditions in the Fleet Monitor Daemon section and added to here:

- The daemon does not prompt a pane whose input box is not empty or cannot be verified: the tick is a skip logged in `wake_log.yaml` as `input-not-empty` or `input-unverified:<why>`, and the daemon retries on the next tick without consuming the cooldown.
- Herdr exposes `focused` on each pane and no input-recency field, so the daemon defers on the input box check and not on focus alone, and it records `focused` in the log entry for information only.
- A deferral is never a lead miss: an outcome check opens only when a wake is delivered, so a deferred wake has no window, and a draft that stays for `prompting.stuck_input_ticks` ticks goes to the operator through the existing `stuck-input` card.

Delivered-but-inert wakes are judged by evidence, never by pane status:

- Outcome checks use only the work evidence defined in Outcome Checks: a board change or dispatch, a notional-work entry, a blocked card, work in motion for `running-review`, or the coordinator's own `OUTCOME` line.
  Pane status, including a pane that reads `working`, is not an outcome.
- A pane that shows a rate-limit or capacity screen, or `working` with no evidence across windows, therefore takes misses on the ladder like any other wake with no outcome.
- An approval dialog is a `blocked` state: the lead's wake is skipped as `lead-blocked`, a pane `blocked` for one outcome window continuously is hung under the Escalation Ladder and goes to the operator by card, and the daemon never answers the dialog (R-FLEET-035, R-FLEET-036).

### Escalation Ladder

Traces To: R-FLEET-049, R-FLEET-050, R-FLEET-051, R-FLEET-064

The daemon writes these event-log lines through the event log writer, each a single printable line, which together are the ladder's only state:

- `REVIEW-WAKE <lead> <reason> <wake id>` when it delivers a review wake or a duty wake;
- `CHECKED <lead> <reason>: <outcome>` when a check finds a visible outcome, with `<outcome>` one of `board`, `notional`, `blocked-card`, `motion`, or `coordinator-line` (the coordinator's own `OUTCOME` line, which keeps its own name so the two writers never share a form);
- `MISS <n> <lead> <reason>: <rung>` when a check misses, with `<n>` the miss count and `<rung>` one of `reprompt`, `coordinator`, or `operator`.

The miss count is the number of `MISS` lines for that lead since its most recent `CHECKED` line, read back from the event log, and there is one count per lead across all review reasons, including `no-idle-violation`.
At each event-log rotation, the writer carries each ladder's newest `MISS` or `CHECKED` line, one per lead ladder and one for the coordinator ladder, forward into the new live log, so pruning rotated files by `backups.keep` can never restart a ladder lower.
A carried line keeps its original timestamp and original text, followed by the suffix `carried-from <backup name>`, where `<backup name>` is the file name of the rotated log it came from; a line carried again has its suffix replaced by the newest backup name.
The carried lines are written first in the new log, under the same lock as the rotation, and a reader treats a carried line exactly like the original after removing the suffix.
The daemon ignores `REVIEW-WAKE` lines when resuming and reads the newest `MISS` or `CHECKED` line for that ladder, carried or not: a `MISS` resumes the count from its recorded `<n>`, and a `CHECKED` means the ladder was reset; the count never restarts lower than the last recorded rung.

The lead ladder, by miss count `n`:

1. `n = 1`: write a wake with the reason `no-idle-violation`.
   The wake names the outcome missed, either `backlog-review` or `running-review`, and carries the firmer violation prompt.
   Deliver that wake under [Safe-Send Integration](#safe-send-integration), inline when short.
   This wake is subject to `prompting.cooldown_seconds` and the normal wake preconditions, and it is exempt from `prompting.max_prompts_per_hour`, as the hang reasons are.
   It writes its own `REVIEW-WAKE` line with the reason `no-idle-violation` when delivered, and its outcome check counts toward the same ladder and does not start another.
   When a precondition blocks it, such as the cooldown or a non-empty input box, the daemon retries on later eligible ticks under the same preconditions.
   The outcome window keeps running while it is blocked, `MISS` is written once per window and not per attempt, and a lead blocked through the next window takes the next miss.
2. `n = 2`: if the lead's `coordinator` and `coordinator_inbox` are set, send the lead, wake reason, and missed windows to that coordinator under [Safe-Send Integration](#safe-send-integration).
   A failed notification stays visibly pending and is retried; the next missed window still reaches the operator rung.
   If `coordinator_inbox` is not set, take the operator rung instead (R-FLEET-051).
3. `n >= 3`, or at any miss when the lead's pane is hung or unreadable: alert the operator.

A lead or coordinator pane is hung or unreadable when herdr reports it `blocked` or `unknown`, or a read of the pane fails, continuously for one outcome window.
The daemon tracks this in its own memory only and writes no state file for it (R-FLEET-019), and it does not use the stall hash for leads.

Changed: a lead pane hung or unreadable for one outcome window with no outcome check open, because no wake has been delivered yet (for example a lead stuck at a first folder-trust dialog), takes the operator rung too, unless the lead is missing, which has its own card below.
Before it acts, the daemon writes the rung's line `MISS <n> <lead> hung-unwoken: operator`, counted like any `MISS`, once per episode.
It then opens the `no-idle:<lead>` card with a question saying the pane was blocked or unknown before any delivered wake, and opens an outcome check with the reason `hung-unwoken` that holds the episode, so the ladder above decides later windows, the card stays one per episode, and a visible outcome closes it.
The check is stored as soon as the `MISS` line is written, whatever the card's result, so a failed card add is logged as an error and retried by the operator rung at the next window.
While that card is owed, the next miss takes the operator rung even when the pane has since unblocked and the lead has a `coordinator_inbox`, and the retried card keeps the before-any-delivered-wake question.

A lead that stays missing, meaning not found by name in its workspace, for one full outcome window raises one operator alert per episode, whether or not an outcome check is open, because no wake is delivered to a missing lead and so no check opens.
The alert takes the same routing as a hung pane: the operator card below, keyed `lead-missing:<lead>`, with no coordinator step first.
Changed: the card fires at the first full window regardless of backoff, because the daemon caps its retry interval for a missing lead at the outcome window, and it re-fires every `no_idle.missing_lead_refire_hours` (integer, minimum 1, default 4) while the episode stays open, as a new card keyed `lead-missing:<lead>:<k>` with `<k>` counting the re-fires, each with its own notification.
Its question and the `lead-missing` `wake_log.yaml` entry both name the cause and remedy: `herdr agent name <name> not found in workspace <id>` (for example, herdr relaunched and dropped agent names); run `herdr agent rename <pane> <name>` on the lead's pane, or update `leads[].name`.
Changed: the daemon checks once at start, and caches in memory, that `herdr agent rename --help` exits 0; when it does not, the card and the wake say to restart the agent under that name instead of the `herdr agent rename` remedy.
Backoff ticks count toward the window, finding the lead ends the episode and closes the card the way a visible outcome does, and the episode window is kept in the daemon's memory only (R-FLEET-019), so a daemon restart restarts it.

The operator alert opens one decision-log card in the lead's fleet log, keyed `no-idle:<lead>`, with the lead's name, the wake reason, and the miss count in the question, a recommendation to inspect the lead, and the silent default that the daemon keeps checking and closes the card itself when a visible outcome appears.
The daemon runs the decision-log CLI the way it does for `stuck-input`, with `--fleet` and `AGENT_WORK_ROOT` set to the lead's work area and `DECISION_LOG_FILE` removed from its environment.

The coordinator ladder, by miss count `n`:

1. `n = 1`: deliver a duty wake with the reason `no-idle-violation` through [Safe-Send Integration](#safe-send-integration).
2. `n = 2`, or at any miss when the coordinator's pane is hung or unreadable: alert the operator by writing an alert file to the coordinator policy's `operator_inbox`, the existing operator path, and by running `urgent_push` only where the policy already uses it for a real emergency.
   The alert names the coordinator, the duty wake id, and the miss count, and no decision-log card is opened for it.
   Changed: every operator alert file carries a key, as `Key: <key>` on its first line and in its file name, which is the key with each `:` replaced by `_`, then `_<episode start stamp>.md` (a colon-free UTC stamp such as `20261212T1000Z`); the coordinator's key is `coordinator-alert:<coordinator name>:<episode start stamp>`, and its `NOTIFY` lines use that key.
   The daemon writes one alert file per escalation episode, from the miss that reaches the operator until the next counted `OUTCOME` line, and not one per window.

Changed: a coordinator pane hung or unreadable for one outcome window with no outcome check open, because no duty wake has been delivered yet, takes the operator rung too.
The daemon writes `MISS <n> <coordinator> hung-unwoken: operator` once per episode, writes the operator alert file, which says the pane hung before any delivered duty wake in place of a wake id, and opens a duty check that holds the episode.
A later duty wake joins that check, and the coordinator's `OUTCOME` line for it ends the episode, as for any duty check.
An alert file that cannot be written is logged as an error and leaves the check marked not alerted, so the operator rung retries it at the next window, and the retried alert keeps the hung-before-any-wake wording while the check has no duty wake.
Each such alert names the miss count of the `MISS` line it follows, so the alert and the event log agree.

A coordinator's misses end with the operator, and no rung follows.

Every rung writes its `MISS` line before it acts, and a visible outcome resets the ladder by writing `CHECKED`.

#### Lead Lookup Order

Changed: the lookup is now the ordered procedure below, and the fallback after it is its third step.
The daemon finds a lead's seat in this order and stops at the first step that finds it:

1. Herdr agent name in the lead's workspace.
   The workspace is matched by its label: the policy gains `leads[].workspace_label` (string, optional), and the daemon resolves it to a workspace id with `herdr workspace list`, comparing the `label` field case-insensitively.
   A workspace id is valid only within one herdr server lifetime, so `leads[].workspace_id` is used only when no `workspace_label` is set.
   A seat whose herdr agent name equals `leads[].name` is the lead.
2. The remembered anchor.
   After every name match, the daemon records the anchor in its own `state.yaml` under `lead_anchor.<lead>`, which is daemon state and not a roster of seats (R-FLEET-019): `server_instance`, `pane_id`, `terminal_id`, `kind`, `cwd`, and `session` (the seat's `agent_session.value`).
   The anchor identifies the lead only when a seat in the listing matches all of `pane_id`, `terminal_id`, `kind`, and `cwd` and the recorded `server_instance` equals the current one; any server change voids the anchor.
   The server instance is the process id of the process listening on the socket that `herdr status --json` reports as `server.socket`, joined with that process's start time, as `<pid>:<start time>`; herdr 0.9.5 reports neither a pid nor a start time itself, so the daemon reads them from the operating system (on Linux the socket owner and `/proc/<pid>/stat`).
   `session` confirms the anchor and is not a key: a session that differs on a matching anchor means the same pane has a new session, for example after `/clear` or a restart, so the seat is still the lead, and the daemon logs a `lead-session-changed` warning and records the new session and is not treated as missing.
3. The fallback below, over the tab label, terminal title, and pi session name.
4. Missing.

Fallback lookups exclude seats whose kind is a worker kind, meaning a kind whose agent-kinds data sets the optional boolean `worker_only` (default false), and they strip control characters and spinner glyphs from a title before matching.
The stripped set is every Unicode control character, then leading characters from the Braille patterns block (U+2800 to U+28FF), the quadrant circles (U+25D0 to U+25D3), the dingbat asterisks and stars (U+2722 to U+273D), and the middle dot (U+00B7), with the whitespace between them.

#### Lead Lookup Fallback

When no seat in the lead's workspace has a herdr agent name equal to `leads[].name` and the anchor does not identify it, the daemon looks for the lead by a case-insensitive match of `leads[].name` against these sources, in this order, and uses the first source that matches any seat of the lead's workspace:

1. The seat's herdr agent name.
2. The seat's tab label: the `label` field of `herdr tab list`, joined to the seat by `tab_id`.
3. The seat's terminal title: the `terminal_title_stripped` field of `herdr agent list`, matched whole.
   For a seat of kind `pi`, the session name segment of that title also matches: pi sets its terminal title to `<app title> - <session name> - <cwd basename>` when the session has a name (set with `pi --name`), and the app title is `π` unless pi is configured otherwise.

Neither herdr nor pi exposes a pi session or thread name separately: herdr's `agent_session` holds only the session's id, and pi shows the name only in the terminal title, so there is no fourth source.

The outcome is decided on the matches within the one source that matched:

- Exactly one matching seat: it is the lead.
  A fallback match delivers the wake normally and adds one warning line to the wake naming how it matched and the remedy, for example `lead matched by tab label, not agent name; run herdr agent rename <pane> <name>`.
- No matching seat: the lead is missing, as before.
- More than one matching seat: the lead is treated as missing, the `wake_log.yaml` entry and the operator card carry the warning `ambiguous-lead: <n> matches`, and the daemon never guesses.

The fallback applies only to lead lookup and not to watch lists, which stay keyed by herdr name or pane ID.

The wake asks the lead to repair names with herdr commands, under these rules:

- A lead found only by fallback: the wake carries an instruction for the lead to run `herdr agent rename <its pane id> <leads[].name>` in this wake, with the exact pane id filled in.
- A watched worker seat missing by name (a `watch-miss`), or a seat matched only by fallback where one is reported: the wake lists each with its fix.
  When the daemon can identify the pane by the same case-insensitive tab label, terminal title, and pi session name rules, with exactly one match, the fix is `herdr agent rename <pane> <name>`.
  Otherwise the fix asks the lead to find the pane and either rename it or update the watch list with `fleet-monitor-policy watch`.
  This pane identification only suggests the rename, and it never adds the pane to a watch list, so the fallback stays limited to lead lookup.
- A lead not found at all cannot be asked, so it stays on the operator card path above.
- Every value in these lines comes from herdr and passes through the wake's `one_line` renderer.
- Fixed names end the instruction: the next tick finds the names and the lines are no longer written.

### Self-Coordinating Lead

Traces To: R-FLEET-030, R-FLEET-031, R-FLEET-051

A lead's policy entry gains `leads[].coordinator_inbox` (string, optional, no default): the absolute path of a coordinator's inbox, which the schema checks is absolute.
It also gains `leads[].coordinator` (string, optional, no default): the coordinator's agent name, matching `[a-z][a-z0-9_-]{0,31}` like the other names.
The policy schema requires `coordinator` and `coordinator_inbox` together, or neither, with a validation error naming both keys; an inbox alone no longer supports silent escalation.
A lead entry without it has no coordinator, as on a single-fleet host, and nothing is inferred from which fleets or agents happen to be running.

A lead with no coordinator takes these on for its own fleet:

- the coordinator's small calls: a change to a pool's target up to `coordinator.budget.small_adjustment_max_percent` (default 2, the key's definition in the coordinator section), applied to pool targets only;
- reading the timed budget pace and backend check results from the same state-path result files the coordinator would read, with `fleet-monitor-policy` and the meter reader as its tools.

Allowances, reserves, reset-eve windows, grants, larger changes, money, and hard caps are not the lead's to change; a grant goes to the coordinator, and the rest go to the operator.
The outcome checks in this section stay in the daemon, and on the lead ladder the coordinator rung is skipped for such a lead.

### Local Seats in Policy

Traces To: R-FLEET-052

The policy gains `seats.local`, a list (default empty) of entries, each a mapping with:

- `backend`: string, required; the `name` of a backend in the registry, which `fleet-monitor-policy set` refuses when the registry has no such backend;
- `kind`: string; an agent kind from the agent-kinds data;
- `model`: string; the model a seat of that kind runs;
- `name_pattern`: string; a shell-style pattern matched against the seat's herdr name.

Each entry names either `name_pattern`, or both `kind` and `model`; an entry with any other combination is invalid.
The daemon derives a seat's backend on every tick by taking the first entry that matches the seat in list order, matching `kind` and `model` against the live herdr listing and the kind data's model report, and `name_pattern` against the herdr name.
When the model of a seat cannot be read, only a `name_pattern` entry can match it.
A seat that matches no entry counts as cloud, and nothing about the match is stored in fleet state or on the board (R-FLEET-019).
Matching by `kind` and `model` works only once a kind reports its model, so until then `name_pattern` is the usable form.

Entries are edited only through `fleet-monitor-policy`, because setting one key at a time fails whole-entry validation:

- `fleet-monitor-policy local list` prints the entries with their indexes.
- `fleet-monitor-policy local add --backend <name> (--name-pattern <glob> | --kind <kind> --model <model>)` validates the whole entry, including that the backend exists in the registry, and appends it.
- `fleet-monitor-policy local remove <index>` removes the entry at that index.

`local add` and `local remove` take the same lock and validation as `set`, and the daemon picks them up at its next hot reload.

### Backend Registry

Traces To: R-FLEET-052, R-FLEET-053

The backend registry is a YAML file at the path in `backends.registry` (string, default `~/.config/fleet-monitor/<fleet>/backends.yaml`), read live by the daemon and by `fleet-monitor-policy`, and written by hand or by the one validating writer command `fleet-monitor-policy backends` (`show`, `check`, `set`) under the shared lock.
It is configuration like the policy and holds no fleet state.
The real file is private configuration, because it names private hosts and endpoints.
The public repository carries only the schema, `skills/agent-fleet/references/backend-registry-schema.yaml`, and an example, `skills/agent-fleet/references/backend-registry-example.yaml`, which uses placeholder host names and example ruling numbers.

The file has one top-level key, `backends`, a list with one entry per backend and these keys:

- `name`: string, required, unique, matching `[a-z][a-z0-9_-]{0,31}`.
- `endpoint`: string, required; the base URL the backend serves requests on.
- `models`: list of strings, required, non-empty; the models it serves.
- `lanes`: integer, required, minimum 1; the concurrent requests it can serve in total.
- `status`: string, required; one of `available`, `reserved`, `away`, or `suspect`.
- `load`: mapping, optional; how to read live load, and absent when the backend offers no status endpoint:
  - `kind`: string, required; `prometheus` for a Prometheus-style `/metrics` endpoint such as llama.cpp serves, or `ollama_ps` for Ollama's `/api/ps`.
  - `path`: string, required; the path appended to `endpoint`, for example `/metrics` or `/api/ps`.
  - `metric`: string; required for `prometheus`, the gauge whose value is the number of requests in flight.
- `lane_limits`: list, optional; each entry a mapping with:
  - `holder`: string, required; a fleet name or host name that shares the backend.
  - `lanes`: integer, required, minimum 0; the holder's limit.
  - `ruling`: string, required; the operator ruling behind the limit, as `<log-id>:<number>`.

The schema also fixes that `lane_limits` holders are unique within a backend and that the sum of limits is not required to equal `lanes`, since limits are visibility only.
`backends.holders` (list of strings, default the fleet name) names the holders this fleet counts as, and this fleet's limit on a backend is the entry whose `holder` is the first of those names that has one.
`backends.timeout_seconds` (integer, minimum 1, default 3) bounds each live load read.

### Visibility Without Enforcement

Traces To: R-FLEET-054

The daemon never leases, locks, or refuses a dispatch or a notional seat by backend capacity.
Backend use is read from the backend's own load reading and from seats by herdr state, never from seat processes, since an idle local seat holds a process but no lane.
The daemon compares this fleet's `working` seats on a backend, the seats matched by `seats.local`, with this fleet's lane limit, and marks the backend `OVER LIMIT` in the wake when the working count is greater than the limit.
Capacity shares between fleets are operator rulings recorded in the registry's `ruling` fields, and a lead that needs more than its limit opens a decision-log card to ask.

### Backend Section in Review Wakes

Traces To: R-FLEET-055

A `backlog-review` or `running-review` wake carries a `Backends:` section after the board-blocked items and before the running-review and hourly-duties markers.
The section has one line per backend that has a `seats.local` entry in this fleet's policy, in registry order:

The heading line is `Backends:`, and each backend line, indented two spaces, has the form `<name>: status <status>, load <n> of <lanes>, seats <total> (<working> working), limit <n>`.
It reads `load unknown` in place of the load phrase when no reading is available, `no limit` in place of the limit phrase when the registry has none for this fleet, and ends with `OVER LIMIT` when the working count is greater than the limit.

The live load is read once per wake, within `backends.timeout_seconds`, with these rules:

- `prometheus`: GET `endpoint` plus `path` and take the numeric value of the sample named `load.metric`.
- `ollama_ps`: GET `endpoint` plus `path` and count the entries in its `models` list.
- Any timeout, connection failure, non-success response, unparsable body, or missing `load` mapping produces `load unknown`, and the wake still goes out.

The wake records only the line and never the endpoint, so the backend's address does not enter the board, the event log, or the inbox.
A backend registry that cannot be read is a degraded state under R-FLEET-041's rules, and the wake carries the warning `degraded: fleet-monitor: backend registry unreadable` in place of the section.

### Budget Allowance Policy

Traces To: R-FLEET-056, R-FLEET-057, R-FLEET-058, R-FLEET-059, R-FLEET-098, R-FLEET-099

The policy gains `budget`, an optional mapping, holding the shared budget settings and the pools.
Its keys are:

- `over_pace_percent`: integer, minimum 0, default 5; the points above the mark at which a pool counts as flagged over pace for the gate, the same value the pace check uses.
- `quiet_hours`: mapping, optional, with `start` and `end` as local `HH:MM` strings; an overnight or quiet-hours window in which no notional work opens without a grant.
- `pools`: list; each entry a mapping with:
  - `name`: string, required, unique, matching `[a-z][a-z0-9_-]{0,31}`; the pool's name.
  - `money`: boolean, default false; true for a money pool such as paid extra usage or API credit.
  - `meter`: mapping, required:
    - `command`: list of strings, required; argv, run without a shell, that prints the pool's usage as YAML.
    - `timeout_seconds`: integer, minimum 1, default 10.
    - `max_age_seconds`: integer, minimum 1, default 1800; the age past which a recorded reading is stale.
  - `allowance`: mapping, optional; the operator's setting, and a pool without it opens no notional work except under a grant:
    - `reserve_percent`: integer, 0 to 100, default 15.
    - `reset_eve_hours`: integer, minimum 0, default 0; zero turns the reset-eve window off.
    - `cheap_models`: list of mappings with `model` (string) and `effort` (string, optional); required and non-empty when an allowance is present.
    - `burn_check_minutes`: integer, minimum 1, default 15.
  - `fleet_override`: mapping, optional; the same keys as `allowance`, each present key lowering the allowance for this fleet.

`fleet-monitor-policy set` refuses a `fleet_override` that raises the allowance: a `reserve_percent` or `burn_check_minutes` below the allowance's, a `reset_eve_hours` above it, or a `cheap_models` entry the allowance does not list.
The effective allowance is each key's more restrictive value, and a fleet override on a pool with no allowance is invalid.
Only the operator changes `allowance` keys; the coordinator, a self-coordinating lead, and the lead's small calls never do (R-FLEET-051).

A grant is an entry of `budget.grants`, a list in the policy, and never a decision-log card.
Each entry is a mapping with:

- `id`: string; `<pool>-<granted_at as YYYYMMDDTHHMMSSZ>`, assigned by the grant command, which the event log's `GRANT-START` line cites.
- `pool`: string; the name of a pool in `budget.pools`.
- `amount`: integer, 1 to 100; the percentage points of the pool the grant opens above its baseline.
- `until`: UTC timestamp, `YYYY-MM-DDTHH:MM:SSZ`; the expiry, after which the grant is ignored.
- `models`: list of strings, optional; models that replace the pool's `cheap_models` for this grant.
- `granted_by`: mapping with `role`, `coordinator` or `operator`, `name`, the coordinator's name or `operator`, and `pane`, the caller's `HERDR_PANE_ID` or `outside herdr`.
- `granted_at`: UTC timestamp.

`fleet-monitor-policy grant add POOL AMOUNT --until TIME [--models LIST]` appends one entry, `grant list` prints the entries with their `id` and whether each is expired, and `grant remove ID` deletes one.
`TIME` is a timestamp of the forms of [Timestamps](cli-tolerance.md#timestamps) or a duration from now, a whole number followed by `m`, `h`, or `d`, and is stored as a UTC timestamp; `LIST` is comma-separated.
`grant add` refuses an unknown pool, an `AMOUNT` outside 1 to 100, and an `--until` that is not in the future.
`grant list` is open to every caller, and `grant add` and `grant remove` follow the guard below.
`fleet-monitor-policy set` refuses a key under `budget.grants`, so the grant command is the only writer of a grant.
Each `grant add` and `grant remove` appends one line to the fleet event log through the event log writer: `GRANT-ADD <id> <pool> <amount> <until> by <name>` or `GRANT-REMOVE <id> by <name>`.

The guard decides who may run `grant add` and `grant remove`, in this order, and money stays the operator's, so a pool with `money: true` skips step 3 and refuses every pane caller:

1. A caller whose `HERDR_PANE_ID` is unset or empty is outside herdr, which is the operator, and is allowed.
2. The coordinator's name is `coordinator.name` of the policy, else the one name that every lead's `coordinator` entry shares; with none or several names no pane caller is allowed.
3. The coordinator's seat is read live, as `herdr agent get <name>` reports its pane; a caller whose `HERDR_PANE_ID` equals that pane is allowed.
   When herdr cannot be reached or the name is not a live seat, the guard cannot confirm the seat and refuses.
4. Any other caller is refused with exit code `1` and the message `budget decisions belong to the coordinator (<name>)`, where `<name>` is the coordinator's name, or `the operator` when there is none.

The guard is a protection against mistakes and overreach and not a security boundary: every caller runs as the same Unix user, and a caller can set `HERDR_PANE_ID` to anything.
It is the same kind of check as the `HERDR_ENV` guard of the safe-send gate.

When the gate denies a seat for lack of a grant, its output also carries `grant_command`, the exact command with the pool filled in and `<AMOUNT>` and `<TIME>` for the lead to fill with what it asks for.
The lead sends the coordinator the seat, pool, reason, and command under [Safe-Send Integration](#safe-send-integration), and opens no decision card.
The coordinator decides, and when the existing rules send the decision to the operator, such as money, the coordinator forwards the request to its `operator_inbox` and the operator runs the command outside herdr.
A lead with no coordinator inbox sends nothing and takes the operator rung of its escalation ladder.

### Meter Reader

Traces To: R-FLEET-059

One meter reader, `skills/agent-fleet/scripts/meter_reader.py` (called `meter-read` here), is shared by the gate, the budget pace check, and a self-coordinating lead.
It is Python with the standard library only, like the other fleet tools, and its logic lives in a package with the `_lib` suffix.

`meter-read --fleet <name> <pool>` reads the pool's `budget.pools[]` entry and runs its `meter.command` as an argv list, with no shell, killing the command and everything it started after `meter.timeout_seconds`.
The command prints YAML with these keys:

- `used_percent`: number, 0 to 100; usage in the window.
- `window_start`: UTC timestamp.
- `resets_at`: UTC timestamp, later than `window_start`.

The reader records each reading as one line in the fleet event log, through the event log writer and without a new state file (R-FLEET-037): `METER <pool> <read_at> ok used=<used_percent> start=<window_start> resets=<resets_at>`, or `METER <pool> <read_at> unreadable: <error>` with a single-line error text.
`read_at` is the reader's own UTC timestamp, read from the clock before the line is written.
The reader writes a `METER` line only when the gate makes a decision for that pool or when the reading differs from the pool's last `METER` line, and not on every tick, so the log is not flooded.
It exits 0 for `ok`, 3 for `unreadable`, and 1 for a bad fleet, pool, or policy.

A reading is unreadable when the command exits non-zero, times out, prints invalid YAML, omits a key, or reports a value out of range.
The most recent `METER` line for the pool older than the pool's `meter.max_age_seconds` is stale and is treated as unreadable, and so is a pool with no `METER` line, such as after a rotation.
The gate and a self-coordinating lead run `meter-read` at decision time, so they do not act on an old line; the `METER` lines are an audit trail and not a cache, and the budget pace check and an external budget ledger can read the same lines later.

The mark is the straight line from `window_start` to `resets_at`: `mark = 100 * (now - window_start) / (resets_at - window_start)`, limited to 0 through 100.
The budget pace check and the gate both take the mark from one shared function, and neither projects from a rate over a short interval, since meters move in whole-percent steps.

### Notional Work Gate

Traces To: R-FLEET-046, R-FLEET-056, R-FLEET-057, R-FLEET-058, R-FLEET-100

Before a lead opens a notional seat, it asks the gate, `fleet-monitor-policy notional-gate <seat-name> --kind <kind> --model <model> --effort <effort> [--pool <pool>]`, which prints YAML with `allowed` (boolean) and `reason`, and exits 0 when allowed and 3 when not.
The gate decides in this order, and the first rule that ends in a decision ends the gate:

The lead declares the seat's facts at gate time, and the gate reads them from nothing else: not from kind data and not from herdr, and the kinds schema does not change.
The lead SHALL open the seat with exactly the facts it declared.

1. A seat that `seats.local` marks as local is allowed, matched by the declared `kind` and `model` or by the seat name against `name_pattern`.
   Its backend's lane limit is visibility only, so the gate does not check it.
2. A seat that matches no local entry is cloud and must name `--pool`, a pool that exists in `budget.pools`; a seat with no pool, or with an unknown pool, is denied.
3. Look for an unexpired grant on the pool in `budget.grants`, the first in list order.
   A grant replaces the reserve, pace gate, and reset-eve limits and nothing else, so the cheap-model list, the grant's own line, and the burn check in rules 5 through 8 still apply to a grant's pool.
4. Without a grant, a pool with `money: true` is denied, a pool with no effective allowance is denied, and a time inside `budget.quiet_hours` is denied.
   This is how a money pool or a quiet-hours burst runs only under a grant (R-FLEET-058).
5. Run `meter-read`.
   Without a grant, an unreadable or stale reading is denied.
   With a grant, an unreadable reading means no baseline can be recorded, so the grant cannot start and no notional work runs on the pool until a reading succeeds.
6. A seat whose declared model and effort are not in the pool's `cheap_models` is denied; when a grant names models, the grant's models replace that list.
7. Compute the mark and the line:
   - With a grant, the line is the grant's baseline plus its amount, where the baseline is the `used` value in the pool's `GRANT-START` entry, and the gate denies at or past the line.
     The first time a grant is used, the gate writes `GRANT-START <pool> <grant id> <read_at> used=<used_percent>` to the event log.
   - Without a grant, the reserve points are `reserve_percent / 100 * (100 - used_percent)`.
     If `used_percent` exceeds the mark by more than `budget.over_pace_percent`, the pool is flagged over pace and the gate denies.
     Inside the reset-eve window, meaning `resets_at - now` is no more than `reset_eve_hours`, the line is `100 - reserve_percent`, the reserve being `reserve_percent` points of the pool's whole capacity because a reserve of what remains would never bind.
     Otherwise the line is `mark - reserve_points`.
   - The gate denies at or past the line, and never keys on the hard cap, because closing seats at the cap overshoots it.
8. The burn check limits how many notional seats run on the pool.
   The seats running are counted from the board and not from the log: they are the in-progress tasks tagged `notional` and `budget:<pool>`, since notional work is labeled on the board.
   An in-progress `notional` task with no `budget:<pool>` tag, on a non-local or unknown seat, counts as running on every pool, so a missing tag can only block.
   A task whose tags are malformed (Board Tag Handling) counts the same way.
   When none runs, one is allowed.
   A board task maps to a seat by its assignee name, and a notional task with no assignee, or with an assignee that matches no local entry, counts as non-local.
   When the gate allows a cloud seat, it writes `NOTIONAL-START <pool> <seat-name> <kind> <model> <effort> <read_at> used=<used_percent>` to the event log, recording the declared facts, and the log supplies only start times, usage, and those facts.
   The check starts at the earliest `NOTIONAL-START` among the seats of the running tasks, and it resets when no task runs or when the pool's `resets_at` changes from the one in that entry's reading.
   After `burn_check_minutes`, the burn is the rise in `used_percent` since the check's start divided by the seats that ran, with a rise of zero taken as one whole-percent step.
   Another seat is allowed only when `used_percent + burn * (seats running + 1)` stays below the line from rule 7, which projects one more check period of burn; otherwise the gate denies.
   A running task with no `NOTIONAL-START` line, such as after a rotation, means the burn check has not passed for that pool, so the gate allows no further seat there until that task ends.
   A grant whose `GRANT-START` line has rotated out of the log is treated as fully spent: no notional work runs under it, and it is never given a new baseline.

A denial by rule 4 carries the `grant_command` of [Budget Allowance Policy](#budget-allowance-policy).

The gate runs at each wake, and a running notional seat is also stopped by the lead when a later reading denies it.
The lead keeps notional work labeled and yields it to directed work at once, as R-FLEET-046 requires.

### Budget Records and Watch

Traces To: R-FLEET-101 through R-FLEET-117

The budget record store, the pool window and day lines, the step-aware projections, the five-minute watch, the cost hints, and the changes they make to the Notional Work Gate are specified in [Fleet Budget](fleet-budget.md).
Where that document and the Budget Allowance Policy, Meter Reader, or Notional Work Gate sections above disagree, it is the newer design.

### Resolved Design Decisions

Traces To: R-FLEET-019, R-FLEET-030, R-FLEET-044, R-FLEET-045, R-FLEET-046, R-FLEET-047, R-FLEET-048, R-FLEET-049, R-FLEET-050, R-FLEET-051, R-FLEET-052, R-FLEET-053, R-FLEET-054, R-FLEET-055, R-FLEET-056, R-FLEET-057, R-FLEET-058, R-FLEET-059

Each decision below records the operator's answer from the review that settled it, and names where the sections above carry it.

- An empty board obliges action: idleness is not allowed, so a wake ends with a refill, labeled notional work, or a `blocked: need direction` card (Rule and Single Home).
  Notional work is allowed only when it is cheap to review and discard and does not tax budget, so cloud-backed seats run directed work only unless an allowance or grant opens them (Notional Work Gate).
- Outcome checks and an escalation ladder: the daemon checks every review wake for a visible outcome within a window of 10 minutes by default, and a miss climbs lead, coordinator, then operator (Outcome Checks and Escalation Ladder).
- Seat inference comes from policy, over several backends: local inference comes from several backends, not one, such as two separate servers that each serve local models, and a backend may serve other models too.
  Each backend has its own limits, such as the concurrent requests or threads it can serve, and the fleet policy and registry take those limits into account.
  Several fleets on one host may share a backend, so each lead sees the backend's live load, which includes the other fleets' use, and it is the lead's duty to stay within its share (Local Seats in Policy, Backend Registry, Visibility Without Enforcement).
- Leads see the backends and decide: the fleet gives visibility and no checkout mechanism, and the daemon never leases, locks, or refuses a dispatch by backend capacity.
  Leads read what each backend offers and how it is shared, track which of their seats use which backend, and decide for themselves how to stay within the shares (Visibility Without Enforcement, Backend Section in Review Wakes).
- A backend registry, lane limits, and a backend section in wakes: lane limits exist for a backend shared by several hosts that run different fleets, and they are visibility and not enforcement (Backend Registry).
- The rule binds leads and the coordinator, worded once: workers are not bound, since a worker that finishes reports done and waits and keeping workers fed stays the lead's duty under R-FLEET-010.
  The short form of the rule that the prompts carry reads "No idleness (agent-fleet skill rule): refill the board from directed sources, queue labeled notional work on local seats or within a cloud allowance, or record a blocked card and escalate, in this wake." (Rule and Single Home).
- Operator budgets let cloud seats run notional work: an allowance on each budget pool, with a reserve, a pace gate, a reset-eve window, cheap models, and a burn check, widened by a grant and only lowered by a fleet override (Budget Allowance Policy, Notional Work Gate).
  Money pools, a pool whose meter cannot be read or reads stale, and an overnight burst with no one watching run only under a grant.
  Meters move in whole-percent steps, so pace decisions use the window's straight-line mark and not the hourly rate (Meter Reader).
- With no coordinator, the lead coordinates itself: nothing is inferred from what is running, the lead takes the coordinator's small calls for its own fleet, and the daemon's outcome checks stay independent of the lead, so it never judges its own misses (Self-Coordinating Lead, Outcome Checks).
  A coordinator's misses end with the operator, since no one sits above it (Escalation Ladder).

The operator settled these conflicts with the earlier requirements and specification before the promotion:

- Fleet state needs no widening of R-FLEET-019: the backend registry is configuration like the policy, a seat's backend is derived live by matching its kind and model against the policy, and the ladder's miss count is read back from the fleet event log, where the daemon records each review wake and its outcome.
- For `running-review`, work already in motion counts as an outcome, so a miss means nothing is moving and the lead did nothing.
- A lead never invents work, which R-FLEET-045 states beside the no-idle requirement.
- The pace gate and the pace check use one straight-line mark.
  The hourly check keeps flagging pools, and the gate, read at each wake, stops notional work at the day mark minus the reserve and as soon as the pool is flagged over pace.
- The 2 percent small-adjustment rule covers pool targets only.
  Allowances, reserves, and reset-eve windows are operator settings that neither a coordinator nor a self-coordinating lead changes, and a fleet override may only lower them; a grant is made only by the coordinator or the operator.
- A grant lives in the policy and not in the decision log, because the operator ruled the decision log is not the place for budget tracking; it records who made it instead of citing a ruling.
- R-FLEET-030 gains a clause: with no coordinator configured, the lead takes its small calls for its own fleet and reads the timed check results.
- `fleet-monitor-policy` is the short name for `fleet_monitor_policy.py`, so the tool name is not a conflict.
- One small meter reader lives inside the skill: each budget pool in the policy names the command that prints its usage, the reader runs it within a timeout and records the reading with a timestamp, and the gate, the pace check, and a self-coordinating lead share it.
  A failed command, or a reading older than a configured age, counts as unreadable, meaning no notional work on that pool, and the external budget ledger MAY read the same output later (Meter Reader).

## Board and State Writes

Traces To: R-FLEET-020, R-FLEET-066

The board and the daemon's `state.yaml` are written only through the repository's YAML writer, the in-repository `yaml_lite` dump: the writer dumps to a temporary file beside the target, parses the temporary file back and checks it equals what it dumped, writes the same parsed-back text as the last good copy, and only then renames the temporary file into place, so the last good copy always holds the newest board known to parse and a crash at any step leaves the target or the last good copy parsable.
The last good copy is never written beside the file, because these files often live in a git repository.
It is `$XDG_STATE_HOME/agent-tool-good/<path hash>-<name>`, `~/.local/state` when the variable is unset or empty, where `<path hash>` is the first 12 hex digits of the SHA-256 of the file's resolved path and `<name>` is the file name, so the todos tool, the fleet code, and the daemon find the same copy from the path alone.
Upgrade: older tools kept the last good copy beside the file as `<name>.good`.
A read that finds no copy in the state directory falls back to that legacy `<name>.good`, and the next good write writes the copy in the state directory and deletes the legacy one, so an upgrade loses no good copy and leaves no stray file behind.
Changed: the todos tool is the board's writer and is bound by the same rule, so every board write, from the todos tool or from fleet code, goes through the one shared writer with these steps: temporary file, parse back, rename, and keep the last good copy.
The daemon's state writes go through the daemon's writer with the same steps.
No fleet code writes either file any other way.

A board that fails to parse raises one operator card per episode, keyed `board-unparsable:<lead>`, and ends the episode with a recovery note when the board parses again.
While it does not parse, the daemon keeps using the last good copy, kept in the state directory above, and every wake it writes carries the warning `degraded: board unparsable, using last good copy`.
When there is no last good copy, the lead's tick is logged as a skip with the reason `board-unparsable`, and the card is still raised, so a bad board is never silently skipped.

## Daemon Liveness

Traces To: R-FLEET-060, R-FLEET-061

### Heartbeat

The daemon records `heartbeat` (UTC timestamp) in its existing `state.yaml` at the end of every completed tick, with the other cadence timestamps and no new file (R-FLEET-019).
Changed: beside it the daemon records `next_tick_due` (UTC timestamp), the heartbeat plus the sleep it is about to take, which is `tick_seconds` or the current herdr backoff.
The heartbeat's stale threshold is that planned sleep plus one `tick_seconds` of margin, with the sleep counted as at least `tick_seconds` and at most 3600 seconds, the backoff's own cap, so a hung daemon cannot hide behind a far `next_tick_due`.
Without `next_tick_due` the threshold is two tick intervals, as before.
Every check below that calls a heartbeat stale uses this threshold, so a daemon sleeping through a herdr backoff raises `herdr-unreachable` and never `daemon-stale` beside it.
Changed: the heartbeat means the daemon is alive and ticking, so a tick that completes with a skip, such as herdr unreachable or a deferral, still writes it, and only a tick that stops mid-run or crashes does not.
Otherwise an unreachable herdr would open a `daemon-stale` alert beside the `herdr-unreachable` one.

`fleet-monitor status --fleet <name>` reads `state.yaml` and the policy's `tick_seconds` and prints YAML with `heartbeat`, `age_seconds`, `tick_seconds`, and `stale` (boolean).
It exits 0 when the heartbeat is no older than the stale threshold, 3 when it is older, absent, or unreadable, which count as stale, and 1 on a malformed fleet name or a bad policy.
At the start of each tick, before it writes the new heartbeat, the daemon compares the previous heartbeat with the clock, and an age over the stale threshold puts the warning `heartbeat-stale: <age_seconds>` in that tick's `wake_log.yaml` entry and in any wake the tick writes.
The wake lists it under `Warnings:`, so a daemon that resumes after a silent gap says so in its first wake.

### Outside Watchdog

The watchdog is `skills/agent-fleet/scripts/fleet_monitor_watchdog.py` (called `fleet-monitor-watchdog`), run by the platform scheduler and not by the daemon, with one scheduled job per fleet:

- Linux: a systemd user template service and timer, `fleet-monitor-watchdog@<fleet>.service` and `.timer`, running every 5 minutes.
- macOS: operator-installed launchd user agents for the daemon, watchdog (300 seconds), coordinator hygiene (hourly), and seat watch (every 30 minutes), as required by R-FLEET-122.
- Windows, where the fleet is supported: a Task Scheduler task repeating every 5 minutes.

The fleet setup installs the job beside the daemon's unit and, like that unit, does not start or enable it without the operator's choice.

Each run reads `state.yaml` and `tick_seconds` read-only and asks the platform whether the daemon is enabled or active (`systemctl --user is-enabled` and `is-active` on Linux, `schtasks` on Windows).
On macOS, `launchctl print gui/<uid>/fleet-monitor.<fleet>` is a bounded read-only query: a recognized running job is loaded and running, a recognized waiting/stopped job is loaded and down, a missing job is heartbeat-only with an explicit note, and an unreadable or unfamiliar answer is unknown and never down (R-FLEET-123).
The launchd daemon template uses `--launchd`, `KeepAlive.SuccessfulExit=false`, and `ThrottleInterval=30`: only errors that normally exit 78 become exit 0 in this mode, after logging the cause; status codes, other failures, instance locking, and signal handling stay unchanged.
Templates invoke Python directly through `/usr/bin/env`, declare PATH including both Homebrew locations, and put stdout/stderr under the fleet state directory; distinct placeholders are rendered from shell HOME, fleet, and XDG values and checked with `plutil -lint` before loading, never expanded by launchd.
All jobs run at load; the watchdog also runs every 300 seconds, hygiene at minute 0, and seat watch at minutes 0 and 30 with its existing 30-minute lease; missed calendar firings coalesce on wake, and scheduled jobs never use KeepAlive.
[Daemon setup](../../skills/agent-fleet/references/fleet-monitor-setup.md#macos-user-agents) owns manual bootstrap, optional login loading, environment matching, status, logs, and stop instructions.
A Mac test confirmed job PATH resolution, launchctl exit 113 and the `state =` parse, the BSD sed and plutil render loop, and the start, stop, kill, exit 78, and watchdog lifecycle.
Other launchd operation stays unverified, and a `state = xpcproxy` answer stays unknown.
A fleet counts as stale when either holds:

- the heartbeat is older than the stale threshold, absent, or unreadable;
- the daemon is enabled but not running.

Changed: the watchdog raises an alert file and not a decision-log card, in the form of a coordinator alert, in the fleet's operator inbox, the policy key `operator_inbox` (string, optional, an absolute path; a coordinator instance's `coordinator.operator_inbox` serves when the top-level key is absent).
When the policy has neither, the fallback is the first lead's decision log in policy order, as a card keyed as below, run the way the daemon runs the decision-log CLI for `stuck-input`.

On the first stale run of an episode, the watchdog writes one alert file keyed `daemon-stale:<fleet>`, whose body names the fleet, the heartbeat age, and the platform state, with a recommendation to inspect and restart the daemon.
The open alert file is the episode record, so there is no extra state file: the watchdog opens an alert only when no open file for that key exists, and an open file is one whose name starts with the key and does not end in `.closed`.
When a later run finds the heartbeat fresh and the daemon running, the episode ends: the watchdog appends the line `RECOVERED <stamp>` to the alert file, renames it to end in `.closed`, writes `RECOVERED fleet-monitor: heartbeat` to the event log, and sends one recovered notification.
In the fallback case the same happens to the card, closed with the card's `close` command.
Changed: the watchdog also raises an alert when the fleet's daemon is running or enabled and the herdr server is unreachable for one outcome window, shown by the daemon's own herdr calls failing, with the `herdr-unreachable` skip in its `wake_log.yaml` entries.
Changed: a fresh heartbeat also counts as a running daemon here, so a daemon run outside systemd, or a scheduler query that cannot answer, such as one with no user bus, never suppresses this alert.
The alert is keyed `herdr-unreachable:<fleet>`, one per episode, in the same form and place as the stale-heartbeat alert, and the watchdog appends the recovery line and closes it the same way when the daemon's herdr calls succeed again.
Herdr running outside its service unit, or with a unit that is stopped, failed, or not enabled, is a valid setup and is never carded; the unit's state is shown as information in `fleet-monitor status` only.
The watchdog never restarts, stops, starts, or signals the daemon or herdr.
It exits 0 when healthy, 3 when any alert is open, including `herdr-unreachable`, and 1 on a bad fleet name or policy.

## Board Tag Handling

Traces To: R-FLEET-062

Tags on a board task are a list of strings.
One reader helper in the agent-fleet library, `tags_of(task)`, returns the task's tags and a malformed flag, and every fleet reader of tags uses it: the pool count, the notional-work checks, and the notional gate.
A task's tags are malformed when the value is present and is not a list, or when any item is not a string.
A `tags` value of null means the task has no tags, in the fleet library and in the task-management tool alike, so adding a tag onto it writes a list.

For a malformed task:

- the lead's wake carries the warning `malformed-tags: <task id>` when the task is open, and a done or cancelled task is ignored, since it cannot feed the pool or the gate;
- the task does not count as tagged `pool`, so it is not counted against `evergreen.min_units`;
- in the notional gate's running-seat count, an in-progress task with malformed tags on a non-local seat, or with no seat, counts as notional on every pool, so malformed tags can only block.

The task-management tool refuses to write a `tags` value that is not a list of strings and exits with an `Error:` line, so a malformed value reaches the board only through a hand edit.

## Desktop Notifications

Traces To: R-FLEET-063

### Triggers

Changed: the daemon and the outside watchdog send one desktop notification whenever they raise any operator card or alert, once per episode and never per tick, so a new type of card or alert is covered by default.
The current types, as examples, are:

- the escalation ladder's operator rung for a lead;
- a hung or missing lead episode, including `ambiguous-lead`;
- a `stuck-input` card;
- the coordinator ladder's operator alert;
- the outside watchdog's stale-heartbeat, daemon-down, and herdr-unreachable alerts.

The end of a missing-lead episode and the end of a watchdog episode each send one `recovered` notification.
The card stays the record of truth, and a notification only points to it.

Changed: the notifier's result is recorded for each card or alert as an event-log line, where `<key>` is the key of the card or alert, `NOTIFY <key> sent`, `NOTIFY <key> failed: <detail>`, or `NOTIFY <key> skipped: <reason>`, because the decision log has no command to annotate an existing card.
A failed notification is never treated as delivered, and a skipped one is not either.
`notify.quiet_hours` (mapping, optional, with `start` and `end` as local `HH:MM` strings) suppresses notifications, recorded as `skipped: quiet-hours`, except those for the daemon-down and herdr-unreachable alerts.

### Notifier Module

One notifier module in the agent-fleet library, used by the daemon and the watchdog, builds and runs the platform command:

- Linux, on KDE Plasma, GNOME, or Omarchy's Hyprland with mako, which all implement the freedesktop notification specification over the session D-Bus: `notify-send`, with `--urgency` from `notify.urgency` when set.
- macOS: `osascript` with a fixed script read by `on run argv`, and the title and body passed as separate arguments and never interpolated into the script.
- Windows under WSL, detected by `WSL_DISTRO_NAME` or `microsoft` in `/proc/sys/kernel/osrelease`, when no freedesktop server is reachable: a toast through WSL interop, `powershell.exe -NoProfile -NonInteractive -Command <fixed script>`, where the fixed script uses the built-in `Windows.UI.Notifications` toast API and decodes the title and body from UTF-8 base64 arguments, so untrusted text is never interpolated into PowerShell.
- Native Windows without WSL is out of scope, and so is a desktop with no freedesktop notification server outside WSL: no desktop notification, and `auto` quietly resolves to off.
  Under WSL, disabled interop or a missing `powershell.exe` also resolves `auto` to off, with the reason in the status output.

Every platform command runs as an argv list without a shell and is killed after a short timeout of 5 seconds.
The title names the fleet, and the body names the lead and the card's one-line reason and says where the card is, for example the fleet's decision log and the card's key.
Every value passes through the same `one_line` sanitizer as the wake and is capped at 200 characters for the title and 400 for the body.

### Policy and Environment

The policy gains `notify`, an optional mapping, with these keys:

- `desktop`: string, one of `auto`, `on`, or `off`, default `auto`.
  `off` sends nothing.
  `on` sends and treats a missing or failing notifier as a degraded state.
  `auto` sends when a notifier command exists and the session is reachable from the service, and otherwise resolves to off, with the reason shown in `fleet-monitor status`.
- `urgency`: string, optional, one of `low`, `normal`, or `critical`, used only by `notify-send`; absent means the notifier's default.

A systemd user service has no session bus by default, so the unit templates for the daemon and the watchdog set `Environment=DBUS_SESSION_BUS_ADDRESS=unix:path=%t/bus`, which is where the user manager's bus socket lives, and the daemon treats the session as reachable only when that socket exists.
A macOS launchd agent runs in the user's GUI session, so it needs no bus setup.

### Failure

Notifications are best-effort.
A missing or failing notifier never blocks or delays the card, and the card is written first.
The first failure in an episode writes one `DEGRADED notifier: <what>; <detail>` line to the event log through the event log writer, and the episode's end or the next success writes `RECOVERED notifier: <what>`, with no line per attempt (R-FLEET-041).
`fleet-monitor status` shows the resolved mode, `auto` resolving to off with its reason, and any active notifier degraded state.

## Failure Modes and Mechanisms

Traces To: R-FLEET-001, R-FLEET-005, R-FLEET-009, R-FLEET-010, R-FLEET-015, R-FLEET-016, R-FLEET-019, R-FLEET-021, R-FLEET-028, R-FLEET-031, R-FLEET-033, R-FLEET-034, R-FLEET-035, R-FLEET-037

This list maps failure classes to the mechanisms that prevent them:

- Send collides with operator typing: safe-send visible-screen busy check, fail closed, and path-aware line handling.
- Prompt sent but never submitted: submitted-only rule; the wrapper's three submitting tiers (`prompt`, `prompt --tui <kind>`, `prompt --raw-fallback`) for wrapper delivery.
- A TUI profile falls behind the agent's screen, such as a new status bar, and every send is refused: the refusal reads `unrecognized_chrome`, and the sender moves to tier 2, then tier 3, which still refuses on typed text or busy signs; the profile is fixed afterwards.
- Herdr loses detection of an agent and tiers 1 and 2 refuse: tier 3 by exact pane ID, which still reads the screen for busy and dialog signs.
- A raw fallback types into a busy pane: tier 3 needs the opt-in, accepts only profile and detection refusals, refuses identified typed text, a working or blocked state, and visible busy signs, and reports the tier and reason.
- Report floods a pane or gets lost: content placement and notification tracking in [Safe-Send Integration](#safe-send-integration).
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
- Stuck wake messages after a daemon crash: role-based sweep of `fleet-monitor` messages at startup and before each wake.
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
An unverified input box defers delivery under [Safe-Send Integration](#safe-send-integration); saving a long message never counts as notifying its recipient.

The gate enforces per-send hygiene but cannot stop an agent that shells out to raw herdr.
The lead's kickoff runs the audit defined in [Documented Direct-Herdr Last Resort](#documented-direct-herdr-last-resort), retaining legitimate exceptions visibly and flagging unexplained calls.

## Traceability

Each section above traces to its requirements.
Every requirement from R-FLEET-001 through R-FLEET-076 is covered by at least one specification section.

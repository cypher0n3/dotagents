# Agent Fleet Coordination

## Overview

This specification describes the autonomous agent fleet system, in which a supervisor (captain) coordinates multiple worker agents in herdr panes through file-based coordination.
The [Armada](armada.md) specification defines the captain, quartermaster, and admiral roles and their optional hierarchy.
The system builds on `skills/herdr/scripts/herdr_send.py` for safe sends and `skills/task-management` for work tracking.
The `agent-fleet` skill covers fleet setup, the fleet-monitor daemon, the kickoff ritual, and the dispatch protocol.
The operator decision queue is kept with the standalone `decision-log` skill, which the [Decision Log](decision-log.md) specification defines; this specification depends on it without defining it.

Traces To: R-FLEET-001 through R-FLEET-125 in [Agent Fleet Coordination Requirements](agent-fleet-requirements.md)

## Directory Layout

Traces To: R-FLEET-002, R-FLEET-003, R-FLEET-004, R-FLEET-006, R-FLEET-010, R-FLEET-011, R-FLEET-019, R-FLEET-028, R-FLEET-067, R-FLEET-068

A project work area uses the [Fleet Configuration and Agent File Layout](fleet-config.md) contract.

The canonical [agent and lane layout](fleet-config.md#agent-folders-and-lanes) defines all fleet folders and shared records.
Repository checkouts remain siblings under `repos/<name>/`; they are never nested inside another checkout.
A meta fleet is the exception, described in [Meta Repositories](meta-repos.md): its children are the submodules of the meta checkout, and their worktrees may sit in `<child>_worktrees/` folders inside it.

The layout has no `captain/evergreen-units.md` and no `captain/decision-queue.md`.
Evergreen pool units are board tasks tagged `pool` (`tags: [pool]`), because the task board is already the single work source and a second work list would duplicate it.
The operator decision queue is a decision log kept by the `decision-log` skill at `agents/_data/decisions.yaml`, as the [Decision Log storage rules](decision-log.md#storage) define.

Durable agent material lives in the work root's `agents/`, never in `/tmp`; configuration may be tracked under the repository's `agents/`.
Agents are launched with cwd set to their home directory so the runtime auto-loads that agent's AGENTS.md.
Briefs carry only current state plus task; doctrine lives in AGENTS.md files and skill references.

The system does NOT create or maintain `fleet.yaml`, `fleet.py`, roster files, or cached pane maps; a configuration-only fleet file that a meta repository tracks under its `agents/`, as [Tracked Fleet File](meta-repos.md#tracked-fleet-file) defines, is not one of them:

- Liveness comes from `herdr agent list` and `herdr agent get`, read live.
- Work comes from the task board (default `{root}/_data/todos.yaml`, so `agents/_data/todos.yaml`), managed by `skills/task-management`.
- Doctrine comes from AGENTS.md files and skill references.
- Repository inventory comes from the declared `repos/<name>/` checkouts, or from the meta repository's `.gitmodules` for a meta fleet (see Multi-Repo Fleets).
- Pane addressing comes from herdr session names and pane IDs.

The `AGENT_WORK_ROOT` environment variable specifies the project work root.
Tools resolve the work root in this order: `AGENT_WORK_ROOT` when set, since an explicit setting beats inference, otherwise the directory the fleet configuration discovery finds by walking up from cwd (which works from agent homes and from inside `repos/<name>/` checkouts), otherwise an error naming both.
With no fleet configuration anywhere, discovery finds the nearest directory holding `agents/`.
Nested work roots are not supported; the sibling-worktree rule prevents them.

## Fleet Configuration and Agent File Layout

Traces To: R-FLEET-003, R-FLEET-004, R-FLEET-006, R-FLEET-067, R-FLEET-068, R-FLEET-069, R-FLEET-070, R-FLEET-071, R-FLEET-072, R-FLEET-073, R-FLEET-076

The [Fleet Configuration and Agent File Layout](fleet-config.md) specification defines `fleet-config.yaml`, its schema, path resolution, discovery, precedence, the agents map, and refusal of removed configuration files.
This document's other sections use the default layout in their examples, and each place that names an agent home, an inbox, or the work root resolves it through that specification.

## Peers in Lanes

Traces To: R-PEER-005, R-PEER-006, R-PEER-007, R-PEER-011

[Agent Folders and Lanes](fleet-config.md#agent-folders-and-lanes) defines lane and peer names and homes.
[Lane Assignment and Claims](task-management.md#lane-assignment-and-claims) owns assignment, visibility, and locked claiming.

The send tool and native agent channels use individual agent names under [Safe-Send Integration](#safe-send-integration).
A lane address is a usage error that lists its agents; delivery never guesses a peer.
A peer's resolved inbox is its own `_inbox/` in its lane subfolder.
The file `from` header and the first line of a native message carry the sender's own agent name; the sender flag is `--from` on every channel.

Each peer has its own lowercase herdr name and pane; launch, rename, and relaunch use that name and its own session and folder.
Herdr names are per server, and a lane's peers stay on the fleet's one host.
Note sender names and per-sender urgent-note intervals count each peer separately.
`recorded_by.agent` is the sender's configured agent name, never an unknown name; [Decision Log](decision-log.md#storage) owns the log.
Each peer counts separately under its own backend for budget and [Backend Capacity](backend-capacity.md).
Hang watch tracks each herdr name separately: a stalled peer does not mark its lane's other peers stalled.
Wake reasons from peers are batched per dispatching captain as before, rather than creating extra wakes.
Idle and no-work checks count todos by lane; ready lane work with an idle peer is a missed dispatch for that peer, within existing backend limits.

### Turning an Agent Into a Lane

Traces To: R-PEER-015, R-PEER-016, R-PEER-017, R-PEER-018

`fleet_agents.py entry lane --from <agent> --lane <lane> [--peer <name>] [--add N] [--dry-run] [--fleet <name>]` turns one agent into a peer.
The peer name defaults to the agent's map key.

The command first builds the whole plan and runs every check, writing nothing:

1. Load the agents map and resolve `--from`.
   When `--from` is not in the map but the peer already sits in the lane folder with a matching `lane` key, the move is already done.
2. Refuse a lane or peer name that fails the name rule, a reserved peer name, a lane equal to any agent name, a peer name another entry already holds, and an existing peer folder while the old home still exists.
3. Ask herdr for live seats by the agent's name; refuse a seat that is not at its shell, and refuse when herdr cannot be read.
4. With a rename, refuse an open task whose status is `in_progress` and whose `claimed_by` is the agent; its captain releases the claim first, as [Lane Assignment and Claims](task-management.md#lane-assignment-and-claims) defines.
5. Apply the map change to a copy of the document and run the same validation `entry set` runs, including lane role and captain sharing.

The plan has these steps, in order; a step already in its end state is left out:

1. Rename `agents/<agent>/` to `agents/+<lane>/<peer>/`, creating the lane folder.
   One rename carries the agent's `AGENTS.md` and its default `_inbox/`, with unread files, `read/`, and `.gitignore`, so no file is copied or delivered again.
2. Write the map under its lock: rename the key, set `lane`, rename `captain` values that named the agent, and add each new peer as a copy of the converted entry.
   When this write fails, the folder is renamed back.
3. Move a configured inbox outside the home to the peer's resolved inbox, then complete each peer's home, inbox, `read/`, and `.gitignore`.
4. With a rename, rewrite the assignee and `claimed_by` of each open task and subtask on the board, under the board lock and through the checked writer of [Board and State Writes](#board-and-state-writes).
5. With a rename, move the agent's hang watch entry under each captain to the peer name through the policy tool's watch edit, which backs the list up first.
6. Append one event-log line per step.

New peers under `--add N` are named from the peer name without its trailing digits, followed by the lowest unused number from 1, so `builder` adds `builder1` and `builder2`.
The lane counts every entry whose `lane` names it, so a repeat with the same `--add` adds no one.

Output is a YAML mapping of `agent`, `lane`, `peer`, `dry_run`, and `steps`, the plan as one line per step; an empty `steps` list means there was nothing to do.
When `agents/+<lane>/AGENTS.md` is missing, a `Note:` on stderr names it as the place for shared lane instructions.
A failure after the map write leaves the steps before it done and names the failed step; running the command again finishes the rest.
Turning a lane back into one agent is not supported.

## Skill Structure

Traces To: R-FLEET-022, R-FLEET-023, R-FLEET-024

The skill under `skills/agent-fleet/` covers the complete fleet lifecycle.
The skill name `agent-fleet` describes its purpose: coordinating a fleet of autonomous agents.
The skill DEPENDS ON but does NOT duplicate `skills/herdr`, `skills/task-management`, and `skills/decision-log`.

The skill covers:

- Fleet and per-agent setup (work-area layout, agent homes with AGENTS.md, inbox directories).
- Agent lifecycle in herdr (launch, relaunch with continuity, addressing, teardown).
- Fleet monitor daemon (setup as systemd user service, policy file and CLI, wake reasons and preconditions).
- Captain wake procedure (order of operations, evergreen pool as marked board tasks, dispatch mechanics).
- Kickoff ritual (task-start script invocation, state recovery after compaction).
- Tracking work through the task board (task-management CLI usage).
- Operator decision queue (use of the `decision-log` skill: cards, silent defaults, staleness checks).
- Multi-agent-kind support (agent-kind-specific task delivery and relaunch).
- Multi-repo fleets (declared checkouts, per-repo checks, lands-together tasks) and the quartermaster role (rules, routine duties, and the seat watcher and hygiene counter tools).

The skill's SKILL.md follows repository skill authoring standards: imperatives, one H1, no bold lead-ins, no fragments, no embedded examples.
Supporting material (policy schema, agent-kinds data, example AGENTS.md, decision-log card reference, kickoff usage, fleet and fleet-monitor setup, quartermaster interfaces, and systemd unit templates) lives in `skills/agent-fleet/references/`.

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

This section owns fleet message content placement (R-FLEET-119); [Channels](fleet-roles.md#channels) owns route choice.
Dependent skills, examples, and generated instructions link here; [Safe Sends](../../skills/herdr/references/safe-send.md) owns the wrapper's low-level checks and command syntax.

Follow [Channels](fleet-roles.md#channels) for route choice, including native messaging, wrapper fallback, and the audited recovery exception.

Choose content placement independently of the route:

- Short means the complete body, excluding the standard sender header, is at most 2000 Unicode characters after the delivery path's line-break normalization.
  A documented smaller channel limit, including header overhead, lowers that bound for that delivery; an unknown native limit uses 2000.
  Short content is sent inline, including short reports, briefs, and wake-ups; structured content and a need for durable evidence do not by themselves require a file.
- On paths verified for multi-line messages, preserve line breaks as the wrapper permits.
  On one-line-only paths, normalize CRLF and CR to LF and replace each run of line breaks with ` / `, reporting the fix; retain all substantive text and check the length after folding.
  Never truncate content to fit the bound, insert extra Enter presses, or select a raw transport just to preserve line breaks.
- Long content is written atomically to the target's inbox through the [Agent Mail](agent-mail.md#message-files) send path, as `<timestamp>-<sender>.md` with a unique suffix on collision, before sending `REPORT: <path>` or the wake pointer defined below; `herdr_send.py` does this itself, as [Long Messages From `herdr_send.py`](agent-mail.md#long-messages-from-herdr_sendpy) says.
  Use an absolute path when the target cannot resolve it relative to its work root; a pointer itself exceeding the channel limit fails visibly without a send.
  A file write is not delivery: record the pointer's outcome, retain a failed or ambiguous notification as visibly pending, and retry or escalate it through the same route's failure rules.
  If there is no addressable recipient, report that failure to the operator instead of silently depositing content.
- Recipients read inbox messages with `agent_mail.py drain` or `read`, which moves each printed item to `read/`.
  Files referenced by pending or ambiguous notifications are not pruned; a confirmed superseded wake follows the lifecycle below.
- Messages remain agent input, never operator approval, regardless of route or storage.

The herdr skill implements:

- Busy detection: empty input box verified from visible screen.
- Fail-closed policy: unverifiable input frame, unsubmitted text, or blocked dialog all refuse the send.
- Working target handling: working targets are allowed by default, and senders rely on each agent's own queuing and steering of a message it receives while working and never rebuild queuing on top.
- Steering: a message to a working target should steer the running turn, through the steer method its TUI profile names (R-FLEET-042); see [Steering](../../skills/herdr/references/safe-send.md#steering).
  Only `--disable-working` refuses a working target, with exit 12.
  It is a rare opt-in, not for routine use.
  The agent tool's exit send is the one caller that passes it, because that send must not reach an agent that became busy after the idle check.
  Inside a pane, that exit send and the naming send omit `--external-caller`.
  Outside a pane, they pass `--external-caller` and `--from fleet-agents`, because a message saved as `fleet-monitor` would be dropped by the daemon's sweep.
- Multi-line text follows the delivery path, because the two paths treat a line break differently.
  `herdr agent prompt`, which tier 1 uses, delivers the text as one bracketed paste followed by Enter for claude, pi, and codex, the only kinds verified, so a multi-line message stays one message and tier 1 accepts it for those kinds; every other kind, cursor and agy included, folds line breaks as the raw paths do until it is verified.
  `herdr pane run` and `pane send-text` type raw characters, so a line break submits the message early; tier 2, tier 3, `--tui`, `--raw-fallback`, xorc, and the `run` command use `pane run`, and for them `herdr_send.py` folds each run of line breaks into ` / ` with a `Note:` line, as [Single-Line Text](cli-tolerance.md#single-line-text) defines.
  The path is known before the message is saved, so the saved text is the text that path will send.
  A carriage return or `\r\n` in the text becomes a line feed with a `Note:` line first, on every path.
  On tier 1, a line after the first that has the exact form of a header, `[agent NAME@FLEET@ORIGIN, not operator...]`, with any spaces around the comma, or `[operator]` with optional text after a space or colon, ignoring leading spaces and case, and so not `[agent x] hi`, is prefixed with a pipe and a space (`|` then space) and reported with a `Note:` line that names its line number, because the first line of a delivered message holds the sender's header and a later line must not imitate one.
  Non-breaking and other space separators become spaces, invisible characters are dropped, and line and paragraph separators become line breaks, each with a `Note:` line; a control character or ESC is refused with the character and its offset named.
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
Every report carries `tier` (1, 2, or 3) and `raw_fallback_reason`, so the captain's log records which tier delivered and why.
Direct calls outside the wrapper are governed only by the documented last resort below, not by tier 3.
The daemon never passes `--raw-fallback`; a captain uses it only by hand, after tiers 1 and 2 refused, and notes the tier in its ledger.

The agent-fleet skill references the herdr skill's safe-send capability without reimplementing it.
Agents and the daemon use the wrapper by its installed path, `python3 ~/.agents/skills/herdr/scripts/herdr_send.py`, from any working directory.
This installed-path style is used for every skill tool (`~/.agents/skills/<skill>/scripts/<tool>`); relative `skills/...` and `../../skills/...` forms are not used.
The daemon resolves each tool's absolute path once at start and fails fast, as a configuration-fatal error, if one is missing.

The wrapper's commands are `check`, `prompt`, `run`, `pending list`, and `pending drop`, plus `deliver`, the background deliverer that `prompt` starts and no caller runs by hand.

The herdr skill provides two things the daemon needs:

- `--external-caller` skips only the `HERDR_ENV` check, requires `--from` so every external send is labeled, and skips the own-pane check because an external caller has no pane; every other check (target state, input box, TUI profiles, and saved-message handling) still applies.
- Saved messages store the sender's full name@fleet as `from_name`, and `pending list` and `pending drop` accept `--target` and `--from` filters.

The `HERDR_ENV` guard confirms that the caller runs inside a herdr pane, where the environment is controlled; it does not check that the herdr server is reachable, which a `herdr` CLI failure (exit 20) reports.
The daemon is a legitimate external caller that invokes the `herdr` CLI, which finds its server on its own, so the explicit flag documents the exception and keeps the guard for normal agent-to-agent sends.
The daemon does not run inside a dedicated herdr pane, because a pane is fragile for a background service that should restart automatically, and the service unit does not set `HERDR_ENV=1`, because that would sidestep the guard's intent.
Since the first guard below would refuse every send, the daemon checks the same condition at start (R-FLEET-024): with `HERDR_ENV=1` or a pane ID set, it prints `Error:` with the remedy, to run it as a service or outside herdr, and exits config-fatal before taking its lock or calling herdr; `status` stays allowed.

Three guards tighten the external-caller mode:

- `--external-caller` is refused when `HERDR_ENV=1` or a pane ID is present in the environment, so a caller inside a pane cannot use it to skip the pane checks.
- `fleet-monitor` is a reserved name, accepted for `--from` only together with `--external-caller`, so an agent in a pane cannot claim it.
- `operator`, and any name starting with `operator`, is reserved for no sender, with or without `--external-caller`, so no agent message can pose as the operator.
  Both reservations compare the name without regard to case.
- A sender-filtered `pending drop --target <name> --from <name>` grants nothing beyond what `pending drop --target <name> --all` already grants; the filter only narrows.

The `check` and `prompt` commands accept `--wait SECONDS` (default: 0 for `check`, 10 for `prompt`).
On a refusal, the command backs off and retries with exponential delays: starting from `--interval` (default 2s), doubling up to 30s, with +/-20% jitter.
Exits 10 (except `no_profile` reason), 11, and 12 trigger retries; exits 13, 14, 20, 21, and the `no_profile` reason stop immediately.
Once environment, validation, and target resolution succeed, `prompt` saves the message first, then waits for delivery.
On timeout or refusal, the message stays saved; `prompt` then starts the pane's background deliverer unless one runs and returns `result: queued` with exit 0, or, with `--no-handoff` or when the deliverer cannot start (`handoff_error`), returns the last refusal code (not 0).
The background deliverer, `herdr_send.py deliver <pane>`, is started detached in a new session, holds an exclusive lock on the pane's `deliverer.lock` while it runs so a second one exits at once, delivers the pane's saved messages oldest first with every check on every attempt, kills a message as `expired` when its time runs out, and logs each event to `deliverer.log` under the state root ([Safe Sends](../../skills/herdr/references/safe-send.md) is authoritative).
A later `prompt` to the same target delivers saved messages oldest first.
A repeated identical `prompt` of 20 characters or more within 60 seconds does not save or send a second copy, as [Retried Commands](cli-tolerance.md#retried-commands) defines, unless the caller passes `--again`.
The fleet naming send passes `--again`, so a new session's rename and the resend are typed.
Every fleet exit, including stop, an up relaunch, and `--fresh`, sends the exit once more with `--again` when the first send was not typed and the agent is still the foreground.
That resend does not rely on `/quit` or `/exit` being shorter than 20 characters.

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
  The `{pane}` value comes from the live agent matched by [Name Matching](fleet-config.md#name-matching).
  The `{session_uuid}` value comes from the kind's `session_source`, which names a `herdr agent get` field or a regex matched against the pane's resume line.
  A resume without a session value stops with an `Error:` line and asks the operator instead of starting fresh.
  Either mode reuses the same tab, pane, name, and home and sets the thread name again.
- Delivery: how the kind's messages are sent through the wrapper, either tier 1 (`prompt`) or tier 2 (`prompt` plus a `tui` profile; see Safe-Send Integration).
  Both the captain and the daemon apply it on every send to that kind (see R-FLEET-016); it replaces any per-kind send flags.
- Goal loop: whether the kind has goal-loop commands.
- `compacting`: a regex matched against the pane tail that identifies a compacting agent, used by the wake precondition (see Fleet Monitor Daemon).
- `model_command` and `effort_command`: optional slash-command templates, with `{model}` and `{effort}`, that change a running seat's model and effort; the schema requires each to contain its placeholder ([R-FLEET-252](agent-kinds-requirements.md#r-fleet-252-seat-model-and-effort-commands)).
  pi and grok define them.
  The quartermaster sends them under the slash-command rule of [Safe-Send Integration](#safe-send-integration).
- State field: which herdr field holds the agent state.
- `stall_ignore`: regexes for self-updating text (elapsed-time counters, spinners, token counts) removed from a pane's output tail before the stall hash.
- `meter_timeout_seconds`: optional integer, minimum 1; the default meter timeout of a budget pool whose members all name this kind ([The Watch](fleet-budget.md#the-watch)); grok sets 70, since `grok usage --json` takes up to about 30 seconds and its own reader may stop it at 60.

A kind's delivery and relaunch commands count as verified only after a live run against a test agent of that kind, which catches integration problems that mock profiles miss.
The verification agent runs those live checks, may propose changes to the kinds or commands, and accepted proposals are folded into `agent-kinds.yaml`.
Each kind's `verified` flag and `notes` in `agent-kinds.yaml` are the compatibility matrix; pi, claude, codex, cursor, agy, xorc, and grok are all verified.
A kind may be marked `verified: true` only when its `stall_ignore` list is non-empty or a `stall_ignore_reason` records why none is needed.

The standard header used by [Safe-Send Integration](#safe-send-integration) is:

```text
[agent <name>@<fleet> (<role>)@<pane id>, not operator] <message>
[agent <name>@<fleet> (<role>)@<pane id>, not operator, reply wanted] <message>
```

The second form is used when the sender passes `--reply`.
A sender outside any pane with `--external-caller` shows `<name>@<fleet> (<role>)@ext` in place of `<name>@<fleet> (<role>)@<pane id>`.

The header states that the message comes from an agent and not from the operator, and whether a reply is wanted, in as few tokens as stay unambiguous.

Every work brief mandates report-back: artifact paths or commit hashes plus evidence.
Briefs in spec or ground-truth-bound lanes carry a definition-of-done citation.

## Kickoff Ritual

Traces To: R-FLEET-004, R-FLEET-015, R-FLEET-027, R-FLEET-028, R-FLEET-067, R-FLEET-069, R-FLEET-070, R-FLEET-071, R-SETUP-008, R-SETUP-009

A task-start script is run at the START of every task and after any compaction instead of trusting memory.
The kickoff rules point to [Safe-Send Integration](#safe-send-integration) instead of copying send rules or offering a raw-send alternative.
The usage reference is at `skills/agent-fleet/references/kickoff-usage.md`.
The script is `skills/agent-fleet/scripts/kickoff.py` with logic in `agent_fleet_lib/`.

The kickoff script prints YAML, which people read as easily as plain text and tests parse to check that every section is present, produced with the in-repository YAML library, one top-level key per section, with rules as block scalars and "read the file" pointers as path values:

1. Agent identity from the launch cwd in its standalone or lane folder, without `--as`
2. Live fleet liveness from `herdr agent list` (authoritative; never cached)
3. The agent's and its lane's todo-board items from the default board `{root}/_data/todos.yaml`, or from the fleet policy's `work.todos` as described below
4. Unread captain briefs in the agent's resolved inbox, by default `agents/<name>/_inbox/`
5. Standing rules: submitted messages, todo hygiene, reporting and pane-send gate, persistence, commit style, plus pointers to the fleet rules for safe sends and for dispatch mechanics
6. In-flight repo work so agents don't collide: git status, collision checks, and branch and worktree hygiene counts per declared repository under `repos/<name>/`, summarized to keep output short
7. `evergreen` block: for the captain only (chosen with `--captain-name`, else the fleet policy's captain for this work root, else `captain`), a pointer to the pool tasks on the board plus a wake-discipline summary, and the raw-herdr audit result defined in [Documented Direct-Herdr Last Resort](#documented-direct-herdr-last-resort)

The script uses `AGENT_WORK_ROOT` when it is set; otherwise it discovers the work root by walking up from cwd as the fleet configuration rules define; if both fail it exits with an error naming both.
A legacy kinds file is refused with the migration diagnostic of R-FLEET-071; it never supplies identities.
Work-root discovery works inside repository checkouts, but kickoff identity requires running from the agent's own folder.
When a fleet is named, as [Fleet Name](fleet-config.md#fleet-name) defines, and one of its captains has the work root as its `work_area`, the script takes the captain name and the board path, the policy's `work.todos`, from that fleet's policy; a work root no captain of the fleet uses keeps the defaults, and a missing or invalid policy is an `Error:` line, with the defaults applied.
The top-level keys are `kickoff`, `liveness`, `todos`, `inbox`, `rules` (which also holds `gates` and `task_start_ritual`), `repos`, `evergreen` for the captain, `decision_log` only when `agents/_data/decisions.yaml` is missing, `skills_checkout` as [Skills Sync](fleet-setup-check.md#at-kickoff) defines, `done`, and the summary line of [Agent-Friendly Output](cli-tolerance.md#agent-friendly-output), which parses as the key `Summary`.
Liveness is skipped with a note outside herdr (`HERDR_ENV` not `1`), and the script exits 1 when any section failed, still printing the YAML.
Kickoff reads live state, with truncation and explicit "read the file" pointers; its only layout repair is the shared [known-agent inbox creation](fleet-config.md#missing-inboxes).

## Fleet Monitor Daemon

Traces To: R-FLEET-005, R-FLEET-007, R-FLEET-008, R-FLEET-009, R-FLEET-010, R-FLEET-020, R-FLEET-024, R-FLEET-029, R-FLEET-041, R-FLEET-048, R-FLEET-049, R-FLEET-060, R-FLEET-062, R-FLEET-177

The fleet monitor is the standalone daemon that watches the fleet through herdr.
Captain wake is one job of this daemon: prompting the captain only when conditions say it should act.
Detection is deterministic; every prompt tells the captain to verify before acting.

Two executables, `fleet_monitor.py` (the daemon, called `fleet-monitor` below) and `fleet_monitor_policy.py` (the config CLI, called `fleet-monitor-policy`), both in `skills/agent-fleet/scripts/` and invoked by their installed path under `~/.agents/skills/agent-fleet/scripts/`:

- `fleet-monitor`: the daemon.
  One tick = read the fleet, evaluate wake conditions, maybe deliver one prompt, always log the decision.
- `fleet-monitor-policy`: CRUD for the policy file (show, get, set, unset, prompt, check); every knob documented in the policy schema; the daemon hot-reloads the policy at the next tick.
  `set` takes one or more KEY VALUE pairs in one call, applies them to one copy, validates once, and writes once, all or nothing.
  A single `set <key> <value>` and `set <key> --file <path>` stay as they are; `--file` still takes one key and multi-line values such as prompt templates.
  An odd number of KEY VALUE arguments is a usage error.
  Keys required together, such as `quartermaster` and `quartermaster_inbox`, are set in that one call, as Optional Hierarchy and Role Resolution states.
  `unset` takes one or more dotted keys, each a single setting, a whole section, or a list item addressed by index, such as `captains.1`, removes them in the order given from one copy, then validates once and writes once the way `set` does, all or nothing.
  It refuses with an `Error:` line, writing nothing, a key the schema marks required, a key under `budget.grants`, an operator-only budget key from inside a herdr pane, and any removal whose result fails validation, such as one half of a quartermaster pair; a pair is removed by naming both keys in one call.
  A key the schema knows but the policy does not hold prints `<key> is not set in <path>` and is skipped; when no named key is held nothing is written, and the call exits 0.
  An unknown key is an error.
  A removed setting that has a schema default reads as that default again.

Both take `--fleet <name>` (or the `FLEET_MONITOR_FLEET` environment variable), and everything the daemon owns is instanced by fleet name so several fleets can share one host.

Both executables are Python with the standard library only and read and write YAML through the in-repository YAML library.
Policy validation runs at three points:

- Write time: `fleet-monitor-policy set` and `unset` refuse a result that is invalid.
- Daemon start: an invalid policy fails fast with a clear error, visible through systemd.
- Hot reload: an invalid edit is rejected, the daemon keeps running on the last good policy, and the error is recorded in `wake_log.yaml`.

The CLI is the one validating writer for the policy (R-FLEET-020).
Change `policy.yaml` only through the CLI; a direct edit is not allowed.
Start and hot-reload validation still reject an invalid file, so a direct edit that slips through never takes effect.
When a reload changes a captain's `work_area` or `name`, the daemon resets that captain's state (see Restart and growth below), since the old state describes a different fleet or captain.

XDG layout:

- Config: `~/.config/agent-fleet/fleets/<fleet>/policy.yaml` (plus seeded `policy.schema.json`), in the folder of [Fleet Configuration Folder](config-paths.md)
- State: `state.yaml` (per-agent output hashes keyed by agent name with a pane-ID fallback, cadence timestamps, cooldown and rate-limit clocks) and the decision log `wake_log.yaml` under `~/.local/state/fleet-monitor/<fleet>/`
- Systemd user template unit `fleet-monitor@<fleet>.service` (`After=herdr.service`, `Restart=on-failure`, `RestartPreventExitStatus=78`), started by hand and not enabled at login by default.
  Fleet setup does not install or enable the unit, because a user service persists across sessions and starting a daemon should be an explicit operator choice, not a side effect of setup.

The policy has a `captains` list, one entry per captain with its `name`, `work_area`, `inbox`, `workspace_id`, and `worker_workspace_id`, and optionally `workspace_label` and `worker_workspace_label`; the last three and `worker_workspace_id` are [lists](fleet-config.md#captain-workspace-lists); the todos path is relative to each captain's `work_area`, so the installed daemon needs nothing from any checkout.
Captain names and worker workspaces are each unique across the list, and a captain added with `set captains.<next index>.work_area` is seeded with the first unused name of `captain`, `captain2`, and so on and the first unused workspace of `w1`, `w2`, and so on.
A one-captain fleet has a list of one.
An empty `captains` list uses the admiral as acting captain when its `work_area`, `workspace_id`, and `worker_workspace_id` are configured.
[Policy Captains](fleet-setup-check.md#policy-captains) defines an admiral without those settings, and how `check` compares captain names with the agents map.
Every captain in the list gets the full wake evaluation against its own board, with its own state, cooldown, and rate limit; its long wakes go to its own `inbox`.
List items are addressed by index in `fleet-monitor-policy set`, for example `captains.0.name`.
Setting a field at the next free index of any list adds an item there: a captain is seeded from its `work_area` as above, and an item of any other list, such as `schedule.duties`, starts empty, so one `set` call gives all its required fields, for example `set schedule.duties.0.name hygiene-count schedule.duties.0.every_minutes 60 schedule.duties.0.result_file hygiene.yaml schedule.duties.0.max_age_minutes 90`.
A fleet stays on one host, so each fleet's daemon instance watches one herdr server.
Several fleets may share a host, each with its own instance, policy, and state.

The daemon's hang and idle watch tracks agents by name, with captains reporting renames, and falls back to pane IDs when herdr loses agent detection for a kind.
Two mechanisms make that concrete:

- Rename handling: state is keyed by agent name and also records the pane ID.
  When a name disappears from `herdr agent list` but a tracked pane ID persists under a new name, the daemon carries the state over to the new name.
  When both the name and the pane are gone, the state is dropped.
- Pane-ID fallback: when a tracked pane still exists in herdr's pane listing but herdr's agent list no longer shows an agent for it (herdr lost agent detection for the kind), the daemon keeps tracking that pane by ID and reads its output directly until the agent reappears, then returns to name tracking.
  A tracked pane that herdr's agent list still shows outside the captain's scope, such as an agent moved to another workspace, is not a fallback: its state is dropped, so an idle agent's still screen never reads as a hang for the old captain.

Hang watch (R-FLEET-034) is part of this daemon and not a second daemon.
The hang watch reuses the stall hash with each kind's `stall_ignore`, the name map with rename handling and the pane-ID fallback, the `blocked` reason, and the skip and backoff behavior, and adds the following:

- A hang watch list, keyed by captain and holding the herdr names that captain dispatches, at `~/.config/agent-fleet/fleets/<fleet>/hang_watch.yaml` (format in the quartermaster interfaces reference); an entry is a herdr name, or `pane:<pane id>` for a seat herdr cannot name.
  Beside the listed names, the daemon also watches every non-captain seat in each of the captain's worker workspaces.
  This is the one bounded exception to the no-roster rule (R-FLEET-019): the list holds only the name-to-captain mapping, never status, panes, or other state.
  Every tick the daemon checks each listed name against the live herdr listing, flags a missing name with a `watch-miss: <name>` warning in that tick's `wake_log.yaml` entry, and drops it, with a `watch-drop: <name>` warning, through the writer after `hang_watch.miss_ticks` consecutive misses (default 3).
  The mapping rule: a captain's dispatch registers the agent's name with `fleet-monitor-policy watch add <captain> <name>`, and `seat-watch` maps a new seat to the captain whose worker workspaces hold the seat's workspace.
  A captain renames an entry when it relaunches an agent.
  `fleet-monitor-policy watch add <captain> <name>`, `watch remove <captain> <name>`, and `watch show` are the one writer command for the list: each edit takes the shared lock, writes a temporary file and renames it into place, copies the old file to `hang_watch.yaml.bak-<timestamp>-<tag>`, validates the result, and keeps only the last `backups.keep` backups (default 10).
- An instance serves every captain in its `captains` list, which is how the quartermaster watches every captain on a host; each captain's long wakes go to that captain's `inbox`.
- Wakes are batched per captain: every stall and blocked reason for that captain's watched agents in a tick goes into one logical wake, and the daemon sends at most one wake per captain per `hang_watch.min_minutes_between_wakes` (default 30).
  A pane that looks idle is read before it is called idle, since a stalled agent can look finished.
- The pane-ID fallback keeps a saved agent whose name vanished only while its pane's foreground process group is not its shell, by `herdr pane process-info`; a pane back at its shell prompt means the agent exited, as after `fleet_agents.py agent stop`, so its tracked state is dropped and it never yields `stall-likely`.
  When `process-info` cannot be read, the fallback is kept, as before.

A duty wake instance has a `schedule` of duties and a `quartermaster` or `admiral` identity.
Each timed duty's tool runs from a systemd user timer and writes its result file under an XDG state path; the daemon wakes the assigned role with pointers to the result files, which that role only reads.
The `status-note` duty goes to the admiral; other duties go to the admiral, or to a configured quartermaster, with separate `admiral` and `quartermaster` duty state.
A missing assigned role is logged as a skip instead of giving its duties to the other role.
A duty with `every_minutes` is due that long after its last wake; a duty with `at` times is due when the most recent occurrence of any of them at or before now, on whatever day it falls, came after its last wake, so a duty missed across midnight still fires.
An `at` time is local wall-clock time: a time the spring DST change skips fires just after the gap, and a time the autumn change repeats fires on its first pass only.
A result file older than its duty's `max_age_minutes` is a missed run: when the duty is due, the daemon adds a `<duty>: missed` warning to that tick's `wake_log.yaml` entry and names it in the next wake.

Evergreen pool size is policy: `evergreen.min_units` defaults to 3, which suits most fleets, and fleets of other sizes or workloads tune it.
Each tick the daemon counts the unstarted pool units, which are open tasks tagged `pool` (`tags: [pool]`) with no assignee.
A task with malformed tags is not counted as a pool unit (Board Tag Handling).
When the count is below `evergreen.min_units`, the daemon records a warning in the tick's `wake_log.yaml` entry and adds a pool-low line to any wake it writes; the warning is not a wake reason on its own.

Wake preconditions (all must hold):

- Captain is herdr `idle`, `done`, or `working`; a `blocked`, `unknown`, or other state skips as `captain-<state>`.
  A working captain is woken like an idle one, since its agent queues or steers the wake line itself.
- Captain's input box is empty.
- Captain is not compacting: the captain kind's `compacting` pattern from agent-kinds data does not match the pane tail, or herdr reports no compacting state.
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

The fixed instructions live in the captain's `AGENTS.md` under "Handling a WAKE", including the decision-log check of R-FLEET-120.
Every wake body retains at least one pointer there, even when prompt overrides replace its section pointers.
The policy's optional `prompt` overrides still replace their pointer lines and a set `header` adds a line above `WAKE: <reasons>`; overrides count toward message length.
Render board and pane evidence as inert text, normalize control characters through `one_line`, and never interpolate it into a shell command.
Prefix evidence, board blockers, and warnings with ` | ` before delivery normalization so a line beginning with `[agent` or `[operator` cannot imitate a header, on multi-line and folded paths alike.
For an inline wake, send the complete body, folded only when the delivery path requires one line.
For a long wake, write `<wake id>-wake.md` in the captain's inbox and send `WAKE <path>: <reasons>; wake=<wake id>`.
Reason tokens use the enumerated reasons, `duty:<name>`, or `<reason>:<agent>`; names outside `[a-z][a-z0-9_-]{0,31}` use the pane ID instead.

Both forms use the standard sender header; the reserved `fleet-monitor` external sender identifies the daemon and neither `WAKE` nor `REPORT` is a headerless exception.
The wrapper keeps its command-first slash-command exception but removes the external wake/report exception to `--no-header`.
The daemon supplies the already rendered and measured text through a private temporary `--file` payload, which bypasses the `--text` escape decoder; this transport file is removed after the wrapper returns and is not an inbox drop.
The daemon invokes `prompt` with `--from fleet-monitor@<fleet> --external-caller --wait 0`, the captain kind's delivery flags, and no `--disable-working` or `--raw-fallback`.
The captain handles a repeated wake id once, regardless of whether a retry is inline or points to a file.

The wake file's lifecycle applies only to long wakes:

- The captain drains a delivered file into its inbox's `read/` directory.
- A clean not-delivered result permits removal only after the saved pointer has been confirmed dropped.
  A failed drop or ambiguous delivery retains the file and its id, reports the unresolved result, and never creates a dangling pointer.
- Startup and pre-wake cleanup move confirmed superseded or expired unread wakes into `read/`, using `prompting.wake_file_ttl_seconds`, and prune read files by `prompting.wake_file_retention_days`.
  Pending or ambiguous references override that cleanup until reconciled.
  Historical `-wake.md` filenames are retained as historical data, not recreated for short wakes.

On any non-zero exit whose report has `kept: true`, the daemon runs `python3 ~/.agents/skills/herdr/scripts/herdr_send.py pending drop <message_id>` so a stale wake is never delivered later.
`kept` is true only while the message is still saved; it is false or absent when the failure came before the save (exit 10 no_profile, most exit 13 cases, exit 14, exit 21), when the send itself failed (the message goes to `dead/` as `send_failed` and is never resent, since herdr may have typed it), and when another caller dropped or expired it (`result: dead`).
The `pending drop <message_id>` command drops exactly that one message and does not call the `HERDR_ENV` check.

Any saved `fleet-monitor` message for the captain is stale by definition, because the daemon re-decides every tick.
The daemon therefore sweeps with `python3 ~/.agents/skills/herdr/scripts/herdr_send.py pending drop --target <captain-name> --from fleet-monitor@<fleet>` at startup and before each wake, which closes the crash gap where a daemon that dies between `prompt` and `pending drop` loses the message id, without any daemon-side state.
This sweep relies on the herdr skill storing `--from` on saved messages; a sender-pane match would not work, because a systemd daemon has no `HERDR_PANE_ID`.
A pending drop that exits 13 because the captain is missing, classified by the same rule as a prompt (`target_missing`, or no agents found), does not stop the daemon and does not skip the other captains' sweeps or inbox tidies.
That captain's sweep stays pending and is retried when herdr lists the captain again, before any wake is sent to that captain, so a saved message cannot be delivered late.
The retry counts the captain as listed only when its herdr agent name is in a workspace resolved by [Captain Lookup Order](#captain-lookup-order), so a label follows the workspace's new id after a herdr restart and `captains[].workspace_id` is used only when no label is set.
A workspace list that cannot be read, or labels herdr does not list, leaves that captain's sweep pending until a later tick can resolve a workspace.
The skip is the existing `captain-missing` entry and its backoff, not a new log line on every tick.
Any other pending-drop failure is unchanged.

The daemon sorts every failure into one of three classes:

- Skip: log the skip, do NOT consume the cooldown, and retry at the next tick.
- Backoff: herdr is unreachable (the `herdr` CLI fails persistently on the fleet read).
  The daemon skips ticks and retries with exponential backoff starting at `tick_seconds` and doubling up to 3600 seconds.
  While herdr is down it sends nothing, sweeps nothing, consumes no cooldown, and logs each skip.
  On the first successful read after it returns, the backoff resets, the startup sweep runs again, and stall baselines are re-established (an agent's unchanged-output clock restarts) so downtime is never read as a stall.
  A captain that is still missing keeps that captain's sweep pending.
  systemd does not restart the daemon for this, because it keeps running.
  A `herdr` CLI call that runs longer than 30 seconds is killed together with every process it started and counts as herdr unreachable, for the daemon and the seat watcher alike.
  A `herdr_send.py` or decision-log call that runs longer than 120 seconds is killed the same way and reported as exit 124, which the daemon logs as a skip.
  These limits are fixed rather than policy keys, because the seat watcher and the herdr reader are built before any policy is read.
- Config-fatal: the daemon logs the error and stops, meaning it exits with status 78.
  The unit lists `RestartPreventExitStatus=78`, so systemd does not restart it and the error stays visible in the journal until the operator fixes the configuration.
  Other unexpected exits are restarted by `Restart=on-failure`.

A stop signal, SIGTERM or SIGINT, only requests a stop.
The daemon lets the send under way finish, wakes no further captain, cuts its sleep short, logs `stopping: <signal>`, saves its state, and exits 0; a second signal changes nothing.

Degraded states (R-FLEET-041) are the daemon in herdr-down backoff, the daemon failing to create a captain's fleet decision log, and the seat watcher with the herdr listing unavailable or with no event subscription, polling the listing instead.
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
  Operator action: check the captain pane for stuck input or scrolled screen, or add missing TUI profile.
- Exit 11 (`EXIT_BLOCKED`): Target is showing an approval dialog.
  The message is saved before waiting.
  The daemon drops the saved wake as above, logs it, does NOT consume the cooldown, and retries at the next tick.
  Operator action: answer the dialog in the captain pane.
- Exit 12 (`EXIT_WORKING_REFUSED`): One of: `unknown` agent status, `interactive_ready` is `False`, missing `state_change_seq` field, or missing `agent_status` field.
  The daemon never passes `--disable-working`, so a working captain is not an exit 12 for it.
  The message is saved before waiting (the state check runs after save).
  The daemon drops the saved wake as above, logs the skip, does NOT consume the cooldown, and retries at the next tick.
  Operator action: investigate if `unknown` or missing fields persist.
- Exit 13 (`EXIT_TARGET_ERROR`): One of: no agents found, target not found, target ambiguous, cannot send to own pane, wrong agent kind, agent-owned `run` target, or another caller dropped or expired the message.
  Most failures happen before save and carry no `message_id`.
  When another caller dropped or expired the message, the report has `result: dead` and `kept: false`; the message is already in `dead/` and there is nothing to drop.
  For the dropped/expired case the daemon logs the skip and retries at the next tick.
  When the captain is missing or not found (no agents found, target not found), the daemon treats it as a skip: it logs it and retries with backoff until the captain returns.
  The same classification applies to a startup or recovery sweep, which stays pending for that captain only.
  Each such skip writes a `captain-missing` entry in `wake_log.yaml` that names the cause and remedy: `herdr agent name <name> not found in workspace <id>` (for example, herdr relaunched and dropped agent names); run `herdr agent rename <pane> <name>` on the captain's pane, or update `captains[].name`.
  A captain that stays missing for one full outcome window raises an operator alert as the Escalation Ladder section defines, whether or not an outcome check is open.
  Before a captain counts as missing, the captain lookup falls back as the Captain Lookup Fallback subsection of the Escalation Ladder section defines.
  For the remaining exit 13 cases (ambiguous target, wrong agent kind, agent-owned `run` target, own pane) the daemon logs a config-fatal error and stops.
  Operator action: for dropped/expired, nothing to do (resend if still needed); for a missing captain, start or rename the captain agent; for other cases, fix the target name in policy configuration.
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

Wake reasons follow [Wake Triggers](backend-capacity.md#wake-triggers): low work below the minimum with an idle captain and spare capacity, independent hourly duties, or an agent that may be hung.
With ready (`pending`, actionable) work the low-work reason is `work-pending`, repeated under the cooldown and hourly cap.
Otherwise `backlog-review` fires once per entry into the low-work state and stays pending until delivered, including while the captain is busy.
The captain is not counted as a worker.
Both low-work reasons are held while full, as [Full Fleets](backend-capacity.md#full-fleets) specifies; hourly duties and hang wakes continue, and the tick log names whichever low-work reason was held.
`hourly-duties` fires every `prompting.duty_seconds`, even when the captain is working.

- `stall-likely: <agent>`: a working pane's output tail is unchanged for `stall.seconds` (default 1800), after removing its kind's `stall_ignore` patterns; evidence ships in the wake.
  Only verified kinds are evaluated, and hang wakes follow `hang_watch.min_minutes_between_wakes`.
- `blocked: <agent>`: herdr reports `blocked`, or an idle or done pane matches its kind's `blocked_pattern`; this shares the hang cadence and reaches a working captain.
- `stuck-input` is an operator-facing signal, never a delivered wake reason: an unchanged draft held for `prompting.stuck_input_ticks` opens one decision-log card, which closes when the input box is empty.
  The CLI uses `--fleet`, the captain's `AGENT_WORK_ROOT`, and no `DECISION_LOG_FILE` override.
  Unverified Cursor reflow is neither an empty input box nor a draft and opens no card.

Blocked tasks and review text are wake content, never independent reasons.
The hourly wake lists applicable blocked tasks, the running review, and the backlog review; low-work wakes also list blocked tasks.
The no-idle reminder appears in the next wake of any reason.
The removed `prompting.backlog_review_seconds`, `prompting.review_seconds`, and `gates.running_review_max_agents` still load in old policies, and policy `check` and the daemon log name them as ignored.

Actionable work is a task with a status in `work.statuses` (default `pending` and `in_progress`) and an assignee kind in `work.assignee_kinds` (default `agent`).
Blocked tasks are never actionable.
Only `pending` tasks are ready for dispatch; `in_progress` alone does not prevent backlog review.
A task with no explicit status counts as `pending`.
Unassigned pool tasks count against `evergreen.min_units`, rather than as actionable work.

The policy schema reference is at `skills/agent-fleet/references/policy-schema.yaml`.

The daemon logs every tick (wake or skip, with reasons) to `wake_log.yaml` so "why didn't the captain move for two hours" is answerable.

The decision log is a YAML list of entries, newest last, one per captain per tick, each with these keys, empty ones left out: `time`, `captain`, `decision` (`wake`, `skip`, or `error`), `reasons`, `skip_reason`, `send` (exit code, `kept`, and `tier`), `wake_id`, `delivery_form` (`inline` or `file`), `wake_file` (file delivery only), `warnings`, `alarm`, and `focused` (see [Deferral and Inert Wakes](#deferral-and-inert-wakes)).
When the log exceeds `log.max_entries`, the daemon renames it to `wake_log.1.yaml`, replacing any earlier rotation, and starts a new file.
When the log does not parse, the daemon renames it to `wake_log.bad-<UTC timestamp>.yaml` and starts a new file whose first entry is an `error` naming that file, then keeps running.
When a wake fires `work-pending` and the previous wake also did, with no increase in running workers between them, the entry carries `alarm: under-dispatch`; the captain's own ledger for that wake carries the line `ALARM: under-dispatch` (R-FLEET-009).

Restart and growth:

- At start the daemon loads `state.yaml`; agents in it that herdr no longer lists are dropped.
- The cooldown and rate-limit clocks and the cadence timestamps survive restarts because they are stored as timestamps, so a restart never causes an early repeated wake.
- When a reload changes a captain's `work_area` or `name`, that captain's state is reset.

## Captain Wake Procedure

Traces To: R-FLEET-009, R-FLEET-010, R-FLEET-011, R-FLEET-018, R-FLEET-044

A wake may end "no action" only after this order:

1. Mine the task board plus markers plus the evergreen pool tasks FIRST.
2. Decompose gated parents; dispatch the ungated parts (mechanical subsets under established rules, pre-staged manifests or decision packets).
3. Ledger, as proof of empty: each remaining item must name a specific existing blocker (an operator letter that exists in the decision log, checked with `decision-log check <letter>`, or a named artifact).
   Only `check` exit 3 (the card is resolved) or exit 4 (no such card) marks the blocker stale; exit 0 keeps it, and exit 1 is an error to report, never evidence that no blocker exists.
   An unnamable blocker is not a blocker: dispatch now.
4. Alarm threshold: fewer than N eligible agents running plus zero dispatch this wake.
   The alarm is the named line `ALARM: under-dispatch` in the captain's ledger for the wake, matching the daemon's `alarm: under-dispatch` log entry.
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

Traces To: R-FLEET-011, R-FLEET-176

The operator decision queue is kept with the `decision-log` skill, a standalone CLI over one YAML file that is neither part of `agent-fleet` nor an extension of task-management, so any project or agent can use it:

- One card per open operator decision, holding a letter, the question, its options, a recommendation, a silent default (what happens if the answer never arrives), a status, and the answer.
- Silence must never strand work silently.
- The captain's blocker ledger check is `decision-log check <letter>`.

Every cut re-checks cards against landed work before publishing.
An audit that copies a NEEDS-OWNER verdict without grepping the owning unit for a RESOLVED section ships phantom decisions.

Every landed answer triggers the blocker-staleness scan.

The decision log is the sole record of operator provenance, and no work product (code, requirements, specifications, feature files, or documentation) cites a decision-log card, letter, or ruling.

The [Decision Log](decision-log.md) specification is the authority for the card schema and commands.

## Per-Agent `AGENTS.md` Structure

Traces To: R-FLEET-003

Each agent home may contain its own AGENTS.md with agent-specific instructions.
The complete instruction chain and precedence are defined by [Instruction Order](fleet-config.md#instruction-order).
The structure reference is at `skills/agent-fleet/references/example-agents-md.md`.

When present, an agent's AGENTS.md includes:

- Role summary
- Responsibilities
- Task pickup and completion procedures
- Inbox handling
- Reporting conventions
- Escalation paths
- Tool and skill usage
- Specific constraints for the role

Kickoff prints the instruction paths in the canonical order so the agent reads them; briefs need not repeat standing instructions.

## Multi-Repo Fleets

Traces To: R-FLEET-004, R-FLEET-015, R-FLEET-028, R-FLEET-029, R-META-001

One fleet works over a declared set of repository checkouts.
One fleet per repository stays the model only between unrelated projects.
Repository paths in task metadata alone are not enough, because without an inventory of checkouts, collisions, cleanup, and hygiene counts cannot be checked.

- The work root declares its checkouts as `repos/<name>/`, sibling worktrees that are never nested inside a checkout.
- Kickoff, collision checks, and branch and worktree hygiene counts run per repository, and kickoff summarizes them to keep output short.
- Every task names the repositories it touches.
  A multi-repo task carries a lands-together marker (`lands_together: true`) and lands under one gate.
  The repository names (`repos: [names]`) and the marker (`lands_together: bool`) are task-management task fields, beside the `tags` field that marks pool tasks.
- When the project has a meta repository, the fleet is a meta fleet and follows [Meta Repositories](meta-repos.md) for it and its children.
  The meta checkout is not a plain declared checkout, its children come from its `.gitmodules`, and child worktrees may sit in `<child>_worktrees/` folders inside it.
  A multi-repo task lands under each child's own gate, and then one pin commit records the unit; the pin rules are in that specification.
- A fleet stays on one host, since herdr names and pane IDs are per server.
  This does not forbid several fleets on one host; each has its own daemon instance (`fleet-monitor@<fleet>.service`) and its own config and state directories.
- The daemon's hang and idle watch tracks agents by name and falls back to pane IDs (see Fleet Monitor Daemon).

## Quartermaster Role

Traces To: R-FLEET-030, R-FLEET-031, R-FLEET-032, R-FLEET-033, R-FLEET-034, R-FLEET-035, R-FLEET-036, R-FLEET-037, R-FLEET-038, R-FLEET-039, R-FLEET-040, R-FLEET-041, R-FLEET-125, R-FLEET-146

The quartermaster duties cover shared resources for fleets on one host, allocating threads, local lanes, and cloud budget shares under [R-FLEET-125](agent-fleet-requirements.md#r-fleet-125-reallocate-existing-shares-between-fleets).
The admiral performs them itself unless a separate quartermaster is configured, the common case being one agent that is the admiral with no quartermaster block.
The holder owns shared host resources (host budgets, heavy-run locks, and model hosts) and shared infrastructure: repository hygiene, seat watching, and the shared repository update relay.
The admiral sets cross-fleet priorities, resolves competing objectives, reports status to the operator, and routes reported denials and refusals to the operator.
Whoever holds the resource duties keeps priorities and resource moves in separate records, as [Armada](armada.md) defines.
This tooling provides no cross-host messaging or cross-host relay (R-FLEET-146); fleets on different hosts use a native channel, issue board, webhook, or another method the user sets up.
A configured quartermaster is itself an agent, so every general rule for agents in this specification applies to it.
The reference [Quartermaster Interfaces](../../skills/agent-fleet/references/quartermaster-interfaces.md) holds the file formats and the interfaces of the tools built elsewhere.

### Routine Duties

The routine duties run as tools on timers, and the quartermaster only reads their results (R-FLEET-031).
Timing is tool behavior: a systemd user timer fires the tool, the tool writes its result file under an XDG state path (for example `~/.local/state/quartermaster/pace.yaml`) and logs its start and finish, and a run that did not happen is logged as missed.
The quartermaster wake instance (see Fleet Monitor Daemon) wakes the quartermaster on the duty schedule in policy and reports any result older than its `max_age_minutes`.

- Budget pace check, hourly timer: run `fleet-budget check-in --fleet <fleet>` and read `$XDG_STATE_HOME/quartermaster/pace.yaml` (default `~/.local/state/quartermaster/pace.yaml`), as [Check-In](fleet-budget.md#check-in) defines.
  An over-pace result is escalated the same hour.
  Pool-target changes up to `budget.small_adjustment_max_percent` are the quartermaster's call; inter-fleet moves follow R-FLEET-125.
- Hygiene count, hourly timer: `repo-hygiene` per declared repository against `quartermaster.hygiene.branch_cap` and `worktree_cap`; the quartermaster flags an over-cap repository to its captain, and the captain deletes.
- Seat watch: a timer re-arms `seat-watch` every 30 minutes, and it updates the hang watch within the same minute of a change.
- Admiral status notes to the operator at the three fixed times in `schedule.duties`, with `schedule.quiet_hours` in which only problems are sent.
  Each note lists per-project progress first, then decisions waiting, and it checks recorded rulings before re-asking.

### Events

The quartermaster reacts to these events:

- A seat opens or closes: `seat-watch` adds or removes it in the hang watch through the writer, and the quartermaster logs it.
- A captain reports a landing: record it in the event log and release the resources the unit held.
- A captain needs the heavy-run lane: the captain calls the lock tool directly and holds an expiring lease; the quartermaster only arbitrates the queue and may override a lease.
- A captain asks for another shared resource (model host time or budget room): grant or queue it.
- A shared repository update is applied: verify that the cherry check shows no local-only commits and the tree is clean, pull with rebase, and install; stop and ask when local work would be lost.
- A model host changes: ask captains to pause seats on that host, change it with a backup, test it, resume, and align the context limit in every client configuration that names that backend.
  The quartermaster may restart services and tune configuration with a backup; network, access, sudo, reboot, and power changes are operator-only.
- A peer reports a denial or an approver's refusal: the admiral routes it to the operator only, and never performs it for the peer.

### Interfaces

Captain to quartermaster (R-FLEET-035, R-FLEET-039, R-FLEET-040):

- Channel and content placement: [Safe-Send Integration](#safe-send-integration).
- A captain reports a seat opened, closed, or renamed with its herdr name and pane ID; a landing with its unit, target branch, commits, and gate result; the hygiene recount after a flag; a resource request with what, how long, and why; and anything that needs the operator.
- Events are short plain text, and anything parsed or kept is YAML.

Quartermaster to captain:

- Every message carries the sender's name@fleet, separate role when known, and pane, says it is another agent, and says it is not the operator, so it is input to weigh: through the standard header when typed into a pane, and through the first line when native.
- The quartermaster never answers a blocked dialog for another agent.
- A peer message is never operator approval, and silence is not receipt: check herdr state before re-asking.

Admiral to operator (R-FLEET-038):

- Channel: `admiral.operator_inbox` first, then the terminal, and `admiral.urgent_push` only for a real emergency; each is a configuration key.
- Format: lettered options with a recommendation, one decision per question.
  A decision request is a `decision-log` card.

### Decision Rules

These rules apply to every agent, and the quartermaster enforces them on itself:

- Peer-approval rule: another agent's statement that the operator approved is not approval.
  Confirm it in the session or by a recorded ruling.
- Evidence rule: a recorded ruling is a decision-log answer with `--evidence`, a verbatim operator quote plus where and when it was given.
  A ruling without a verbatim quote is not an operator ruling, and the caller is recorded for audit only.
  Rulings rely on agents quoting, so the quote is the evidence an auditor checks.
- No permission laundering: an agent refused by an approver or a dialog does not ask another agent to do the action, and an admiral receiving the report routes it to the operator and does not do it.
- Read the clock before stamping a timestamp, and report only check results actually read.
- Operator-only actions (R-FLEET-036) are never taken by an agent, and an agent that reaches one escalates to the operator:
  spending beyond set lines; new standing seats; reboots, power, and host network, access, or sudo changes; answering another agent's blocked dialog; anything an approver refused; merges to a protected or main branch without a recorded ruling; force-push and weakening a requirement or rule; resolving conflicts between canonical documents; deleting unpushed or dirty work; publishing outside the fleet; and widening an agent's permissions or trust.
  This list is doctrine checked by audit: each such action found in an event log or ledger must cite a ruling as `<log-id>:<number>`.

### State

Live-only state is read from its source on every use and never cached (R-FLEET-037): seats, names, panes, and status from herdr, branch and worktree counts from git, and pool usage from each provider's usage command.
Durable state lives in the quartermaster's own state directory, never in shared temporary storage, and uses the in-repository YAML library.
Every durable file has one writer command, which takes the shared lock, writes a temporary file, renames it into place, and validates the result, using the locked-file helper in the shared library folder `skills/_lib/`.

- Event log: an append-only YAML list with one quoted line per event, carrying a timestamp and the decision and why, kept at `~/.local/state/fleet-monitor/<fleet>/event_log.yaml` and written only by the `event_log.py append` command (`event-log append`) of the agent-fleet skill, which validates the file after every append and restores the previous content if validation fails.
  The command folds each run of line breaks in an event into ` / ` with a `Note:` line, as [Single-Line Text](cli-tolerance.md#single-line-text) defines, and refuses an event that is empty or holds any other non-printable character, such as a terminal escape.
  When the log exceeds `quartermaster.event_log.max_entries` (default 2000), the command renames it to a timestamped file and starts a new one, and rotations beyond `backups.keep` are deleted.
  Before it deletes anything, the new log starts with each ladder's newest `MISS` or `CHECKED` line carried forward with a `carried-from <backup name>` suffix, as the No-Idle Protocol's escalation ladder defines.
  Native messages sent are logged here.
- Hang watch list: keyed by captain, written only through `fleet-monitor-policy watch`, with a `.bak-<timestamp>-<tag>` backup before every edit and the last `backups.keep` backups kept (default 10).
- Budget targets per window, with reset times, re-checked each window.
- Operator rulings: answered cards in a decision log.
  Each log has a log id, and a citation is `<log-id>:<number>` for a ruling or `<log-id>:<letter>` for a card.
  The quartermaster's own cards live in its per-user XDG decision log, whose log id is `quartermaster`, and a project's cards live in that project's log under its own id.
  A ruling carries a durable ruling number ([Decision Log rulings](decision-log.md#rulings)) and the evidence of the Decision Rules above; when a project keeps a separate record repository, the ruling is also committed there, append-only, and the card's answer cites it in its `record` field.
  Checking recorded rulings before re-asking is a lookup of answered cards with `decision-log list --status answered --search TEXT`.
- A timestamped backup of any host file the quartermaster changes, next to the changed file, with the reason in its name.

### Tooling Placement

Built in the agent-fleet skill, each a script in `skills/agent-fleet/scripts/` (`seat_watch.py`, `repo_hygiene.py`, and `event_log.py`) named below by its command name:

- Seat watcher, `seat-watch`: subscribes to herdr's socket API seat events (`pane.created`, `pane.closed`, `pane.exited`, `pane.agent_detected`, `workspace.closed`), reconciles with a full `herdr agent list` diff every 60 seconds while subscribed, and falls back to diffing the listing every 10 seconds when the stream drops, retrying the subscription with a delay that starts at the poll interval and doubles up to 300 seconds.
  It subscribes through the herdr skill's event-stream client, `skills/herdr/scripts/herdr_lib/events.py`, which the agent-fleet library imports from the sibling herdr skill.
  A closed pane, an exited pane, a closed workspace, and an agent herdr released are each reported gone with that reason (`closed`, `exited`, or `released` with the final status when herdr gives one), and any other event rereads the listing.
  A seat that only the listing lost, with no closed, exited, or released event, is reported gone after `hang_watch.miss_ticks` consecutive listings without it, the same count the daemon uses, so one incomplete listing never drops a live seat.
  It runs for a bounded lease (default 30 minutes) from a systemd user timer that re-arms it, reconciles against the live herdr listing at start, maps a new seat to a captain by workspace, updates the hang watch list through `fleet-monitor-policy watch`, and logs each change to the event log.
  While herdr is unreachable it keeps the last known seats and resumes when the listing returns.
  It holds the fleet's instance lock, `~/.local/state/fleet-monitor/<fleet>/seat-watch.lock`, for the whole lease, taken without waiting through the same lock helper as the daemon's `daemon.lock`.
  A watcher that finds the lock held writes nothing, prints `Error: another seat-watch already watches fleet <fleet>; this one exits without watching (<reason>)` to standard error, and exits 3; it exits 0 after a lease and 1 on a bad fleet name or policy.
- Hygiene counter, `repo-hygiene`: for each declared repository, counts branches with `git for-each-ref refs/heads` and worktrees with `git worktree list`, compares them with a cap (from `quartermaster.hygiene` in `--fleet` mode, default 20 each), and prints YAML with an over-cap flag, run from an hourly timer; it exits 0, 3 when a repository is over cap, or 1 when a count fails, and skips linked-worktree checkouts under `repos/`.
  In a work root whose fleet configuration has a `meta` block, the repositories it counts are the children of [Inventory](meta-repos.md#inventory) instead of `repos/<name>/`, so a child's worktrees in any layout count against its cap; a child that is not initialized is a count that fails, with a pointer to the `sync` recipe.
  The counter loads each work root's configuration with the `--fleet` name, and a configuration it cannot load is an error, exit 1.
  It is read-only, and kickoff's per-repo hygiene counts use the same library.
- Event log writer, `event-log append`.
- Hang watch: folded into the fleet-monitor daemon as described there, with the captain-keyed watch list and its writer, multi-captain instances through the `captains` list, miss handling, and batched wakes limited to one per captain per interval.
- Quartermaster wake instance: a daemon instance with a `quartermaster` object and a duty `schedule` in policy.

Specified here only as interfaces (inputs, outputs, and home), and built outside this skill:

- Heavy-run lock, a tool the captain calls directly, with an expiring lease and a holder identity.
- Budget ledger and pace check.
- Host change runbook helper.

The interfaces are in the quartermaster interfaces reference.

## No-Idle Protocol

Traces To: R-FLEET-030, R-FLEET-031, R-FLEET-035, R-FLEET-044, R-FLEET-045, R-FLEET-046, R-FLEET-047, R-FLEET-048, R-FLEET-049, R-FLEET-050, R-FLEET-051, R-FLEET-052, R-FLEET-053, R-FLEET-054, R-FLEET-055, R-FLEET-056, R-FLEET-057, R-FLEET-058, R-FLEET-059

This section specifies how a captain or the quartermaster never ends a wake idle, how the daemon checks the outcome of each review wake, and how notional work is bounded by backends and budgets.
Wake triggers follow [Backend Capacity](backend-capacity.md#wake-triggers), and the outcome protocol checks delivered wakes only while the fleet is below its minimum and not full.
A captain could acknowledge a wake and return to idle, the daemon would wake it again on the next cycle with no escalation, and nothing handled a captain that stopped responding to wakes at all.
The decisions behind the protocol are recorded in Design Decisions at the end of this section.

### Rule and Single Home

The no-idle rule (R-FLEET-044, R-FLEET-045, R-FLEET-046) binds captains and the quartermaster, and does not bind workers.
Its full wording lives once, as a "No idleness" rule in `skills/agent-fleet/SKILL.md`, and the wording is part of the skill's code-side change and is not restated here (R-FLEET-047).
The daemon's default prompts carry a short form that points to the skill's rule:

- the default backlog and running review content in applicable wakes;
- the violation reminder carried in the next captain wake;
- the kickoff seed text for a new captain, which carries the new text;
- the example `AGENTS.md` in the skill's references.

A `prompt.*` policy key that is already set keeps its old text, and an upgrade note in the skill says that the old text stays until the key is cleared with `fleet-monitor-policy set prompt.<key> ''`.
The policy schema has one prompt key for it, `prompt.no_idle_violation` (string, default empty), which overrides the violation prompt's body the same way the other `prompt.*` keys do.

A captain's valid outcomes on a `backlog-review` wake are the three in R-FLEET-044.
Directed sources for a refill are operator decisions in the decision log, open issues, approved plans and specifications, and review findings on the captain's own work; a captain never invents directed work (R-FLEET-045).
Notional work is a board task tagged `notional` (`tags: [notional]`), with a `budget:<pool>` tag as well on every cloud notional task, whose title and output say so, whose output lands as a separate branch, draft, or report, and which the captain closes or hands over at once when a directed task arrives (R-FLEET-046).
A `blocked: need direction` card is a decision-log card whose question starts with that phrase, opened by the captain as requester and escalated to the admiral and the operator.

### Outcome Checks

Traces To: R-FLEET-048, R-FLEET-050

The daemon records an outcome check only for a delivered captain wake while the fleet is below its minimum and not full, or for a quartermaster or admiral duty wake.
A fleet that reaches its minimum or becomes full clears its captain check without a miss.
Captain checks live in `state.yaml` under `outcome_checks`; duty checks live separately under `quartermaster.outcome_checks` and `admiral.outcome_checks`, keyed by actor name.
Each check retains its wake reason, wake time, due time, and applicable board digest across restarts, and an admiral holding several duties keeps their checks separate.
The window is the policy key `no_idle.outcome_window_minutes` (integer, minimum 1, default 10, optional, and the whole `no_idle` mapping is optional), and the due time is the wake time plus the window.
All qualifying captain wakes share one ladder; quartermaster and admiral duties have independent ladders, recorded with reasons `duty` and `admiral-duty`.
An acting captain whose name is the admiral skips self-escalation and reaches the operator directly on the second miss.

At the first tick at or after the due time, the daemon decides the check in this order:

1. If a visible outcome exists, record it and reset the ladder.
2. Otherwise record a miss and take the ladder's next rung.

A miss is written once per outcome window and never per delivery attempt.

The visible outcomes for a captain are read live, never from the captain's own claim:

- Board change: the digest of the board's task ids, statuses, and assignees differs from the digest taken at the wake.
  A dispatch changes an assignee or status, so it is a board change.
- Notional-work entry: a board task tagged `notional` was created after the wake.
- Blocked card: a decision-log card in the captain's fleet log, whose question starts `blocked: need direction` and whose requester is the captain, was created after the wake.
- Reaching `gates.min_other_agents_working` or becoming full clears the captain check without collecting a miss.

The visible outcome for either duty recipient is one line that recipient writes itself with the event log writer, `event-log append`, in this exact form:

```text
OUTCOME <recipient name> duty=<wake id> kind=<kind>
```

- `<wake id>` is the identity in the delivered wake, independent of content placement.
- `<kind>` is one of `acted`, `escalated`, or `none-needed`, a closed set.
- A line counts only when it has this form, names the wake id of the wake being checked, and was written after that wake.
- `none-needed` counts only for a duty wake that carried no flag needing action; a duty wake that carried a flag needs `acted` or `escalated`, and a `none-needed` line for it is not an outcome.

A quartermaster duty wake is flagged when any duty result it carries reports a flag needing action, or a due result is missing or stale.
The daemon reads the flags from the result files' own fields, and never from the quartermaster's claim:

- Budget pace check: the [Check-In](fleet-budget.md#check-in) result has one entry per pool under `pools`, with a `flags` list.
  For the existing duty-result reader, a flagged pool also carries `flag`, the first item in `flags`; a pool with no flags omits `flag`.
- Hygiene count: a repository entry with `over_cap: true`.
- Hang watch: a stalled or missing captain, shown by the captain entries the daemon writes to `wake_log.yaml` in the same tick as the duty wake, which carry a `stall-likely` or `blocked` reason for the captain's watched agents, or a `watch-miss: <name>` warning, or a `hang-batched` warning, which marks `stall-likely` or `blocked` reasons batched while the hang window is closed, so a stalled captain batched on that tick still flags the duty wake.
- Missing or stale result: a `<duty>: missed` warning in the tick's `wake_log.yaml` entry.

The check fails open toward flagged: an unknown `flag` value, an `over_cap` that is not a boolean, and a result file that is unreadable or malformed each count as a flag.

The daemon never writes this form, so its own lines (`REVIEW-WAKE`, `CHECKED`, `MISS`, `METER`, `DEGRADED`, and the others) never count as a quartermaster's outcome.

Because the check runs in the daemon and reads the board, herdr, the decision log, and the inbox, an admiral holding the quartermaster duties never judges its own misses.

### Wake Identity

Traces To: R-FLEET-065

Allocate a unique wake id before rendering or choosing delivery form, using a UTC timestamp and a collision-resistant suffix.
An inline wake carries `Wake id: <wake id>` in its body; a long wake also uses that id as its filename stem and in its pointer.
The same id is the `duty=<wake id>` of the quartermaster's `OUTCOME` line.

The captain echoes the id with one mechanism: it appends `ACK <captain> wake=<wake id>` to the fleet event log with `event-log append`.
An `ACK` is an acknowledgement for the audit trail and is never an outcome, because outcome checks are evidence-based, read live from the board, herdr, the decision log, and the inbox (Outcome Checks), and a captain's own claim never counts.

A retry reuses the id.
A retry is triggered only by an ambiguous send, which is a `herdr_send.py` timeout (exit 124) or any result the sender cannot classify as delivered or not delivered.
An ambiguous captain send keeps `pending_wake.<actor>` in `state.yaml`; resource and strategic sends use `quartermaster.pending_wake.<actor>` and `admiral.pending_wake.<actor>` respectively.
Each entry retains the same wake id, reason set, `ambiguous` flag, first-attempt time, delivery form, and file path when present; migrated three-field records infer their historical file form.
A retry matches the reason set saved with that actor's entry, so another role or a temporary replacement actor cannot reuse or erase its pending wake.
Startup reconstructs unresolved IDs from all three active pending maps.
A legacy entry without a saved reason set migrates with the existing `pending_reasons` only when one operational role unambiguously owns it.
An uncertain legacy entry stays in `legacy_pending_wake.<wake id>` with its original metadata and actor, and its ID remains unresolved and protected until an ACK; the daemon never guesses a retry role.
Retained legacy metadata does not reconstruct unresolved IDs on later restarts, so an acknowledged legacy delivery stays resolved after its ACK leaves the retained event history.
The next attempt resends that id, retaining the same logical wake identity and, for file delivery, the same filename, and writes `REVIEW-RETRY <captain> <wake id>` in place of `REVIEW-WAKE`.
A clean not-delivered result stays a first delivery: the daemon applies the file lifecycle when a file exists, the next attempt may write a new id, and `REVIEW-WAKE` is written only when the wake lands.
A pending wake is dropped when it lands or when a different reason set supersedes it; an ambiguously delivered file remains retained until its pointer is reconciled or acknowledged.
A captain name or work-area change also discards that captain's pending retry while keeping its old ID unresolved; resource and strategic pending maps remain independent.
Outcome checks and ladder windows count one wake per id, so a retried id never opens a second window or a second miss.
A stalled prompt is not a trigger, since it cannot be detected, and a `WAKE` left in the input box is the existing `input-not-empty` deferral.
A captain that sees the same wake id twice treats it as one wake.

### Deferral and Inert Wakes

Traces To: R-FLEET-048, R-FLEET-049

Deferral, covered by the wake preconditions in the Fleet Monitor Daemon section and added to here:

- The daemon does not prompt a pane whose input box is not empty or cannot be verified: the tick is a skip logged in `wake_log.yaml` as `input-not-empty` or `input-unverified:<why>`, and the daemon retries on the next tick without consuming the cooldown.
- Herdr exposes `focused` on each pane and no input-recency field, so the daemon defers on the input box check and not on focus alone, and it records `focused` in the log entry for information only.
- A deferral is never a captain miss: an outcome check opens only when a wake is delivered, so a deferred wake has no window, and a draft that stays for `prompting.stuck_input_ticks` ticks goes to the operator through the existing `stuck-input` card.

Delivered-but-inert wakes are judged by evidence, never by pane status:

- Outcome checks use only the work evidence defined in Outcome Checks: a board change or dispatch, a notional-work entry, a blocked card, reaching the minimum, or the quartermaster's own `OUTCOME` line.
  Pane status, including a pane that reads `working`, is not an outcome.
- A pane that shows a rate-limit or capacity screen, or `working` with no evidence across windows, therefore takes misses on the ladder like any other wake with no outcome.
- An approval dialog is a `blocked` state: the captain's wake is skipped as `captain-blocked`, a pane `blocked` for one outcome window continuously is hung under the Escalation Ladder and goes to the operator by card, and the daemon never answers the dialog (R-FLEET-035, R-FLEET-036).

### Escalation Ladder

Traces To: R-FLEET-049, R-FLEET-050, R-FLEET-051, R-FLEET-064

The daemon writes these event-log lines through the event log writer, each a single printable line, which together are the ladder's only state:

- `REVIEW-WAKE <captain> <reason> <wake id>` when it delivers a review wake or a duty wake;
- `CHECKED <captain> <reason>: <outcome>` when a check finds a visible outcome, with `<outcome>` one of `board`, `notional`, `blocked-card`, `motion`, or `quartermaster-line` (the quartermaster's own `OUTCOME` line, which keeps its own name so the two writers never share a form);
- `MISS <n> <captain> <reason>: <rung>` when a check misses, with `<n>` the miss count and `<rung>` one of `reprompt`, `admiral`, or `operator`.

The miss count is the number of `MISS` lines for that captain since its most recent `CHECKED` line, read back from the event log, and there is one count per captain across all review reasons, including the reminder carried as content.
At each event-log rotation, the writer carries each ladder's newest `MISS` or `CHECKED` line, one per captain ladder and one for the quartermaster ladder, forward into the new live log, so pruning rotated files by `backups.keep` can never restart a ladder lower.
A carried line keeps its original timestamp and original text, followed by the suffix `carried-from <backup name>`, where `<backup name>` is the file name of the rotated log it came from; a line carried again has its suffix replaced by the newest backup name.
The carried lines are written first in the new log, under the same lock as the rotation, and a reader treats a carried line exactly like the original after removing the suffix.
The daemon ignores `REVIEW-WAKE` lines when resuming and reads the newest `MISS` or `CHECKED` line for that ladder, carried or not: a `MISS` resumes the count from its recorded `<n>`, and a `CHECKED` means the ladder was reset; the count never restarts lower than the last recorded rung.

The captain ladder, by miss count `n`:

1. `n = 1`: attach the firmer no-idle reminder and the missed outcome to the next captain wake of any reason.
   It is content, not a reason, and follows that wake's cadence and delivery preconditions.
   No second window runs before this reminder is delivered.
   Delivery writes its `REVIEW-WAKE` line and starts the second window from the delivery time, on the same ladder.

2. `n = 2`: if the captain's `admiral` and `admiral_inbox` are set, send the captain, wake reason, and missed windows to that admiral under [Safe-Send Integration](#safe-send-integration).
   A failed notification stays visibly pending and is retried; the next missed window still reaches the operator rung.
   If `admiral_inbox` is not set, take the operator rung instead (R-FLEET-051).
3. `n >= 3`, or at any miss when the captain's pane is hung or unreadable: alert the operator.

A captain or quartermaster pane is hung or unreadable when herdr reports it `blocked` or `unknown`, or a read of the pane fails, continuously for one outcome window.
The daemon tracks this in its own memory only and writes no state file for it (R-FLEET-019), and it does not use the stall hash for captains.

A captain pane hung or unreadable for one outcome window with no outcome check open, because no wake has been delivered yet (for example a captain stuck at a first folder-trust dialog), takes the operator rung too, unless the captain is missing, which has its own card below.
Before it acts, the daemon writes the rung's line `MISS <n> <captain> hung-unwoken: operator`, counted like any `MISS`, once per episode.
It then opens the `no-idle:<captain>` card with a question saying the pane was blocked or unknown before any delivered wake, and opens an outcome check with the reason `hung-unwoken` that holds the episode, so the ladder above decides later windows, the card stays one per episode, and a visible outcome closes it.
The check is stored as soon as the `MISS` line is written, whatever the card's result, so a failed card add is logged as an error and retried on each later tick until it opens, and the episode stays open meanwhile.
A retry writes no further `MISS` line and does not climb the ladder, so the episode's one `MISS` is the line written before the first attempt; later windows still take their misses as the ladder above decides them.
The retried card keeps the before-any-delivered-wake question, even when the pane has since unblocked.

A captain that stays missing, meaning not found by name in its workspace, for one full outcome window raises one operator alert per episode, whether or not an outcome check is open, because no wake is delivered to a missing captain and so no check opens.
The alert takes the same routing as a hung pane: the operator card below, keyed `captain-missing:<captain>`, with no admiral step first.
The card fires at the first full window regardless of backoff, because the daemon caps its retry interval for a missing captain at the outcome window, and it re-fires every `no_idle.missing_captain_refire_hours` (integer, minimum 1, default 4) while the episode stays open, as a new card keyed `captain-missing:<captain>:<k>` with `<k>` counting the re-fires, each with its own notification.
Its question and the `captain-missing` `wake_log.yaml` entry both name the cause and remedy: `herdr agent name <name> not found in workspace <id>` (for example, herdr relaunched and dropped agent names); run `herdr agent rename <pane> <name>` on the captain's pane, or update `captains[].name`.
The daemon checks once at start, and caches in memory, that `herdr agent rename --help` exits 0; when it does not, the card and the wake say to restart the agent under that name instead of the `herdr agent rename` remedy.
Backoff ticks count toward the window, finding the captain ends the episode and closes the card the way a visible outcome does, and the episode window is kept in the daemon's memory only (R-FLEET-019), so a daemon restart restarts it.

The operator alert opens one decision-log card in the captain's fleet log, keyed `no-idle:<captain>`, with the captain's name, the wake reason, and the miss count in the question, a recommendation to inspect the captain, and the silent default that the daemon keeps checking and closes the card itself when a visible outcome appears.
The daemon runs the decision-log CLI the way it does for `stuck-input`, with `--fleet` and `AGENT_WORK_ROOT` set to the captain's work area and `DECISION_LOG_FILE` removed from its environment.

The quartermaster ladder, by miss count `n`:

1. `n = 1`: deliver a duty wake with the reason `no-idle-violation` through [Safe-Send Integration](#safe-send-integration).
2. `n = 2`, or at any miss when the quartermaster's pane is hung or unreadable: alert the operator by writing an alert file to the quartermaster policy's `operator_inbox`, the existing operator path, and by running `urgent_push` only where the policy already uses it for a real emergency.
   The alert names the quartermaster, the duty wake id, and the miss count, and no decision-log card is opened for it.
   Every operator alert file carries a key, as `Key: <key>` on its first line and in its file name, which is the key with each `:` replaced by `_`, then `_<episode start stamp>.md` (a colon-free UTC stamp such as `20261212T100000Z`); the quartermaster's key is `quartermaster-alert:<quartermaster name>:<episode start stamp>`, and its `NOTIFY` lines use that key.
   Strategic duty alerts use `admiral-alert:<admiral name>:<episode start stamp>` instead, so simultaneous resource and strategic alerts from an admiral holding both duties keep separate files.
   The daemon writes one alert file per escalation episode, from the miss that reaches the operator until the next counted `OUTCOME` line, and not one per window.

A quartermaster pane hung or unreadable for one outcome window with no outcome check open, because no duty wake has been delivered yet, takes the operator rung too.
The daemon writes `MISS <n> <quartermaster> duty: operator` once per resource episode (`admiral-duty` for a strategic episode), writes the operator alert file, which says the pane hung before any delivered duty wake in place of a wake id, and opens a duty check that holds the episode.
A later duty wake joins that check, and the quartermaster's `OUTCOME` line for it ends the episode, as for any duty check.
An alert file that cannot be written is logged as an error and leaves the check marked not alerted, and the daemon retries it on each later tick until it is written, writing no further `MISS` line for the retry; the retried alert keeps the hung-before-any-wake wording while the check has no duty wake.
Each such alert names the miss count of the `MISS` line it follows, so the alert and the event log agree.

A quartermaster's misses end with the operator, and no rung follows.

Every rung writes its `MISS` line before it acts, and a visible outcome resets the ladder by writing `CHECKED`.

#### Captain Lookup Order

The lookup is the ordered procedure below, and the fallback after it is its third step.
The daemon finds a captain's seat in this order and stops at the first step that finds it:

1. Herdr agent name in the captain's workspace.
   The workspaces are matched by label: the policy key `captains[].workspace_label` (list of strings, optional) names them, and the daemon resolves each to a workspace id with `herdr workspace list`, comparing the `label` field case-insensitively, and searches every one ([Captain Workspace Lists](fleet-config.md#captain-workspace-lists)).
   A workspace id is valid only within one herdr server lifetime, so `captains[].workspace_id` is used only when no `workspace_label` is set.
   A seat whose herdr agent name equals `captains[].name` is the captain.
2. The remembered anchor.
   After every name match, the daemon records the anchor in its own `state.yaml` under `seat_anchor.<captain>`, which is daemon state and not a roster of seats (R-FLEET-019): `server_instance`, `pane_id`, `terminal_id`, `kind`, `cwd`, and `session` (the seat's `agent_session.value`).
   The anchor identifies the captain only when a seat in the listing matches all of `pane_id`, `terminal_id`, `kind`, and `cwd` and the recorded `server_instance` equals the current one; any server change voids the anchor.
   The server instance is the process id of the process listening on the socket that `herdr status --json` reports as `server.socket`, joined with that process's start time, as `<pid>:<start time>`; herdr 0.9.5 reports neither a pid nor a start time itself, so the daemon reads them from the operating system (on Linux the socket owner and `/proc/<pid>/stat`).
   `session` confirms the anchor and is not a key: a session that differs on a matching anchor means the same pane has a new session, for example after `/clear` or a restart, so the seat is still the captain, and the daemon logs a `captain-session-changed` warning and records the new session and is not treated as missing.
3. The fallback below, over the tab label, terminal title, and pi session name.
4. Missing.

Fallback lookups exclude seats whose kind is a worker kind, meaning a kind whose agent-kinds data sets the optional boolean `worker_only` (default false), and they strip control characters and spinner glyphs from a title before matching.
The stripped set is every Unicode control character, then leading characters from the Braille patterns block (U+2800 to U+28FF), the quadrant circles (U+25D0 to U+25D3), the dingbat asterisks and stars (U+2722 to U+273D), and the middle dot (U+00B7), with the whitespace between them.

#### Captain Lookup Fallback

When no seat in the captain's workspace has a herdr agent name equal to `captains[].name` and the anchor does not identify it, the daemon looks for the captain by a case-insensitive match of `captains[].name` against these sources, in this order, and uses the first source that matches any seat of the captain's workspace:

1. The seat's herdr agent name.
2. The seat's tab label: the `label` field of `herdr tab list`, joined to the seat by `tab_id`.
3. The seat's terminal title: the `terminal_title_stripped` field of `herdr agent list`, matched whole.
   For a seat of kind `pi`, the session name segment of that title also matches: pi sets its terminal title to `<app title> - <session name> - <cwd basename>` when the session has a name (set with `pi --name`), and the app title is `π` unless pi is configured otherwise.

Neither herdr nor pi exposes a pi session or thread name separately: herdr's `agent_session` holds only the session's id, and pi shows the name only in the terminal title, so there is no fourth source.

The outcome is decided on the matches within the one source that matched:

- Exactly one matching seat: it is the captain.
  A fallback match delivers the wake normally and adds one warning line to the wake naming how it matched and the remedy, for example `captain matched by tab label, not agent name; run herdr agent rename <pane> <name>`.
- No matching seat: the captain is missing.
- More than one matching seat: the captain is treated as missing, the `wake_log.yaml` entry and the operator card carry the warning `ambiguous-captain: <n> matches`, and the daemon never guesses.

The fallback applies only to captain lookup and not to watch lists, which stay keyed by herdr name or pane ID.

The wake asks the captain to repair names with herdr commands, under these rules:

- A captain found only by fallback: the wake carries an instruction for the captain to run `herdr agent rename <its pane id> <captains[].name>` in this wake, with the exact pane id filled in.
- A watched worker seat missing by name (a `watch-miss`), or a seat matched only by fallback where one is reported: the wake lists each with its fix.
  When the daemon can identify the pane by the same case-insensitive tab label, terminal title, and pi session name rules, with exactly one match, the fix is `herdr agent rename <pane> <name>`.
  Otherwise the fix asks the captain to find the pane and either rename it or update the watch list with `fleet-monitor-policy watch`.
  This pane identification only suggests the rename, and it never adds the pane to a watch list, so the fallback stays limited to captain lookup.
- A captain not found at all cannot be asked, so it stays on the operator card path above.
- Every value in these lines comes from herdr and passes through the wake's `one_line` renderer.
- Fixed names end the instruction: the next tick finds the names and the lines are no longer written.

#### Seat Name Restore

Traces To: R-FLEET-213

The daemon keeps the anchor of step 2 under `seat_anchor.<name>` for every seat of a captain, not only the captain: the captain, its watched names, and the agents in the fleet configuration of its work area.
A seat other than the captain is anchored whenever exactly one seat in the listing has its herdr agent name, in any workspace, and its anchor is refreshed and its server instance read under the same rules as the captain's.
A state file that still holds the former `captain_anchor` map is read as `seat_anchor` and saved under the new key.

Before each captain's lookup, the daemon checks every one of those names that has an anchor and that no seat in the listing carries, ignoring case.
It considers only unnamed seats, and never a pane that another missing name also matches:

1. When the anchor's `server_instance` equals the current instance, the seat that matches all of `pane_id`, `terminal_id`, `kind`, and `cwd`.
2. Otherwise, as after a herdr restart, which voids the anchor for lookup, the seats whose `kind` and `cwd` equal the anchor's; when more than one does, the one whose pane id equals the anchor's `pane_id` breaks the tie, and with none of them carrying that id the tie stays unbroken.

Exactly one seat is renamed with `herdr agent rename <pane> <name>`, the daemon treats it as named for the rest of the tick, and the captain's wake warns `seat-name-restored: <name> on <pane> by <anchor | kind and cwd | kind, cwd, and pane id>`.
No seat, more than one with no tie broken by pane id, a pane two names claim, a failed rename, or a herdr without `agent rename` is reported once per episode as `seat-name-unrestored: <name>: <why>`, in the captain's next wake and as one fleet event-log line; the daemon never guesses, and the episode ends when the name is listed again.
The daemon tries on every tick, so its first tick after start restores names lost while it was down.
Every tick, before that check, the daemon drops the `seat_anchor` entry of any name no seat in the listing carries when the anchor's `server_instance` equals the current instance and its `pane_id` is at its shell prompt under the fallback rule of the hang watch; the agent has exited, so no seat remains to restore, and a stopped seat leaves no anchor behind.

### Optional Hierarchy and Role Resolution

Traces To: R-FLEET-030, R-FLEET-031, R-FLEET-051, R-FLEET-098, R-FLEET-146

A captain's policy entry may set `captains[].quartermaster` and `captains[].quartermaster_inbox` for resource requests, and `captains[].admiral` and `captains[].admiral_inbox` for priority and missed-outcome escalation.
Each name matches `[a-z][a-z0-9_-]{0,31}`; each inbox is an absolute path.
The policy requires each name and inbox together or neither, and `fleet-monitor-policy set` writes a pair in one call.
A partial pair is refused without changing the file, with an error naming both keys and the corrected command.
The inbox is not inferred from the layout or from running agents.

The top-level `quartermaster` object identifies the resource agent.
The top-level `admiral` object identifies the strategic agent and requires `name`, `inbox`, `operator_inbox`, and `urgent_push`; it also accepts `work_area`, `workspace_id`, `worker_workspace_id`, `workspace_label`, and `worker_workspace_label`.
When `captains` is empty, the first three optional location fields become required to derive the admiral's acting-captain entry.
The admiral block also accepts `hygiene` and `event_log`, so one agent can be the admiral with no quartermaster block; these settings are read from the quartermaster block when one is configured, and key paths written `quartermaster.<key>` in this specification mean that block.
When a quartermaster is configured, it is a different agent from the admiral; a policy naming one agent for both is refused with `$.admiral.name: omit quartermaster; the admiral covers its duties`.
Resource authority resolves to `quartermaster.name` when set, then the one quartermaster name shared by the captain entries, else the configured admiral, which is the default.
An explicit legacy `quartermaster_captain` designation remains accepted, but a lone captain has no implicit resource authority.
An admiral holding timed quartermaster duties uses its own identity, with resource-duty state kept separately under `quartermaster` in daemon state.
Unless a quartermaster is configured, the admiral holds backend registry changes, non-money grants, and timed infrastructure checks, keeping priorities and resource moves in separate records.
With no captain, the admiral acts as captain for that fleet.
With neither quartermaster nor admiral, allocations stay configured, nothing is redistributed, and requests go to the operator.
No authority is inferred from the number of configured fleets or running seats.
Money, hard caps, allowances, reserves, reset-eve windows, and the other operator-only actions remain with the operator.

Outcome checks stay in the daemon; the captain ladder skips the admiral rung when no separate admiral is configured.

### Backend Capacity and Registry

Traces To: R-FLEET-052, R-FLEET-053, R-FLEET-054, R-FLEET-055, R-FLEET-137, R-FLEET-140, R-FLEET-141, R-FLEET-142, R-FLEET-143, R-FLEET-144, R-FLEET-145

The host-wide backend registry (local and cloud entries, `notes`, and `lane_limits`), `fleet_backends.py` management tool, agent local-versus-cloud classification (`backends.local_backend`), dispatch-wake `Backends:` section, and cross-fleet `usage` capacity view are specified in [Backend Capacity](backend-capacity.md).
They moved there from this section to keep this document within the repository line limit.

### Budget Allowance Policy

Traces To: R-FLEET-056, R-FLEET-057, R-FLEET-058, R-FLEET-059, R-FLEET-098, R-FLEET-099

The policy key `budget` is an optional mapping holding the fleet budget: the fleet's budget settings and its pools.
It is the one home of every budget setting; no role block holds one.
A policy that still has a `budget` mapping under `admiral` or `quartermaster` fails validation with an error naming that key and the top-level `budget` keys to move its values to, so a non-default value is never dropped without notice.
Its keys are:

- `over_pace_percent`: integer, minimum 0, default 5; the points above the mark at which a pool counts as flagged over pace, read by both the notional-work gate and the budget pace check.
- `behind_pace_percent`: integer, minimum 0, default 15; the points below the mark at which the budget pace check flags a pool behind pace.
- `small_adjustment_max_percent`: integer, minimum 0, default 2; a change to a pool's target up to this many points is the quartermaster's call, and a larger change, money, and hard caps go to the operator.
- `quiet_hours`: mapping, optional, with `start` and `end` as local `HH:MM` strings; an overnight or quiet-hours window in which no notional work opens without a grant.
- `pools`: list; each entry a mapping with:
  - `name`: string, required, unique, matching `[a-z][a-z0-9_-]{0,31}`; the pool's name.
  - `money`: boolean, default false; true for a money pool such as paid extra usage or API credit.
  - `meter`: mapping, required:
    - `command`: list of strings, required; argv, run without a shell, that prints the pool's usage as YAML.
    - `timeout_seconds`: integer, minimum 1; when omitted, the default of [The Watch](fleet-budget.md#the-watch) applies, which is 10 unless every member names one agent kind with its own `meter_timeout_seconds`.
    - `max_age_seconds`: integer, minimum 1, default 1800; the age past which a recorded reading is stale.
  - `allowance`: mapping, optional; the operator's setting, and a pool without it opens no notional work except under a grant:
    - `reserve_percent`: integer, 0 to 100, default 15.
    - `reset_eve_hours`: integer, minimum 0, default 0; zero turns the reset-eve window off.
    - `cheap_models`: list of mappings with `model` (string) and `effort` (string, optional); required and non-empty when an allowance is present.
    - `burn_check_minutes`: integer, minimum 1, default 15.
  - `fleet_override`: mapping, optional; the same keys as `allowance`, each present key lowering the allowance for this fleet.

`fleet-monitor-policy set` refuses a `fleet_override` that raises the allowance: a `reserve_percent` or `burn_check_minutes` below the allowance's, a `reset_eve_hours` above it, or a `cheap_models` entry the allowance does not list.
The effective allowance is each key's more restrictive value, and a fleet override on a pool with no allowance is invalid.
Only the operator changes `allowance` keys; the admiral (or a configured quartermaster) and the captain's small calls never do (R-FLEET-051).

A grant is an entry of `budget.grants`, a list in the policy, and never a decision-log card.
Each entry is a mapping with:

- `id`: string; `<pool>-<granted_at as YYYYMMDDTHHMMSSZ>`, assigned by the grant command, which the event log's `GRANT-START` line cites.
- `pool`: string; the name of a pool in `budget.pools`.
- `amount`: integer, 1 to 100; the percentage points of the pool the grant opens above its baseline.
- `until`: UTC timestamp, `YYYY-MM-DDTHH:MM:SSZ`; the expiry, after which the grant is ignored.
- `models`: list of strings, optional; models that replace the pool's `cheap_models` for this grant.
- `granted_by`: mapping with `role`, `quartermaster`, `admiral`, or `operator`, `name`, the resource agent's name or `operator`, and `pane`, the caller's `HERDR_PANE_ID` or `outside herdr`.
- `granted_at`: UTC timestamp.

`fleet-monitor-policy grant add POOL AMOUNT --until TIME [--models LIST]` appends one entry, `grant list` prints the entries with their `id` and whether each is expired, and `grant remove ID` deletes one.
`TIME` is a timestamp of the forms of [Timestamps](cli-tolerance.md#timestamps) or a duration from now, a whole number followed by `m`, `h`, or `d`, and is stored as a UTC timestamp; `LIST` is comma-separated.
`grant add` refuses an unknown pool, an `AMOUNT` outside 1 to 100, and an `--until` that is not in the future.
`grant list` is open to every caller, and `grant add` and `grant remove` follow the guard below.
`fleet-monitor-policy set` refuses a key under `budget.grants`, so the grant command is the only writer of a grant.
Each `grant add` and `grant remove` appends one line to the fleet event log through the event log writer: `GRANT-ADD <id> <pool> <amount> <until> by <name>` or `GRANT-REMOVE <id> by <name>`.

The guard decides who may run `grant add` and `grant remove`, in this order, and money stays the operator's, so a pool with `money: true` skips step 3 and refuses every pane caller:

1. A caller whose `HERDR_PANE_ID` is unset or empty is outside herdr, which is the operator, and is allowed.
2. Resolve the quartermaster role holder by [Optional Hierarchy and Role Resolution](#optional-hierarchy-and-role-resolution), which defaults to the admiral; with no holder or several conflicting names, no pane caller is allowed.
3. Match the quartermaster role holder against the live `herdr agent list` names without regard to case; reject multiple matches and name their conflicting spellings.
   A caller whose `HERDR_PANE_ID` equals the matched pane exactly is allowed; pane IDs remain case-sensitive.
   When herdr cannot be reached or the name is not a live seat, the guard cannot confirm the seat and refuses.
4. Any other caller is refused with exit code `1` and the message `budget decisions belong to the admiral or configured quartermaster (<name>)`, where `<name>` is the role holder's name, or `the operator` when there is none.

The guard is a protection against mistakes and overreach and not a security boundary: every caller runs as the same Unix user, and a caller can set `HERDR_PANE_ID` to anything.
It is the same kind of check as the `HERDR_ENV` guard of the safe-send gate.

When the gate denies a seat for lack of a grant, its output also carries `grant_command`, the exact command with the pool filled in and `<AMOUNT>` and `<TIME>` for the captain to fill with what it asks for.
The captain sends the admiral (or a configured quartermaster) the seat, pool, reason, and command under [Safe-Send Integration](#safe-send-integration), and opens no decision card.
The role holder decides, and when the existing rules send the decision to the operator, such as money, it routes the decision to the operator through the admiral, and the operator runs the command outside herdr.
With neither an admiral nor a quartermaster configured, it takes the operator rung.

### Meter Reader

Traces To: R-FLEET-059

One meter reader, `skills/agent-fleet/scripts/meter_reader.py` (called `meter-read` here), is shared by the gate, the budget pace check, and the admiral (or a configured quartermaster).
It is Python with the standard library only, like the other fleet tools, and its logic lives in a package with the `_lib` suffix.

`meter-read --fleet <name> <pool>` reads the pool's `budget.pools[]` entry and runs its `meter.command` as an argv list, with no shell, killing the command and everything it started after `meter.timeout_seconds`.
The command prints YAML with these keys:

- `used_percent`: number, 0 to 1000; usage in the window, or an amount as [Windows and Readings](fleet-budget.md#windows-and-readings) states.
- `window_start`: UTC timestamp.
- `resets_at`: UTC timestamp, later than `window_start`.

The reader records each reading as one line in the fleet event log, through the event log writer and without a new state file (R-FLEET-037): `METER <pool> <read_at> ok used=<used_percent> start=<window_start> resets=<resets_at>`, or `METER <pool> <read_at> unreadable: <error>` with a single-line error text.
`read_at` is the reader's own UTC timestamp, read from the clock before the line is written.
The reader writes a `METER` line only when the gate makes a decision for that pool or when the reading differs from the pool's last `METER` line, and not on every tick, so the log is not flooded.
It exits 0 for `ok`, 3 for `unreadable`, and 1 for a bad fleet, pool, or policy.

A reading is unreadable when the command exits non-zero, times out, prints invalid YAML, omits a key, or reports a value out of range.
The most recent `METER` line for the pool older than the pool's `meter.max_age_seconds` is stale and is treated as unreadable, and so is a pool with no `METER` line, such as after a rotation.
The gate and the admiral (or a configured quartermaster) run `meter-read` at decision time, so they do not act on an old line; the `METER` lines are an audit trail and not a cache, and the budget pace check and an external budget ledger can read the same lines later.

The mark is the straight line from `window_start` to `resets_at`: `mark = 100 * (now - window_start) / (resets_at - window_start)`, limited to 0 through 100.
The budget pace check and the gate both take the mark from one shared function, and neither projects from a rate over a short interval, since meters move in whole-percent steps.

### Notional Work Gate

Traces To: R-FLEET-046, R-FLEET-056, R-FLEET-057, R-FLEET-058, R-FLEET-100

Before a captain opens a notional seat, it asks the gate, `fleet-monitor-policy notional-gate <seat-name> --kind <kind> --model <model> --effort <effort> [--pool <pool>]`, which prints YAML with `allowed` (boolean) and `reason`, and exits 0 when allowed and 3 when not.
The gate decides in this order, and the first rule that ends in a decision ends the gate:

The captain declares the seat's facts at gate time, and the gate reads them from nothing else: not from kind data and not from herdr, and the kinds schema does not change.
The captain SHALL open the seat with exactly the facts it declared.

1. A seat whose backend is a readable `local` registry entry (as decided by `backends.local_backend`) is local and is allowed.
   It is allowed only when the backend has room in the fleet's allocation, by the check of [Allocation at Seat Start](backend-capacity.md#allocation-at-seat-start); without room it is denied, naming the allocation.
2. Every other seat (a `cloud` entry, a missing entry, an unreadable registry, no `backend`, or no entry) is cloud and must name `--pool`, a pool that exists in `budget.pools`; a seat with no pool, or with an unknown pool, is denied.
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

The gate runs at each wake, and a running notional seat is also stopped by the captain when a later reading denies it.
The captain keeps notional work labeled and yields it to directed work at once, as R-FLEET-046 requires.

### Budget Records and Watch

Traces To: R-FLEET-101 through R-FLEET-117

The budget record store, the pool window and day lines, the step-aware projections, the five-minute watch, the cost hints, and the changes they make to the Notional Work Gate are specified in [Fleet Budget](fleet-budget.md).
Where that document and the Budget Allowance Policy, Meter Reader, or Notional Work Gate sections above disagree, it is the newer design.

### Design Decisions

Traces To: R-FLEET-019, R-FLEET-030, R-FLEET-044, R-FLEET-045, R-FLEET-046, R-FLEET-047, R-FLEET-048, R-FLEET-049, R-FLEET-050, R-FLEET-051, R-FLEET-052, R-FLEET-053, R-FLEET-054, R-FLEET-055, R-FLEET-056, R-FLEET-057, R-FLEET-058, R-FLEET-059

Each decision below names where the sections above carry it.

- An empty board obliges action: idleness is not allowed, so a wake ends with a refill, labeled notional work, or a `blocked: need direction` card (Rule and Single Home).
  Notional work is allowed only when it is cheap to review and discard and does not tax budget, so cloud-backed seats run directed work only unless an allowance or grant opens them (Notional Work Gate).
- Outcome checks and an escalation ladder: the daemon checks every review wake for a visible outcome within a window of 10 minutes by default, and a miss climbs captain, admiral, then operator (Outcome Checks and Escalation Ladder).
- Seat inference comes from policy, over several backends: local inference comes from several backends, not one, such as two separate servers that each serve local models, and a backend may serve other models too.
  Each backend has its own limits, such as the concurrent requests or threads it can serve, and the fleet policy and registry take those limits into account.
  Several fleets on one host may share a backend, so each captain sees the backend's live load, which includes the other fleets' use, and it is the captain's duty to stay within its share (Local Inference, Backend Registry, Visibility Without Enforcement).
- Captains see the backends and decide: the fleet gives visibility and no checkout mechanism, and the daemon never leases, locks, or refuses a dispatch by backend capacity.
  Captains read what each backend offers and how it is shared, track which of their seats use which backend, and decide for themselves how to stay within the shares (Visibility Without Enforcement, Backend Section in Review Wakes).
- A backend registry, lane limits, and a backend section in wakes: lane limits exist for a backend shared by several hosts that run different fleets, and they are visibility and not enforcement (Backend Registry).
- The rule binds captains and the quartermaster, worded once: workers are not bound, since a worker that finishes reports done and waits and keeping workers fed stays the captain's duty under R-FLEET-010.
  The short form of the rule that the prompts carry reads "No idleness (agent-fleet skill rule): refill the board from directed sources, queue labeled notional work on local seats or within a cloud allowance, or record a blocked card and escalate, in this wake." (Rule and Single Home).
- Operator budgets let cloud seats run notional work: an allowance on each budget pool, with a reserve, a pace gate, a reset-eve window, cheap models, and a burn check, widened by a grant and only lowered by a fleet override (Budget Allowance Policy, Notional Work Gate).
  Money pools, a pool whose meter cannot be read or reads stale, and an overnight burst with no one watching run only under a grant.
  Meters move in whole-percent steps, so pace decisions use the window's straight-line mark and not the hourly rate (Meter Reader).
- The optional hierarchy follows [Armada](armada.md): the admiral holds the quartermaster duties unless a separate quartermaster is configured and acts as captain for a fleet with none, and resources stay configured when there is neither admiral nor quartermaster.
  The resource-duty holder's own missed duties still end with the operator (Escalation Ladder).

These rules also hold:

- Fleet state needs no widening of R-FLEET-019: the backend registry is configuration like the policy, a seat's backend is derived live by matching its kind and model against the policy, and the ladder's miss count is read back from the fleet event log, where the daemon records each review wake and its outcome.
- Reaching the minimum or becoming full prevents a captain outcome miss.
- A captain never invents work, which R-FLEET-045 states beside the no-idle requirement.
- The pace gate and the pace check use one straight-line mark.
  The hourly check keeps flagging pools, and the gate, read at each wake, stops notional work at the day mark minus the reserve and as soon as the pool is flagged over pace.
- The 2 percent small-adjustment rule covers a pool's own target, not inter-fleet shares (R-FLEET-125).
  Allowances, reserves, and reset-eve windows are operator settings that neither the admiral nor a configured quartermaster changes, and a fleet override may only lower them; a grant is made only by the admiral (or a configured quartermaster) or the operator.
- A grant lives in the policy and not in the decision log, because the decision log is not the place for budget tracking; it records who made it instead of citing a ruling.
- The earlier single-fleet captain-as-quartermaster fallback is superseded by the admiral's resource duties in R-FLEET-146 and [Armada](armada.md).
- `fleet-monitor-policy` is the short name for `fleet_monitor_policy.py`, so the tool name is not a conflict.
- One small meter reader lives inside the skill: each budget pool in the policy names the command that prints its usage, the reader runs it within a timeout and records the reading with a timestamp, and the gate, the pace check, and the admiral (or a configured quartermaster) share it.
  A failed command, or a reading older than a configured age, counts as unreadable, meaning no notional work on that pool, and the external budget ledger MAY read the same output later (Meter Reader).

## Board and State Writes

Traces To: R-FLEET-020, R-FLEET-066

The board and the daemon's `state.yaml` are written only through the repository's YAML writer, the in-repository `yaml_lite` dump: the writer dumps to a temporary file beside the target, parses the temporary file back and checks it equals what it dumped, writes the same parsed-back text as the last good copy, and only then renames the temporary file into place, so the last good copy always holds the newest board known to parse and a crash at any step leaves the target or the last good copy parsable.
The last good copy is never written beside the file, because these files often live in a git repository.
It is `$XDG_STATE_HOME/agent-tool-good/<path hash>-<name>`, `~/.local/state` when the variable is unset or empty, where `<path hash>` is the first 12 hex digits of the SHA-256 of the file's resolved path and `<name>` is the file name, so the todos tool, the fleet code, and the daemon find the same copy from the path alone.
Upgrade: older tools kept the last good copy beside the file as `<name>.good`.
A read that finds no copy in the state directory falls back to that legacy `<name>.good`, and the next good write writes the copy in the state directory and deletes the legacy one, so an upgrade loses no good copy and leaves no stray file behind.
The todos tool is the board's writer and is bound by the same rule, so every board write, from the todos tool or from fleet code, goes through the one shared writer with these steps: temporary file, parse back, rename, and keep the last good copy.
The daemon's state writes go through the daemon's writer with the same steps.
No fleet code writes either file any other way.

A board that fails to parse raises one operator card per episode, keyed `board-unparsable:<captain>`, and ends the episode with a recovery note when the board parses again.
While it does not parse, the daemon keeps using the last good copy, kept in the state directory above, and every wake it writes carries the warning `degraded: board unparsable, using last good copy`.
When there is no last good copy, the captain's tick is logged as a skip with the reason `board-unparsable`, and the card is still raised, so a bad board is never silently skipped.

## Daemon Liveness

Traces To: R-FLEET-060, R-FLEET-061

### Heartbeat

The daemon records `heartbeat` (UTC timestamp) in its existing `state.yaml` at the end of every completed tick, with the other cadence timestamps and no new file (R-FLEET-019).
Beside it the daemon records `next_tick_due` (UTC timestamp), the heartbeat plus the sleep it is about to take, which is `tick_seconds` or the current herdr backoff.
The heartbeat's stale threshold is that planned sleep plus one `tick_seconds` of margin, with the sleep counted as at least `tick_seconds` and at most 3600 seconds, the backoff's own cap, so a hung daemon cannot hide behind a far `next_tick_due`.
Without `next_tick_due` the threshold is two tick intervals.
Every check below that calls a heartbeat stale uses this threshold, so a daemon sleeping through a herdr backoff raises `herdr-unreachable` and never `daemon-stale` beside it.
The heartbeat means the daemon is alive and ticking, so a tick that completes with a skip, such as herdr unreachable or a deferral, still writes it, and only a tick that stops mid-run or crashes does not.
Otherwise an unreachable herdr would open a `daemon-stale` alert beside the `herdr-unreachable` one.

`fleet-monitor status --fleet <name>` reads `state.yaml` and the policy's `tick_seconds` and prints YAML with `heartbeat`, `age_seconds`, `tick_seconds`, and `stale` (boolean).
It exits 0 when the heartbeat is no older than the stale threshold, 3 when it is older, absent, or unreadable, which count as stale, and 1 on a malformed fleet name or a bad policy.
At the start of each tick, before it writes the new heartbeat, the daemon compares the previous heartbeat with the clock, and an age over the stale threshold puts the warning `heartbeat-stale: <age_seconds>` in that tick's `wake_log.yaml` entry and in any wake the tick writes.
The wake lists it under `Warnings:`, so a daemon that resumes after a silent gap says so in its first wake.

### Outside Watchdog

The watchdog is `skills/agent-fleet/scripts/fleet_monitor_watchdog.py` (called `fleet-monitor-watchdog`), run by the platform scheduler and not by the daemon, with one scheduled job per fleet:

- Linux: a systemd user template service and timer, `fleet-monitor-watchdog@<fleet>.service` and `.timer`, running every 5 minutes.
- macOS: operator-installed launchd user agents for the daemon, watchdog (300 seconds), quartermaster hygiene (hourly), and seat watch (every 30 minutes), as required by R-FLEET-122.
- Windows: a Task Scheduler task repeating every 5 minutes.
  No Task Scheduler template ships, and on Windows the watchdog is heartbeat-only and says so.

The fleet setup installs the job beside the daemon's unit and, like that unit, does not start or enable it without the operator's choice.

Each run reads `state.yaml` and `tick_seconds` read-only and asks the platform whether the daemon is enabled or active (`systemctl --user is-enabled` and `is-active` on Linux; `schtasks` on Windows, not built).
On a system with no supported query, the watchdog checks the heartbeat only and notes that the daemon-down check is skipped.
On macOS, `launchctl print gui/<uid>/fleet-monitor.<fleet>` is a bounded read-only query (R-FLEET-123).
A successful print with a valid outer service state means loaded: only `running` means running, and every other state, including `SIGTERMed` or an unfamiliar state value, means not running.
A missing job is heartbeat-only with an explicit note; a failed query or malformed answer is unknown and never down.
The launchd daemon template uses `--launchd`, `KeepAlive.SuccessfulExit=false`, and `ThrottleInterval=30`: only errors that normally exit 78 become exit 0 in this mode, after logging the cause; status codes, other failures, instance locking, and signal handling stay unchanged.
Templates invoke Python directly through `/usr/bin/env`, declare PATH including both Homebrew locations, and put stdout/stderr under the fleet state directory; distinct placeholders are rendered from shell HOME, fleet, and XDG values and checked with `plutil -lint` before loading, never expanded by launchd.
All jobs run at load; the watchdog also runs every 300 seconds, hygiene at minute 0, and seat watch at minutes 0 and 30 with its existing 30-minute lease; missed calendar firings coalesce on wake, and scheduled jobs never use KeepAlive.
[Daemon setup](../../skills/agent-fleet/references/fleet-monitor-setup.md#macos-user-agents) owns manual bootstrap, optional login loading, environment matching, status, logs, and stop instructions.
A fleet counts as stale when either holds:

- the heartbeat is older than the stale threshold, absent, or unreadable;
- the daemon is enabled but not running.

A missing heartbeat does not count while the daemon is in its startup grace, so a run in the seconds after the job loads, before the first tick completes, raises nothing.
The grace is the policy key `watchdog_startup_grace_seconds` (integer, minimum 0, optional), set with `fleet-monitor-policy set`, and defaults to two `tick_seconds`.
The daemon's age comes from the scheduler's process ID for it, `systemctl --user show -p MainPID --value` on Linux and the outer `pid` of the `launchctl print` answer on macOS, and `ps -o etime= -p <pid>` for that process's elapsed time.
The grace applies only when the heartbeat is absent or unreadable, the daemon is running, and its age is known and under the grace; the run's report then carries `startup_grace` naming the age and the grace.
A heartbeat that exists but is older than the stale threshold, a daemon that is enabled but not running, and a daemon whose age cannot be read all stay stale at once.

The watchdog raises an alert file and not a decision-log card, in the form of a quartermaster alert, in the fleet's operator inbox, the policy key `operator_inbox` (string, optional, an absolute path; a quartermaster instance's `quartermaster.operator_inbox` serves when the top-level key is absent).
When the policy has neither, the fallback is the first captain's decision log in policy order, as a card keyed as below, run the way the daemon runs the decision-log CLI for `stuck-input`.

On the first stale run of an episode, the watchdog writes one alert file keyed `daemon-stale:<fleet>`, whose body names the fleet, the heartbeat age, and the platform state, with a recommendation to inspect and restart the daemon.
The open alert file is the episode record, so there is no extra state file: the watchdog opens an alert only when no open file for that key exists, and an open file is one whose name starts with the key and does not end in `.closed`.
When a later run finds the heartbeat fresh and the daemon running, the episode ends: the watchdog appends the line `RECOVERED <stamp>` to the alert file, renames it to end in `.closed`, writes `RECOVERED fleet-monitor: heartbeat` to the event log, and sends one recovered notification.
In the fallback case the same happens to the card, closed with the card's `close` command.
The watchdog also raises an alert when the fleet's daemon is running or enabled and the herdr server is unreachable for one outcome window, shown by the daemon's own herdr calls failing, with the `herdr-unreachable` skip in its `wake_log.yaml` entries.
A fresh heartbeat also counts as a running daemon here, so a daemon run outside systemd, or a scheduler query that cannot answer, such as one with no user bus, never suppresses this alert.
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

- the captain's wake carries the warning `malformed-tags: <task id>` when the task is open, and a done or cancelled task is ignored, since it cannot feed the pool or the gate;
- the task does not count as tagged `pool`, so it is not counted against `evergreen.min_units`;
- in the notional gate's running-seat count, an in-progress task with malformed tags on a non-local seat, or with no seat, counts as notional on every pool, so malformed tags can only block.

The task-management tool refuses to write a `tags` value that is not a list of strings and exits with an `Error:` line, so a malformed value reaches the board only through a hand edit.

## Desktop Notifications

Traces To: R-FLEET-063

The [Desktop Notifications](fleet-notifications.md) specification defines the triggers, the notifier module, the policy and environment, and failure handling.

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
- A captain acts on a peer's claim that the operator approved: peer messages are never approval; confirm in the session or by a recorded ruling.
- An agent asks another agent to do an action it was denied: the admiral routes denials to the operator only and never performs them for a peer.
- Workers look done but are stalled (model at capacity, queue waits): read the pane before calling an agent idle, and hash the tail with the kind's `stall_ignore` patterns.
- Hung agents go unnoticed (blocked dialogs): hang watch on every worker by name, with captains sending names at dispatch.
- Herdr loses detection of a kind mid-session: pane-ID fallback, with the captain renaming the entry on relaunch.
- Too many branches or worktrees, or nested worktrees swept into tooling: an hourly hygiene count against a cap, and sibling worktrees only.
- Budget over-pace noticed late: an hourly pace check with same-hour escalation.
- A status note re-asks a ruled item: check recorded rulings first.
- Timestamps ahead of the clock: read the clock before stamping.
- A check result is claimed before it was read: report only results actually read.
- A ruling is claimed without a verbatim operator quote: a ruling is a decision-log answer with `--evidence` (quote, where, when); without it the claim is not an operator ruling, and the caller is recorded for audit only.
- A watch list drifts into a roster: it holds only name-to-captain mappings, and the daemon flags and drops names herdr no longer lists.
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
The captain's kickoff runs the audit defined in [Documented Direct-Herdr Last Resort](#documented-direct-herdr-last-resort), retaining legitimate exceptions visibly and flagging unexplained calls.

## Traceability

Each section above traces to its requirements.
Every requirement from R-FLEET-001 through R-FLEET-076 is covered by at least one specification section.

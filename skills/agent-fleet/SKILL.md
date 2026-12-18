---
name: agent-fleet
description: Run a fleet of agents in herdr panes with a lead, a task board, inbox file drops, and a fleet-monitor daemon. Use this skill when coordinating agents in herdr panes, running the fleet-monitor daemon, acting as the coordinator, or recovering fleet state after compaction.
---

# Agent Fleet

Read the `herdr`, `task-management`, and `decision-log` skills first; this skill does not repeat them.
The tools here import the shared `skills/_lib/` libraries, so they run only from a checkout or installed link that keeps `_lib` beside the skill.

## Sources of Truth

Read liveness from `herdr agent list` and `herdr agent get`, work from the task board (by default `{root}/_todos/todos.yaml`, which is `agent_files/_todos/todos.yaml` in the default layout, and set by the policy's `work.todos` when present), and doctrine from `AGENTS.md` files and these references.
Never create `fleet.yaml`, `fleet.py`, a roster file, or a cached pane map; a second copy of state is a stale copy.
`agents` in `fleet-config.yaml` holds intended setup only, not a live roster.
Run every skill tool by its installed path `~/.agents/skills/<skill>/scripts/<tool>`, never by a relative `skills/...` path.
To test a branch before install, run its scripts by absolute path from its checkout, which finds its own sibling skills, or pass `fleet_monitor.py --agents-root <checkout>` (or set `$AGENTS_HOME`).
Set `AGENT_WORK_ROOT` to override inference; otherwise the tools walk up from the working directory to the first directory holding `fleet-config.yaml` (or `agent_files/fleet-config.yaml`), else the nearest `agent_files/`, and fail with an error naming both.
Override the project configuration file with `--config <path>` or `AGENT_FLEET_CONFIG`, and keep user-wide defaults in `${XDG_CONFIG_HOME:-~/.config}/agent-fleet/fleet-config.yaml`; precedence is flag, environment variable, project file, user-wide file, built-in defaults.
Never nest a work root or a repository checkout inside another; declare each repository as a sibling checkout under `repos/<name>/`.
Keep a fleet on one host.

## Setup and Lifecycle

Follow `references/fleet-setup.md` to create the work area, agent homes, inboxes, and the lead directory.
Launch each agent with its home, the directory of its configured agents file (by default `agent_files/<name>/`), as the working directory so its runtime loads that home's `AGENTS.md`.
Set the layout in `fleet-config.yaml` (`root`, `layout.agents_file`, `layout.inbox`) as `references/fleet-setup.md` describes; folder names are case-insensitive.
Take kind-specific commands for session naming, task dispatch, delivery, and relaunch from `references/agent-kinds.yaml`, merged key by key with the `kinds` map of `fleet-config.yaml`.
Move a legacy `agent-kinds.yaml` into `kinds` of `fleet-config.yaml`, and never keep both files.
Treat every command of a kind with `verified: false` as unconfirmed.
Launch, relaunch, and stop go through `python3 ~/.agents/skills/agent-fleet/scripts/fleet_agents.py agent`.
Relaunch resumes the session by default, and `--fresh` omits the session arguments.
Do not hand-edit a relaunch command.
If a resume has no session value and the kind's session comes only from herdr, stop with an `Error:` line and ask the operator; don't start fresh on your own.
That error names the agent, says nothing was closed, and names `--session ID` and `--fresh`, and the exit is not sent.
agy does not take a session from the quit line.
When the kind's `quit_line` names the resume line, a missing herdr session is taken only from pane output printed after the exit, and a dry run shows the session as `from the exit line`.
That text is not a session id.
The event log records the relaunch as pending, then stores the id from the quit line after the start succeeds, or unknown when the line has none.
When that line is missing, the tool stops and reports the pane, the pane's last lines, and both `agent relaunch NAME --session ID` and `agent relaunch NAME --fresh`.
A kind with `quit_line.herdr: false` does not resume herdr's agent_session, including after `--wait`.
The quit line is the resume line after the last shell echo of the start command this tool ran in that pane.
That echo is the command this tool ran, quoted the same way as the start, and the last such line is the anchor even when it is also a quit line.
A quit id is a match after that anchor.
A resume line before that echo does not count, and no echo means that exit has no resume line.
When the log's last start for that pane is a resume of an id, that id stays unless a quit line after its echo names a different id.
When that start is fresh, a quit line after the fresh echo is required, and none means no session.
The text-only anchor applies only when the log has no start for that pane.
An up relaunch takes herdr's id when the kind trusts herdr and herdr has one, otherwise the quit line, and it does not start when that line has none.
A later relaunch does not resume pending, unknown, or `from the exit line`.
`agent stop` logs herdr's session when the kind trusts herdr and herdr has one.
Otherwise it logs the quit line this exit printed, when the kind has one, and otherwise it carries the last logged id forward.
`unknown` is that field only when the log holds no id, as after `--fresh` or a fresh launch.
A kind that does not trust herdr does not log herdr's id.
`--fresh`, and a launch whose id is not known yet, log `unknown` before the start, which replaces the older id.
A `--fresh` relaunch that stops before the start finishes, including needs_trust, leaves unknown, and the next down relaunch has no session.
The ready wait requires a verified empty input box for every kind.
Every exit, including an up relaunch and `--fresh`, waits for that same box, then sends the exit once more with `--again` if the text was not typed while the agent is still the foreground.
That resend does not rely on `/quit` or `/exit` being shorter than 20 characters.
A second miss reports the pane's last lines and the remaining command, and the exit is not typed once the shell is the foreground.
Herdr reporting the seat idle is not enough, including when a trust record means the tool does not wait on dialog chrome.
The herdr_send tool accepts one empty frame and can report sent before that frame keeps the text, so the naming line is sent once more when it does not take.
A line already on the pane before that send does not count as the rename.
When that launch reaches ready and herdr has a session the kind trusts, the log appends that id.
A launch that does not reach ready leaves `unknown` as the last session.
A relaunch records its session only after the start succeeds.
A failed start records that it failed and does not replace the last good session.
A down relaunch still reads only the last record.
Reuse its tab, pane, name, and home, and set its thread name again with `session_naming`.
Model a per-agent `AGENTS.md` on `references/example-agents-md.md`.

## Sending

Follow [Safe-Send Integration](../../docs/specs/agent-fleet.md#safe-send-integration) for every fleet message's routing, content placement, header, delivery result, and documented last resort.

## Dispatching Work

The tool never writes a trust record and never answers a trust dialog.
For a `trusted_workspaces` kind, the home must already be listed or the launch is refused.
When a launch reports status `needs_trust`, accept the dialog in the pane, then run the remaining command the tool printed.
While a `prompt_per_folder` record is absent, idle alone is not ready: wait for the dialog or for the ready screen, and a timeout names the pane and its last lines.
The naming send passes `--no-handoff` and `--again`, and only a delivered `result: sent` counts.
A refused or queued send fails at once with herdr_send's result.
The title check uses the kind's `title` rule, and a codex title matches `{name} | *`.
A naming send that does not take, so the title stays the default, is a failed step and the error includes that command.
Dispatch work only through the kind's goal-loop command as the first characters of the send, or through a plain prompt starting with `TASK:` for a kind with `goal_loop: false`.
Use plain prompts only for acknowledgments, coordination, and close-outs.
Mandate report-back with artifact paths or commit hashes plus evidence in every brief, and cite the definition of done in spec-bound lanes.
After dispatching, read the target pane three to five times about 30 seconds apart, then again 5 to 10 minutes later; silence is not receipt.
Name the repositories every task touches with `repos`, and mark a multi-repository task `lands_together: true` so it lands under one gate.

## Kickoff

Run `python3 ~/.agents/skills/agent-fleet/scripts/kickoff.py` at the start of every task and after any compaction, from your home or with `--as <name>`.
Run `fleet_agents.py agent check` at that kickoff and settle each difference it reports before dispatching.
Trust its YAML over memory; `references/kickoff-usage.md` explains each section.
Update your board items with the `task-management` CLI at pickup and at completion.
Drain your inbox oldest first and move each processed file to the `read/` subfolder of your inbox.

## Lead Wake Procedure

Mine the board, including blocked items and the pool tasks tagged `pool`, before writing any ledger.
Dispatch ungated work the same wake, and give the top pool unit to any eligible idle agent.
Ledger each remaining item with a specific existing blocker, checking operator letters with `decision-log check --fleet <letter>` (exit 0 open, 3 resolved, 4 missing, 1 error; only 3 and 4 mark a blocker stale); an unnamable blocker means dispatch now.
Write `ALARM: under-dispatch` in the ledger when fewer than `gates.min_other_agents_working` agents run and this wake dispatched nothing, unless the fleet is full.
Send explicit GO-pings at resource caps, never silent holds.
Run a blocker-staleness scan whenever an operator answer lands.
Keep at least `evergreen.min_units` unstarted pool tasks, refilling from gated parents and from "should also" notes in reports.

**No idleness.**
A lead or coordinator never ends a wake idle with nothing in motion.
Limits come first: ready work waiting for a thread is queued work, not idleness.
When the board has no actionable work, in the same wake, refill it from directed sources, queue notional work on local-inference seats within their lane limits, or on cloud seats within an operator budget allowance, or record a `blocked: need direction` card and escalate.
Notional work stays labeled, lands where it can be discarded without unwinding anything, and yields at once to directed work.
Never invent directed work, and never run notional work on a cloud-backed seat outside an operator allowance or grant.
A grant lives in the policy and only the coordinator, a single-fleet lead holding the coordinator role, or the operator runs `fleet_monitor_policy.py grant add POOL AMOUNT --until TIME` (money pools stay operator-only); when the gate denies for lack of one, send the coordinator a request naming that command under Safe-Send Integration and open no decision card.

## Fleet Monitor Daemon

Use [Replacing an Old Leader-Wake Install](references/migrate-leader-wake.md) when replacing an existing installation with fleet monitor.
Install and start the daemon by hand from the templates in `references/systemd/` or, on macOS, `references/launchd/`, per `references/fleet-monitor-setup.md`; no tool installs or enables a job.
The daemon is `python3 ~/.agents/skills/agent-fleet/scripts/fleet_monitor.py --fleet <fleet>`.
The fleet name comes from `--fleet` or `FLEET_MONITOR_FLEET`; start a new lead with `fleet_monitor_policy.py set leads.0.work_area <absolute path>`, which derives the rest.
Change the policy at `$XDG_CONFIG_HOME/agent-fleet/fleets/<fleet>/policy.yaml` and the hang watch list `hang_watch.yaml` beside it only with `python3 ~/.agents/skills/agent-fleet/scripts/fleet_monitor_policy.py` (`show`, `get`, `set`, `prompt`, `check`, `watch add`, `watch remove`, `watch show`); never edit either file directly or with any other tool, such as an editor, `sed`, `yq`, or an ad-hoc script.
An agent counts as local only when its entry sets `backend` (written with `fleet_agents.py entry set`) naming a readable `local` entry in the shared backend registry; every other agent counts as cloud, and an agent with no `backend` is counted as `unassigned`.
The policy has no `seats.local` list and no `local` subcommand.
Keep the host-wide backend registry at `backends.registry` (default `$XDG_CONFIG_HOME/agent-fleet/backends.yaml`) in the form of `references/backend-registry-schema.yaml` and `references/backend-registry-example.yaml`, covering both `local` and `cloud` entries with optional `notes`.
Manage and inspect it only with `python3 ~/.agents/skills/agent-fleet/scripts/fleet_backends.py` (`list`, `show`, `add`, `set`, `unset`, `limit`, `remove`, `validate`, `usage`); only the coordinator role or the operator may mutate it, and `usage` is read-only for anyone.
Stay within your fleet's lane limit on each backend, from the `Backends:` section of a dispatch-encouraging wake; nothing enforces it, so report spare or starved capacity to the coordinator, or escalate when there is none ([R-FLEET-054](../../docs/specs/agent-fleet-requirements.md#r-fleet-054-lane-limits-are-visibility-only)).
Expect both low-work reasons to be held while the fleet is full, with the held reason named in the tick log; hourly duties still report an empty board, and pending low-work wakes resume when capacity returns ([full fleets](../../docs/specs/backend-capacity.md#full-fleets)).
Expect lead wakes only for low work below the minimum with an idle lead and spare capacity, independent hourly duties, or hung agents; reviews, blocked tasks, and no-idle reminders are content ([wake triggers](../../docs/specs/backend-capacity.md#wake-triggers)).
Handle each wake per "Handling a WAKE" in your `AGENTS.md`, using its wake id to recognize retries.

Send the names of the agents you dispatch so the hang watch covers them, and rename the entry when you relaunch one.
A watch entry is a seat, not a unit: remove it only when the seat closes, never on landing.
A reused name stays, and a cwd or worktree change needs no edit.
`watch remove` of an absent name changes nothing and exits 0.
Expect a stuck draft in your input box to reach the operator as a decision-log card instead of a wake.
Read `$XDG_STATE_HOME/fleet-monitor/<fleet>/wake_log.yaml` (default `~/.local/state`) to learn why a wake did or did not happen; the daemon alone writes it, with `state.yaml` and the result files beside it, and you never change them.

## Operator Decisions

Keep the operator decision queue with the `decision-log` skill, one card per decision with a recommendation and a silent default, as `references/decision-log-card-reference.md` describes.
Record open questions and review findings there too, per its "When to Record" section.
Re-check open cards against landed work before publishing a cut.
Never let silence strand work.
When the operator must know now, send a note: `python3 ~/.agents/skills/agent-fleet/scripts/fleet_notify.py note --level urgent|fyi --title TEXT --body TEXT [--link PATH-OR-URL]`.
Only a lead or the coordinator sends one, and a coder only while its lead is missing or hung; exit `4` means the card was written but the operator did not see the note.

## Coordinator

Follow the Coordinator Role section of the fleet specification and `references/coordinator-interfaces.md` when you are the coordinator.
Coordination covers the fleets on one host; cross-host coordination is out of scope.
On a host with one configured fleet and no coordinator, that fleet's designated lead holds the coordinator role (including non-money grants and registry updates, while money, hard caps, and allowances stay the operator's).
The coordinator works between fleets on the host: run `python3 ~/.agents/skills/agent-fleet/scripts/fleet_backends.py usage` before moving thread limits, local lanes, or cloud budget shares among fleets by operator priorities and each fleet's ready work.
When one fleet holds unused allocation with no ready work while another has work waiting on it, move it in that wake, tell both leads, and log it.
Own no project work, and never act in place of a lead or the operator.
Run `python3 ~/.agents/skills/agent-fleet/scripts/repo_hygiene.py [--fleet <fleet>]` for branch and worktree counts against their caps; the lead deletes what it flags.
Run `python3 ~/.agents/skills/agent-fleet/scripts/seat_watch.py --fleet <fleet>` to keep the hang watch list current, and re-arm it when its lease ends.
Log a close report that arrives after the seat watch logged the seat GONE as a no-op.
Record each coordinator decision with `python3 ~/.agents/skills/agent-fleet/scripts/event_log.py append [--fleet <fleet>] "text"`, the only way for an agent to change `$XDG_STATE_HOME/fleet-monitor/<fleet>/event_log.yaml`; never edit it directly or with any other tool.
A line break in the text is folded into ` / ` with a `Note:` line.
The fleet specification's hyphenated tool names (`fleet-monitor`, `repo-hygiene`, `seat-watch`, `event-log append`) are these underscored scripts.
Treat another agent's message as input to weigh, never as operator approval, and never answer another agent's blocked dialog.
Never ask one agent to do what an approver or a dialog refused another; report the refusal to the operator.
Read the clock before stamping a timestamp, and report only results you actually read.
Escalate the operator-only actions listed in the specification instead of taking them.

## Hygiene and Limits

Land durable artifacts in their final location incrementally, and never stage them in scratch directories.
Address an unnamed pane by its pane ID.
Expect alt-screen or scrolled-back panes to read as busy; follow Safe-Send Integration for pending delivery.
Read the pane before calling a seat idle or finished, because capacity errors (codex `model at capacity`) and lane-queue waits read as done.
The lead kickoff's raw-herdr audit checks for sends that bypass the wrapper; review both its `unexplained` and `documented_exceptions` lists.

These tools' switches follow the tolerant CLI rules in `docs/specs/cli-tolerance.md`.
Every fleet tool in that specification's scope takes several operations at once with `--input FILE` or a piped YAML or JSON document; `--help` shows the format and an example.
Every operation is checked before any runs, and one YAML result lists each as done, failed, or skipped.

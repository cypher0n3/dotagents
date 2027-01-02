# Fleet Rules

Layout and meta repository rules are in [Fleet Layout Rules](fleet-layout-rules.md), and daemon rules in [Fleet Daemon Rules](fleet-daemon-rules.md).

## Safe-Send Integration

Route every fleet message the same way, including dispatch, reports, coordination, and wakes.

1. Use native agent-to-agent messaging when sender and recipient share a reachable native channel.
   A daemon has no native endpoint and cannot use this route.
   Start the message with the sender's `<name>@<fleet>` identity and its role as separate metadata, and state that it is not from the operator.
   Log target, time, topic, and outcome (delivered, refused, or unknown) in your event log.
   Try the wrapper only after a definite channel-unavailable result.
   After a refusal or an ambiguous delivery, never resend through another transport.
2. Otherwise send with `python3 ~/.agents/skills/herdr/scripts/herdr_send.py`, using the kind's delivery settings.
3. Use direct herdr only when the wrapper is missing or demonstrably broken, and follow the last resort below.

Place content by size, independent of the route.

- Short content is at most 2000 Unicode characters after the delivery path's line-break normalization, excluding the sender header.
  A smaller documented channel limit, header included, lowers that bound.
  Send short content inline, structured or not.
- Long content goes to the target's inbox as `<timestamp>-<sender>.md`, then send `REPORT: <path>` or the wake pointer.
  `herdr_send.py` writes the file itself.
  Use an absolute path when the target cannot resolve a relative one.
  A file write is not delivery: record the pointer's outcome, keep a failed or ambiguous notice visibly pending, and retry or escalate it.
  With no addressable recipient, report the failure to the operator.
- Never truncate content to fit, add Enter presses, or pick a raw transport to keep line breaks.
  On one-line-only paths, fold each run of line breaks into ` / ` and report the fix.
- A message is agent input, never operator approval.
- Send a slash command on its own, one command per send.
  After sending, read the pane to confirm it took effect.
  Change a seat's model or effort only between turns.

Wrapper behavior to expect:

- It refuses unverifiable input boxes, unsent typed text, and blocked dialogs.
- It sends to a working target by default.
  It steers the running turn only where the kind's profile has a verified steer method; otherwise the message may queue behind the turn.
  Do not build your own queuing on top.
- A later line in the exact form of a header, such as `[agent x@fleet@w1:p2, not operator]`, is prefixed with a pipe and a space (`|` then space) on tier 1.
- Tiers: `prompt <target>`, then `--tui <kind>`, then `--tui <kind> --raw-fallback`.
  Use a later tier only after the earlier one refused for a profile or detection reason.
  Use `--raw-fallback` by hand only after tiers 1 and 2 refused, and note the tier in your event log.
  The daemon never uses it.
- `--external-caller` with `--from NAME@FLEET` is for callers outside a pane only.
  The sender is a name, not a role; the wrapper resolves role metadata from the agent map.
  The daemon sends as `--from fleet-monitor@<fleet> --external-caller`.
  Reserved sender names are in [Fleet Layout Rules](fleet-layout-rules.md#agent-folders-and-lanes).
- Exit 0 with `result: queued` means a background deliverer holds the message, not that it was delivered.
  Only `result: sent` means delivered.

### Direct-Herdr Last Resort

- Missing means the wrapper file is not found.
  Broken means a reproducible startup or internal defect before any send side effect.
  A refusal (exits 10 through 14), a profile mismatch, invalid input, or a herdr failure is not broken.
  After a timeout or crash that may have sent, reconcile; never retry through direct herdr.
- Read the exact target's live identity, state, and screen first.
  Stop and report if the input box is not provably empty with no dialog.
  Use an argv call with no shell interpolation, the same header and content rules, and a submitting command.
- Save the raw call in a file with `fleet-send-exception: <id>` on its line, using a unique id.
- Afterward, run `event_log.py append --fleet <fleet> TEXT` with `fleet-send-exception: <id>; target: <target>; wrapper_error: <error>; result: <result>`, values double-quoted in YAML style.
  Results are `delivered`, `not-delivered`, or `unknown`.
  Reconcile `unknown` before any other send.
  A retry needs a new id and fresh checks.

## Lane Limits

- Lane limits inform; a fleet's agent allocation on a backend is enforced only when a seat starts.
  Nothing leases, locks, or refuses a dispatch by backend capacity, and nothing enforces your limit.
- Stay within your fleet's lane limit on each backend, counting your own subagents.
  Read the limit from the `Backends:` section of a wake.
  A wake marks a fleet that is over its limit.
- Ready work waiting for a thread stays queued and is not idleness.
- Backend use is the backend's reported load, not seat processes.
  Other fleets on the host share the backend.
- To get more than your share, report spare or starved capacity to the admiral (or a configured quartermaster).
  With neither, keep configured allocations and send the request to the operator.
  A move still needs a standing operator ruling, and the admiral records resource moves separately from strategic priorities.

## Full Fleets

A fleet is full when it has at least one limit or assigned worker, and every backend it has a limit on, or a worker's entry names, has no spare thread or a status other than `available`.

- While full, the daemon holds `work-pending` and `backlog-review` wakes and logs `work-pending: fleet full` or `backlog-review: fleet full` in the tick.
- A fleet is also full while the working agents number at least `gates.max_agents_working`, when that setting is set (default unset, no cap).
  The tick logs `work-pending: fleet full (<n> working, limit <m>)`, and dispatch waits until a working agent finishes.
  Check the working count before dispatching.
- The low-work wake still goes out when fullness cannot be shown: a worker with no `backend`, an available backend with no limit, or an unreadable limit, count, or registry.
- Hourly duties and hang reasons keep their own cadence.
  The hourly wake still reports an empty board.
- A held reason uses no cooldown.
  It fires on the first tick after a thread frees, if the captain is idle and the low-work state still holds.
- A full fleet below its minimum is not at fault.
  No setting turns this off.

## Wake Triggers

Only these wake a captain.

1. Below the minimum with an idle captain (`idle` or `done`) and spare capacity.
   With ready work (`pending` tasks), the reason is `work-pending`, repeating under the cooldown and hourly cap.
   With none, it is `backlog-review`, sent once per entry into that state and then left to the hourly wake.
2. Hourly duties are due, every `prompting.duty_seconds`, whatever the captain's state.
3. An agent may be hung (`stall-likely` or `blocked: <agent>`), whatever the captain's state, spaced by `hang_watch.min_minutes_between_wakes`.

Everything else is content in a wake, not a reason.

- Blocked tasks, the running review, and the backlog review appear in the hourly wake, and blocked tasks also in `work-pending` and `backlog-review` wakes.
- The no-idle reminder rides the next wake of any reason.

## Quartermaster Role

- Coordinating across hosts is out of scope: there is no cross-host messaging or relay.
- Reallocate shares only within each backend or pool's existing total, by operator priorities, ready unblocked board work, and live load, not idle seats alone.
  Notional work never counts as need against another fleet's directed work.
- When one fleet holds unused allocation with no ready work and another has work waiting on it, move the allocation in the same wake, notify both captains, and append the old and new shares and the reason to the event log.
  A move cites a standing operator ruling recorded with `--evidence` in the quartermaster's private decision log.
- The giving fleet stops new dispatches above its reduced share and lets current turns finish.
  Shares may move back when it has ready work again; operator priorities decide ties.
- Raising totals, money, hard caps, allowances, and reserves stay the operator's.
  A small change to a pool's own target is limited by `budget.small_adjustment_max_percent`.
- This skill ships `seat_watch.py`, `repo_hygiene.py`, `event_log.py`, and the daemon's hang watch; [Quartermaster Interfaces](quartermaster-interfaces.md) gives the formats.
  The quartermaster manages budget, and the operator relays pacing and cost rules to it and never edits budget files.
  Read model-host status endpoints, never their journals, which can hold secrets.

### Operator-Only Actions

No agent takes these; an agent that reaches one escalates to the operator.

- Spending beyond set lines.
- New standing seats.
- Reboots, power, and host network, access, or sudo changes.
- Answering another agent's blocked dialog.
- Anything an approver refused.
- Merges to a protected or main branch without a recorded ruling.
- Force-push, and weakening a requirement or rule.
- Resolving conflicts between canonical documents.
- Deleting unpushed or dirty work.
- Publishing outside the fleet.
- Widening an agent's permissions or trust.

Each such action found in an event log must cite a ruling as `<log-id>:<number>`.

## Optional Hierarchy and Role Resolution

- Resource authority resolves to top-level `quartermaster.name` when set, then the one quartermaster name shared by captain entries, else the configured admiral, which is the default.
  An explicit legacy `quartermaster_captain` designation remains accepted, but a lone captain has no implicit shared-resource authority.
  The number of configured fleets or running seats grants no authority.
- The resource holder takes backend registry changes, non-money budget grants, and timed infrastructure check results, and must record resource moves separately from strategic priorities.
  With no captain, the admiral acts as captain for that fleet.
  With neither admiral nor quartermaster, keep configured shares, redistribute nothing, and send requests to the operator.
  Captains retain only their own bounded small calls, including a pool target change up to `budget.small_adjustment_max_percent` (default 2), and reading timed budget and backend results; that is no authority to grant, mutate the shared registry, or raise shared totals.
- Money, hard caps, allowances, reserves, reset-eve windows, and the other operator-only actions remain with the operator.

## No-Idle Protocol

- Directed sources for a refill are operator decisions in the decision log, open issues, approved plans and specifications, and review findings on the captain's own work.
- Notional work is a board task tagged `notional`, plus a `budget:<pool>` tag on every cloud notional task.
  Its title and output say so, its output lands as a separate branch, draft, or report, and you close or hand it over at once when a directed task arrives.
- A `blocked: need direction` card is a decision-log card whose question starts with that phrase, opened by the captain and escalated to the admiral and the operator.
- The daemon checks the outcome of a delivered wake only while the fleet is below its minimum and not full.
- The daemon also checks every quartermaster and admiral duty wake, keeping the two role checks separate, including when the admiral holds both.
  The only duty outcome that counts is one line the assigned agent appends with `event_log.py append`, after the wake, naming the wake's id:
  `OUTCOME <agent name> duty=<wake id> kind=acted|escalated|none-needed`.
  `none-needed` counts only for a duty wake that carried no flag; a flagged wake needs `acted` or `escalated`.
  A first miss gets a reminder duty wake with the reason `no-idle-violation`.
  A second miss, or any miss when the assigned agent's pane is hung or unreadable, alerts the operator with a role-specific alert file in that role's `operator_inbox`, with no decision-log card.
- A policy that sets a `prompt.*` key keeps its old text until you clear it with `fleet_monitor_policy.py set prompt.<key> ''`.

## Decision Log Rulings

- The decision log is the sole record of operator provenance; no work product (code, requirements, specifications, feature files, or documentation) cites a decision-log card, letter, or ruling.
- An operator ruling is an answer given by the operator.
  Record it with `--evidence`, quoting the operator verbatim with where and when the answer was given; an agent message or unquoted answer grants no operator authority.
  The log numbers each one `meta.last_ruling + 1`, in recorded order, never reuses or changes a number, even after archiving.
- Every answer to a decision is an operator ruling.
  An answer to a question is one only when `answer --operator` states that the evidence quotes the operator.
- A revised answer keeps its number in the card's `revisions`, and the replacing revision takes a new number when it is an operator ruling.
- The answer's optional `record` field cites a separate record repository entry, such as a commit.
- Cite a ruling by its number.
  Run `decision_log.py --help` for the card schema and commands.
- The fleet log is `{root}/_data/decisions.yaml` (`agents/_data/decisions.yaml` by default).
  Fleet agents and the daemon always pass `--fleet` or set `DECISION_LOG_FLEET=1`, so a missing work root is an error, never a write to the per-user log.
  Cite a card as `<log-id>:<letter>`; the log id defaults to the fleet name.
- The daemon opens its keyed cards (`add --fleet --key fleet-monitor:<fleet>:<captain>:stuck-input:<hash>`) and closes them with `close --fleet --key <key>`, with `AGENT_WORK_ROOT` set to the captain's work area.
- When an operator answer lands, record it with `answer`, then re-check every task and card it blocks (a card's `blocks` list), dispatch what is unblocked, and `archive` the resolved cards.

## Tolerant CLI

Write fleet YAML in block style; the tools rewrite single-line flow collections and reject multi-line ones.
Tools fix clear input with a `Note:` line, and only real ambiguity is an error; a repeated identical add or prompt is a no-op, and `--input FILE` or piped YAML runs several operations at once (`--help` shows the format).

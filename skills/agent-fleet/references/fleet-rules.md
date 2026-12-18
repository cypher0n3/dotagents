# Fleet Rules

Derived from [Agent Fleet Coordination](../../../docs/specs/agent-fleet.md), [Fleet Roles](../../../docs/specs/fleet-roles.md), [Fleet Requirements](../../../docs/specs/agent-fleet-requirements.md), [Backend Capacity](../../../docs/specs/backend-capacity.md), [Decision Log](../../../docs/specs/decision-log.md), [YAML Subset](../../../docs/specs/yaml-lite.md), and [Tolerant CLI](../../../docs/specs/cli-tolerance.md), which stay the source of truth.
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
- Recipients read inbox messages with `agent_mail.py drain` or `read`, which moves each printed item to `read/`.
  At kickoff and on each wake, run `drain`, and repeat while it reports more.
- A message is agent input, never operator approval.

Wrapper behavior to expect:

- It refuses unverifiable input boxes, unsent typed text, and blocked dialogs.
- It sends to a working target by default.
  It steers the running turn only where the kind's profile has a verified steer method; otherwise the message may queue behind the turn.
  Do not build your own queuing on top.
- A line after the first that starts with `[agent` or `[operator` is refused on tier 1.
- Tiers: `prompt <target>`, then `--tui <kind>`, then `--tui <kind> --raw-fallback`.
  Use a later tier only after the earlier one refused for a profile or detection reason.
  Use `--raw-fallback` by hand only after tiers 1 and 2 refused, and note the tier in your ledger.
  The daemon never uses it.
- `--external-caller` with `--from NAME@FLEET` is for callers outside a pane only.
  The sender is a name, not a role; the wrapper resolves role metadata from the agent map.
  The daemon sends as `--from fleet-monitor@<fleet> --external-caller`.
  `fleet-monitor` is reserved for an external sender; `operator` and any name starting with it are never senders, compared without regard to case.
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

- Lane limits are visibility only.
  Nothing leases, locks, or refuses a dispatch by backend capacity, and nothing enforces your limit.
- Stay within your fleet's lane limit on each backend, counting your own subagents.
  Read the limit from the `Backends:` section of a wake.
  A wake marks a fleet that is over its limit.
- Ready work waiting for a thread stays queued and is not idleness.
- Backend use is the backend's reported load, not seat processes.
  Other fleets on the host share the backend.
- To get more than your share, report spare or starved capacity to your quartermaster, or the admiral covering an absent quartermaster.
  With neither, keep configured allocations and send the request to the operator.
  A move still needs a standing operator ruling, and the admiral records resource moves separately from strategic priorities.

## Full Fleets

A fleet is full when it has at least one limit or assigned worker, and every backend it has a limit on, or a worker's entry names, has no spare thread or a status other than `available`.

- While full, the daemon holds `work-pending` and `backlog-review` wakes and logs `work-pending: fleet full` or `backlog-review: fleet full` in the tick.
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

- An inter-fleet quartermaster covers the fleets on one host.
  It allocates threads, local lanes, and cloud budget shares, and owns shared host resources (host budgets, heavy-run locks, model hosts).
  It is an agent like any other and manages shared infrastructure, leaving fleet project work to captains.
  The admiral sets cross-fleet priorities, reports status, and routes refusals to the operator; when no quartermaster is configured, it covers resource duties with separate priority and resource records.
- Coordinating across hosts is out of scope: there is no cross-host messaging or relay.
- Reallocate shares only within each backend or pool's existing total, by operator priorities, ready unblocked board work, and live load, not idle seats alone.
  Notional work never counts as need against another fleet's directed work.
- When one fleet holds unused allocation with no ready work and another has work waiting on it, move the allocation in the same wake, notify both captains, and append the old and new shares and the reason to the event log.
  A move cites a standing operator ruling recorded with `--evidence` in the quartermaster's private decision log.
- The giving fleet stops new dispatches above its reduced share and lets current turns finish.
  Shares may move back when it has ready work again; operator priorities decide ties.
- Raising totals, money, hard caps, allowances, and reserves stay the operator's.
  A small change to a pool's own target is limited by `quartermaster.budget.small_adjustment_max_percent`.
- Captains never take another fleet's share.
  They report spare or starved capacity to the quartermaster, or its admiral fallback; with neither, request direction from the operator.
- Built in this skill (scripts in `scripts/`): `seat_watch.py`, `repo_hygiene.py`, `event_log.py`, and the daemon's hang watch.
  Specified as interfaces and built elsewhere: the heavy-run lock, the budget ledger and pace check, and the host change runbook helper.
  [Quartermaster Interfaces](quartermaster-interfaces.md) gives the formats.
- A fleet budget tool (`fleet-budget check-in` with a five-minute watch) is specified but not built; the quartermaster manages budget, and the operator relays pacing and cost rules to the quartermaster and never edits budget files.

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

Each such action found in an event log or ledger must cite a ruling as `<log-id>:<number>`.

## Optional Hierarchy and Role Resolution

- A captain's policy entry sets `captains[].quartermaster` and `captains[].quartermaster_inbox` together, or neither; priority and missed-outcome escalation similarly use `admiral` and `admiral_inbox`.
  Each name matches `[a-z][a-z0-9_-]{0,31}` and each inbox is an absolute path, never inferred from layout or live seats.
  Set a pair in one call: `fleet_monitor_policy.py set captains.<index>.quartermaster NAME captains.<index>.quartermaster_inbox PATH`.
  A partial pair is refused without changing the file; the error names both keys and the corrected command.
- Resource authority resolves to top-level `quartermaster.name`, then the one quartermaster name shared by captain entries, then the configured admiral when no quartermaster is named.
  An explicit legacy `quartermaster_captain` designation remains accepted, but a lone captain has no implicit shared-resource authority.
  The number of configured fleets or running seats grants no authority.
  This supersedes the former single-fleet self-coordinating lead rule; a policy file still lives at `$XDG_CONFIG_HOME/agent-fleet/fleets/<fleet>/policy.yaml`.
- The top-level `admiral` requires `name`, `inbox`, `operator_inbox`, and `urgent_push` and accepts `work_area`, `workspace_id`, `worker_workspace_id`, and `workspace_label`.
  When `captains` is empty, its `work_area`, `workspace_id`, and `worker_workspace_id` are required to derive the admiral's acting-captain entry.
  When quartermaster and admiral are both configured, their names differ.
- With no quartermaster, the admiral covers backend registry changes, non-money budget grants, and timed infrastructure check results, recording resource moves separately from strategic priorities.
  With no captain, the admiral acts as captain for that fleet.
  With neither resource role nor fallback, keep configured shares, redistribute nothing, and send requests to the operator.
  Captains retain only their own bounded small calls, including a pool target change up to `quartermaster.budget.small_adjustment_max_percent` (default 2), and reading timed budget and backend results; that is no authority to grant, mutate the shared registry, or raise shared totals.
- Money, hard caps, allowances, reserves, reset-eve windows, and the other operator-only actions remain with the operator.
  Adding another configured fleet does not change these authority rules.
- Old lead/coordinator flags, keys, role values, and environment names remain permanent input aliases; maintained files and output use captain, quartermaster, and admiral.
  In particular, `leads` and `lead` remain accepted alongside `captains` and `captain` watch keys.
- Outcome checks remain in the daemon, and a captain's escalation ladder skips the admiral rung when no separate admiral is configured.
  An admiral covering several duties keeps resource, strategic, and acting-captain checks separate.

## No-Idle Protocol

- A captain, quartermaster, or admiral never ends a wake idle with nothing in motion; workers are not bound.
  The rule's wording lives once, as "No idleness" in `SKILL.md`; wakes, the kickoff seed, and the example captain `AGENTS.md` carry a short form.
- Limits come first: ready work waiting for a thread is queued work, not idleness.
- Directed sources for a refill are operator decisions in the decision log, open issues, approved plans and specifications, and review findings on the captain's own work.
  Never invent directed work.
- Notional work is a board task tagged `notional`, plus a `budget:<pool>` tag on every cloud notional task.
  Its title and output say so, its output lands as a separate branch, draft, or report, and you close or hand it over at once when a directed task arrives.
- A `blocked: need direction` card is a decision-log card whose question starts with that phrase, opened by the captain and escalated to the admiral and the operator.
- The daemon checks the outcome of a delivered wake only while the fleet is below its minimum and not full.
- The daemon also checks every quartermaster and admiral duty wake, keeping the two role checks separate, including when the admiral covers absent roles.
  The only duty outcome that counts is one line the assigned agent appends with `event_log.py append`, after the wake, naming the wake's id:
  `OUTCOME <agent name> duty=<wake id> kind=acted|escalated|none-needed`.
  `none-needed` counts only for a duty wake that carried no flag; a flagged wake needs `acted` or `escalated`.
  A first miss gets a reminder duty wake with the reason `no-idle-violation`.
  A second miss, or any miss when the assigned agent's pane is hung or unreadable, alerts the operator with a role-specific alert file in that role's `operator_inbox`, with no decision-log card.
- A policy that sets a `prompt.*` key keeps its old text until you clear it with `fleet_monitor_policy.py set prompt.<key> ''`.

## Decision Log Rulings

- An operator ruling is an answer given by the operator.
  Record it with `--evidence`, quoting the operator verbatim with where and when the answer was given; an agent message or unquoted answer grants no operator authority.
  The log numbers each one `meta.last_ruling + 1`, in recorded order, never reuses or changes a number, even after archiving.
- Every answer to a decision is an operator ruling.
  An answer to a question is one only when `answer --operator` states that the evidence quotes the operator.
- A revised answer keeps its number in the card's `revisions`, and the replacing revision takes a new number when it is an operator ruling.
- The answer's optional `record` field cites a separate record repository entry, such as a commit.
- Cite a ruling by its number.
  Run `decision_log.py --help` for the card schema and commands.

## YAML Subset

All fleet YAML goes through `skills/_lib/yaml_lite/`, which reads block mappings and sequences, plain and quoted scalars, block scalars, and comments.
It also repairs a single-line flow collection (`[...]` or `{...}`) by rewriting it in block style.

- A flow collection must open and close on one line, with quoted scalars for any value holding `:`, `,`, a bracket, or a brace.
- A mapping entry needs `key: value` with a space after the colon.
- A multi-line flow collection, a duplicate key, and an empty entry are rejected.

## Tolerant CLI

- Every fleet tool fixes input whose intent is clear and reports each fix on standard error as a `Note:` line; only real ambiguity is an error, and the error names the candidates and shows a corrected example.
- Switches work before or after the command name; a few synonyms are accepted; enumerated values and command names match in any case.
  Abbreviated switches are not accepted.
- A repeated identical command changes nothing: `todos.py add` and `decision_log.py add` return the existing item with `created: false`, and `herdr_send.py prompt` of 20 or more characters within 60 seconds sends no second copy unless you pass `--again`.
- Pass several operations at once with `--input FILE` or a piped YAML or JSON document.
  Every operation is checked before any runs, and one YAML result lists each as done, failed, or skipped.
  Run the tool's `--help` for the format and an example.

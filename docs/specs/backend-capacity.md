# Backend Capacity

## Overview

This specification defines the host-wide backend registry for local and cloud backends, the `fleet_backends.py` management tool, agent backend classification, the review-wake backend section, the cross-fleet capacity view, and host-scoped resource authority held by the admiral unless a separate quartermaster is configured.
It builds on the `agents` map of [Fleet Configuration](fleet-config.md) and the daemon and quartermaster contracts of [Agent Fleet Coordination](agent-fleet.md).
The backend registry, local inference classification, visibility rules, and review-wake backend section moved here from [Agent Fleet Coordination](agent-fleet.md) to keep that document within the repository line limit.
Every requirement traced here lives in [Agent Fleet Coordination Requirements](agent-fleet-requirements.md).

## Backend Registry

Traces To: R-FLEET-052, R-FLEET-053, R-FLEET-140, R-FLEET-141, R-FLEET-176

The backend registry is a plain YAML file shared by all fleets on one host, located at `$XDG_CONFIG_HOME/agent-fleet/backends.yaml` (or `~/.config/agent-fleet/backends.yaml` when `XDG_CONFIG_HOME` is unset), in the folder of [Fleet Configuration Folder](config-paths.md), by default, unless overridden by `backends.registry` in a fleet's policy.
When a mutating `fleet_backends.py` command (`add`, `set`, `unset`, `limit`, `remove`) runs without `--fleet` and without `--registry`, it resolves every configured fleet on the host through `backends.registry_path`, with an omitted `backends.registry` resolving to the host default.
If any configured fleet's policy fails validation, the mutating command refuses with exit code 1 and names that fleet.
If the resolved paths differ across fleets, the mutating command refuses with exit code 1, lists each fleet with its resolved path, and tells the caller to pass `--fleet NAME` or `--registry PATH`.
When every configured fleet resolves to one path, the command uses it; when no fleet is configured, it uses the host default.
Read commands (`list`, `show`, `usage`, `validate`) without `--fleet` and without `--registry` do not refuse when fleets resolve to differing paths or when a fleet's policy fails validation, because read commands are how an operator or quartermaster diagnoses the mismatch:

- When fleets resolve to differing registry files, `list`, `show`, and `usage` read each fleet's own file and tag each entry with its `registry` path, and `usage` still covers every fleet.
- When a configured fleet's policy fails validation, `list`, `show`, and `usage` exit 0, report that fleet's values as `unknown`, and print a warning naming the fleet and its error.
- `validate` reports both differing paths and invalid fleet policies as problems and exits nonzero.
- With `--registry PATH`, `list`, `show`, and `usage` keep their plain shape, with no `registry` tag and no warning about another fleet; when [Seats With No Entry](#seats-with-no-entry) cannot be read, `usage` places no seat and prints `Warning: seats with no entry were not placed: <reason>` on standard error instead.

It is configuration like the policy and holds no fleet state.
The real file belongs to private configuration because it names private hosts and endpoints.
The public repository carries only the schema, `skills/agent-fleet/references/backend-registry-schema.yaml`, and an example, `skills/agent-fleet/references/backend-registry-example.yaml`, which uses placeholder host names and example ruling numbers.

Each entry represents one local backend or one cloud account or plan, so two plans of one provider are two entries.
No entry, including its `notes`, holds credentials or account identifiers.
Budgets stay in the budget pools; this file holds thread limits only.

```yaml
backends:
  - name: gpu-a
    type: local
    endpoint: http://gpu-server-a.example:8080
    models: ["example-model"]
    lanes: 4
    status: available
    lane_limits:
      - holder: alpha
        lanes: 3
        ruling: "example-log:1"
  - name: example-cloud
    type: cloud
    lanes: 6
    status: available
    notes: >-
      Best for long reviews.
      Slow in the early afternoon, so start big jobs before noon.
    lane_limits:
      - holder: alpha
        lanes: 4
        ruling: "example-log:2"
      - holder: beta
        lanes: 2
        ruling: "example-log:2"
```

The file has one top-level key, `backends`, a list with one entry per backend and these keys:

- `name`: string, required, unique, matching `[a-z][a-z0-9_-]{0,31}`.
- `type`: string, required; `local` or `cloud`.
- `lanes`: integer, required, minimum 1; the most threads that may work at once across all fleets.
  For a cloud service the operator sets it, since providers do not report one.
- `status`: string, required; one of `available`, `reserved`, `away`, or `suspect`.
- `endpoint`: string; required for `local` and refused for `cloud`; the base URL the local backend serves requests on.
- `models`: list of strings; required and non-empty for `local` and refused for `cloud`; the models the local backend serves.
- `load`: mapping; optional for `local` and refused for `cloud`; how to read live load, absent when a local backend offers no status endpoint:
  - `kind`: string, required; `prometheus` for a Prometheus-style `/metrics` endpoint such as llama.cpp serves, or `ollama_ps` for Ollama's `/api/ps`.
  - `path`: string, required; the path appended to `endpoint`, for example `/metrics` or `/api/ps`.
  - `metric`: string; required for `prometheus`, the gauge whose value is the number of requests in flight.
- `kinds`: list of agent kinds, optional for `cloud` and refused for `local`; the kinds this plan serves, such as `codex`, `claude`, or `grok`, so a fleet's allocation on the plan limits how many agents of each kind it runs (R-FLEET-194).
  Each cloud account, plan, or API key is its own entry, named without the key, so a fleet can be allocated agents per key; the entry never holds the key itself.
  An agent whose entry names no backend counts against the cloud entry that lists its kind when exactly one does; when several do, as for a subscription and an API key of one provider, the agent's entry must name its backend, and validation says so.
- `notes`: string, optional for both `local` and `cloud`; free-form information or instructions for whoever uses the backend, in short prose of at most 500 characters.
  Captains and the quartermaster read it before they put an agent on the backend, and no tool acts on it.
  A limit or status belongs in its own key, which wins over `notes`.
- `lane_limits`: list, optional; each entry a mapping with:
  - `holder`: string, required; a fleet name or host name that shares the backend.
  - `lanes`: integer, required, minimum 0; the holder's limit of working agents, shown in wakes.
  - `agents`: integer, optional, minimum 0, defaulting to `lanes`; the holder's allocation, the most of its agents that may be live on the backend at once, idle or working, which a seat start enforces (R-FLEET-194).
  - `ruling`: string, required; the ruling behind the limit, as `<log-id>:<number>` in the quartermaster's or admiral's decision log, or in the fleet's own log when its captain acts as quartermaster.
    The registry is the quartermaster's operating record, not a fleet work product, so it may name the ruling (R-FLEET-176).

The schema and validator enforce that `lane_limits` holders are unique within a backend, that `type` governs the required and refused keys, and that `notes` is at most 500 characters.
The sum of `lane_limits` is not required to equal `lanes`.
In a fleet's policy, `backends.holders` (list of strings, default the fleet name) names the holders this fleet counts as, and this fleet's limit on a backend is the entry whose `holder` is the first of those names that has one.
`backends.timeout_seconds` (integer, minimum 1, default 3) bounds each live load read.

## Agent Classification and Launch Rules

Traces To: R-FLEET-052, R-FLEET-137, R-FLEET-220

An agent's entry in the project fleet configuration is the only source for which backend that agent uses, and the registry's `type` says whether that backend is local or cloud.
One shared function, `backends.local_backend`, is the only function that decides whether an agent counts as local or cloud.

- An agent counts as local only when its entry sets `backend` and that name resolves to a readable `local` entry in the registry.
- Every other agent (an agent naming a `cloud` entry, an agent naming a missing entry, an agent when the registry is missing or unreadable, an agent with no `backend`, or an agent with no entry) counts as cloud, so a missing entry or unreadable registry can only block local notional work.
- An agent whose entry names no `backend` follows R-FLEET-052: it uses the one cloud entry listing its kind, and is `unassigned` in wakes and capacity views otherwise.
  A live seat with no entry is counted the same way, under [Seats With No Entry](#seats-with-no-entry).
- A cloud `backend` is passed to the agent's launch command only when its kind defines a `backend` template in `setting_args`, and is not an error when the kind has none.
- A local `backend` requires a `backend` template in the kind's `setting_args` when generating commands.
  No shipped kind has one yet, because `setting_args` templates ship only after a live check.
- The fleet policy does not hold `seats.local`, the policy schema refuses that key, and the one record of the backend an agent runs on is `backend-seats.yaml` of [Allocation at Seat Start](#allocation-at-seat-start), held only while the agent is live.

## Allocation at Seat Start

Traces To: R-FLEET-052, R-FLEET-194, R-FLEET-195

The daemon never refuses a dispatch, and wakes stay information (R-FLEET-054).
The enforcement points are `fleet_agents.py agent launch` and `agent relaunch` of [Fleet Configuration and Agent File Layout](fleet-config.md), and the notional work gate's local check, which calls the same function before it allows a local seat.

- An entry's `backend` is a backend name, or a list of names that all serve the agent, in order of preference.
  An entry with no `backend` uses the cloud entry whose `kinds` lists the agent's kind, when exactly one does, and a start is refused with that reason when several do.
- Before it starts the agent, the tool reads the registry and the live herdr listing and computes, for each listed backend whose `status` is `available`, the fleet's room: its `agents` allocation minus the fleet's live agents recorded on that backend.
  A backend with no `lane_limits` entry for the fleet gives it no allocation there, and a start on it is not checked, as before.
- It starts the agent on the backend with the most room, breaking ties by the most room across all fleets, then by list order, and passes the chosen backend through the kind's `backend` template as today.
- When no backend has room, it refuses with exit code 3 and an `Error:` naming each backend's allocation and live agents and the quartermaster to ask, and starts nothing.
  A relaunch onto the backend the agent was already on counts the agent as already there.
- A caller outside herdr, the operator, may pass `--over-allocation` to start anyway; the tool logs `OVER-ALLOCATION <fleet> <agent> <backend>` to the quartermaster's event log.
- When the registry or the live herdr listing cannot be read, the tool refuses a start that would be checked, with an `Error:` naming what could not be read and the `--over-allocation` remedy, and leaves `backend-seats.yaml` unchanged.
- An agent started by other means is still counted, from its entry's single backend, its kind's one cloud entry, or as `unassigned`, so the wake's `OVER LIMIT` mark shows it.

### Seats With No Entry

Traces To: R-FLEET-220, R-FLEET-221

A live seat that no configured fleet names, as a reserved name, an agents-map entry, or a `backend-seats.yaml` agent, has no entry.
One function, `seat_owner.place`, decides which fleet holds such a seat, and the daemon's wake, `usage`, and the start check all call it through `backend_seats.placement`.

- A seat named in `temp-agents.yaml` belongs to the recorded fleet, and every other fleet's scope drops it.
- Any other seat in a fleet's captain scope (its worker workspaces, watched names, and watched panes) stays in that scope.
- Any other seat belongs to the only configured fleet when the host has one.
- Otherwise it belongs to the fleet of the other agents in its herdr workspace, where an agent's fleet is the fleet that names it or holds it in scope, when exactly one fleet results.
- Otherwise it is unattributed: no fleet counts it, and the wake and `usage` list it by name.
- When any configured fleet's policy, hang watch, or agents map, or `temp-agents.yaml`, cannot be read, no seat is placed, every such seat outside a scope is left uncounted, and the reason is a warning in the wake, in `usage`, and on standard error of `agent launch` and `agent relaunch`, whose start check goes on with no seat placed.

`temp-agents.yaml`, beside `backend-seats.yaml` in the quartermaster's state directory, holds one row per temporary agent with its `fleet`, `agent`, `pane`, and `started_at`, written under a lock by `fleet_agents.py agent temp` of [Fleet Configuration](fleet-config.md#agent-tool).
A row matches a live seat only by both agent name and pane; every read that has the live listing removes, under the lock and on disk, each row with no such seat, except read-only `usage`, which only skips such rows, so a later seat reusing the name in another pane is not held by the old row.
Recording again for the same agent replaces its row; when the row names another fleet, only the quartermaster or the operator may replace it, and anyone else is refused with the recorded fleet named.
A row whose agent has an entry in any fleet is ignored.

A seat with no entry, in scope or placed, uses the one cloud registry entry whose `kinds` lists its kind, and is `unassigned` otherwise; `backend_allocation.kind_backends` is the one function that lists those entries for a start and for counting.

The chosen backend is recorded in the host-wide `backend-seats.yaml` in the quartermaster's state directory, one entry per live agent with its fleet, agent name, backend, and start time, under a lock.
The record is pruned against the live herdr listing on every read, so a closed seat frees its place without a command, and it is the only record of which backend a multi-backend agent runs on.

## Counting Use

Traces To: R-FLEET-054, R-FLEET-140, R-FLEET-145

Use is counted from live sources:

- One agent that herdr reports as `working` is one thread in use, and idle agents use none.
- Because herdr does not report subagents that an agent runs inside its own session, each wake line says `agents`, and a captain counts subagents against its limit itself.
- A local backend's own load reading is shown beside the agent count, because other programs may use it.
- Ollama's `/api/ps` reports loaded models and not requests in flight, so its reading is shown as `load unknown (<n> models loaded)` instead of reporting loaded models as requests in flight.
- Any value that cannot be read is reported as `unknown`, never `0`.
- Quartermaster limit moves follow [Quartermaster Role](agent-fleet.md#quartermaster-role) and preserve the backend total, append their old and new limits to the event log, and rely on captains reporting spare or starved capacity rather than taking another fleet's share.

## Wake Section

Every wake that encourages dispatching carries the `Backends:` section, so a captain sees its thread limits and current use before it starts work.
Those are the wakes whose reasons include `work-pending`, `backlog-review`, or `hourly-duties`, as [Wake Triggers](#wake-triggers) defines them.

The section has a line for each backend the fleet's agents use or the fleet has a limit on, so spare capacity on an unused backend shows too, and one for unassigned agents:

```text
Backends: do not dispatch past a limit. Count your subagents. With no spare thread, leave ready work queued; that is not idleness.
  gpu-a: status available, load 3 of 4, agents 3 (2 working), limit 3, spare 1
  example-cloud: status available, agents 5 (4 working), limit 4, spare 0
  unassigned: agents 1 (1 working)
```

- The heading carries the reminder, and it is the only place a wake states it.
  A captain starts at most `spare` more threads on a backend, its own subagents included.
- `spare` is the fleet's limit minus its working agents, never below 0.
  It is `unknown` when either number cannot be read, and left out when the fleet has no limit.
- `OVER LIMIT` keeps its meaning and stands in place of `spare`.
- A backend whose `status` is not `available` shows its status and no `spare`.
- A wake with no backend line to show leaves out the heading and its lines, and keeps the line of [Minimum Working Agents](#minimum-working-agents).
- When [Seats With No Entry](#seats-with-no-entry) leaves seats on the host unattributed, the section ends with `unattributed: agents <n> (<names>)`, the names comma-separated in herdr order.
- When the registry cannot be read, the wake carries the existing degraded warning in place of the section.
- The section is built from one reading for each wake, and informs the captain; [Allocation at Seat Start](#allocation-at-seat-start) is where a start is refused.

### Wake Triggers

Three things wake a captain, and nothing else does.
Only the first needs the captain to be idle, meaning herdr reports it `idle` or `done`.
Ready work means actionable board tasks with status `pending`; `in_progress` tasks alone do not count as ready work.

1. The fleet is below its minimum, its captain is idle, and the fleet is not full.
   - With ready work on the board, the reason is `work-pending`, and it repeats under the existing cooldown and hourly cap.
   - With no ready work, the reason is `backlog-review`, sent once each time the fleet enters that state, and then left to the hourly wake.
     It stays pending until delivered, so a busy captain gets it when it next goes idle, if the state still holds.
2. The hourly duties are due, every `prompting.duty_seconds`, whatever the captain's state.
   `hourly-duties` now fires on its own.
3. An agent may be hung: `stall-likely` or `blocked: <agent>`, whatever the captain's state, spaced by `hang_watch.min_minutes_between_wakes` as today.

What used to fire on its own becomes content:

- Blocked tasks, the running review, and the backlog review are listed in the hourly wake when they apply, and blocked tasks also in a `work-pending` or `backlog-review` wake.
  `board-blocked` and `running-review` are no longer reasons.
- The no-idle reminder goes in the captain's next wake of any reason, and `no-idle-violation` is no longer a reason.
- `prompting.backlog_review_seconds`, `prompting.review_seconds`, and `gates.running_review_max_agents` have no use left and are removed.
  A policy that still holds one loads, and `check` and the daemon's log name it as ignored.

The outcome check changes with the triggers:

- It opens only for a delivered wake that finds the fleet below its minimum and not full, so a busy or full fleet never collects a miss.
- After the first miss, the next window starts when the wake carrying the reminder is delivered, so the admiral is not alerted before the captain has seen it.
- The later steps of the ladder, the alerts for a hung or missing captain, and the quartermaster's own duty wakes stay as they are.

### No Idleness Within Limits

Today's wake text pushes a captain to keep agents busy and never says when to stop, so captains dispatch past their limits.
The "No idleness" rule in the `agent-fleet` skill gains one sentence: limits come first, and ready work waiting for a thread is queued work, not idleness.
The short form in wakes, the kickoff seed, and the example captain `AGENTS.md` say "within backend limits" where they tell a captain to refill, queue, or dispatch.
The example's line about keeping agents busy says the same.
A captain that is at its limits with ready work waiting asks the quartermaster for more threads, or escalates when there is none, and does not exceed the limit meanwhile.

### Minimum Working Agents

`gates.min_other_agents_working` is how many worker agents a captain keeps working while ready work remains, and its default becomes 1 in place of 3.

- A wake that carries the `Backends:` section starts that section with a line giving the count and the setting, even when it has no backend line to show:

  ```text
  Working agents: 0, minimum 1 while ready work remains
  ```

- The minimum is a floor and not a target, and backend limits come first: a full fleet below its minimum is not at fault.
- The under-dispatch alarm and the captain's own alarm step use the same setting, and neither counts a full fleet.
- The default changes in the policy defaults, the schema example, the setup commands, and the example captain `AGENTS.md`.
  Text that quotes the number points to the setting instead.
- A policy file that already sets the key keeps its value, so an existing fleet is changed with `fleet_monitor_policy.py set gates.min_other_agents_working 1`.

### Full Fleets

The daemon leaves `work-pending` and `backlog-review` out of a tick's reasons when the fleet is full, because both low-work reasons require spare capacity.

- A fleet is full when it has at least one limit or assigned worker, and every backend that it has a limit on or that a worker's entry names has no spare thread or a `status` other than `available`.
- The low-work wake still goes out when that cannot be shown: a worker entry with no `backend`, an available backend with no limit for the fleet, or a limit, working count, or registry that cannot be read.
- Only `work-pending` and `backlog-review` are held; hourly duties and hang reasons keep their own cadence.
  The hourly wake still goes out on a full fleet and lists the empty board when applicable.
- The tick's log entry names the held reason as `work-pending: fleet full` or `backlog-review: fleet full`.
  A held reason consumes no cooldown, and fires on the first tick after a thread frees if the captain is idle and the low-work state still holds.
  A held backlog review fires once after release when the fleet remains below its minimum with no ready work.
  A wake delivered for another reason while full does not delay that release.
- `gates.max_agents_working` is an optional cap on worker agents in the `working` state; it is unset by default, and unset leaves every behavior above unchanged.
  While the working count is at or above the cap, the fleet counts as full: the daemon holds both low-work reasons and logs `work-pending: fleet full (<n> working, limit <m>)` or `backlog-review: fleet full (<n> working, limit <m>)`.
  A cap-held reason consumes no cooldown and no under-dispatch alarm or outcome miss counts against the captain.
  The cap wins when it is below `gates.min_other_agents_working`: the fleet is full at the cap even below its minimum.
- No setting turns this off.

## Backend Registry Tool

Traces To: R-FLEET-142, R-FLEET-143, R-FLEET-176

`skills/agent-fleet/scripts/fleet_backends.py` is the one command-line tool for the backend registry, in the style of `fleet_agents.py`.
It replaces the `fleet_monitor_policy.py backends` subcommands, which are removed with no alias.
It is Python with the standard library only, with its logic in `skills/agent-fleet/scripts/agent_fleet_lib/`.

### Commands

The tool supports these subcommands:

- `list [--type local|cloud]`: prints the entries in YAML, with limits and notes, optionally filtered by type.
- `show NAME`: prints one entry in YAML, with its limits and notes.
- `add NAME --type TYPE --lanes N [--ruling LOG:N] [--status S] [--notes TEXT] [--endpoint URL] [--model M ...] [--kind KIND ...]`: creates a new entry, with `status` defaulting to `available`.
  Refuses a name that already exists and names `set`.
  `--kind` sets the entry's `kinds` list, and the registry validation refuses it on a `local` entry.
- `set NAME KEY VALUE`: changes one scalar setting (`lanes`, `status`, `notes`, `endpoint`, or `type`).
  `set NAME lanes N [--ruling LOG:N]` updates total lanes.
  `set NAME models --model M [--model M ...]` replaces the model list.
  `set NAME load --kind KIND --path PATH [--metric NAME]` sets how live load is read for a local backend, and takes exactly one `--kind`.
  `set NAME kinds --kind KIND [--kind KIND ...]` replaces a cloud entry's `kinds` list, and the registry validation refuses it on a `local` entry.
- `unset NAME KEY`: clears an optional setting (`notes` or `load`).
- `limit NAME FLEET N --ruling LOG:N`: sets one fleet's limit on the backend.
- `limit NAME FLEET --remove`: removes one fleet's limit from the backend.
- `limit NAME --move N --from FLEET --to FLEET --ruling LOG:N`: lowers the `--from` fleet's limit by `N` and raises the `--to` fleet's limit by `N` in one atomic write, so the total across the two fleets never changes; refuses when `--from` has no limit or its limit is below `N`.
- `remove NAME [--ruling LOG:N]`: deletes the entry, and refuses while any configured fleet's agent entry names it, listing those agents.
- `validate`: checks the registry file against its schema and cross-checks all configured fleets' agent entries for unknown backend names.
- `usage [--fleet NAME]`: prints the cross-fleet capacity view defined in [Capacity View](#capacity-view).

Every command other than `add`, `list`, `validate`, and `usage` refuses an unknown backend name and lists the known names.
Each mutating command validates the resulting document before an atomic write under the shared lock, so an invalid change leaves the file untouched, and preserves comments and untouched keys.
Each mutation appends an event to the event log of the `--fleet` fleet, else of the first configured fleet whose policy has an admiral or quartermaster, with the old and new values and any `--ruling` it applied, omitting endpoints so private addresses never enter the log (R-FLEET-176).

### Caller Guard and Rulings

Anyone may run the read commands (`list`, `show`, `validate`, `usage`).
Only the admiral (or a configured quartermaster), or the operator, may run a mutating command (`add`, `set`, `unset`, `limit`, `remove`).
The tool checks the caller by `HERDR_PANE_ID` against live herdr state, following the same guard pattern as budget grants (R-FLEET-098):

1. A caller with `HERDR_PANE_ID` unset or empty is outside herdr, which is the operator, and is allowed.
2. Otherwise, the tool resolves the host's quartermaster role holder (the admiral, or a configured quartermaster, under [Host-Scoped Coordination and Admiral Resource Duties](#host-scoped-coordination-and-admiral-resource-duties)).
   If the caller's `HERDR_PANE_ID` matches that live seat's pane, the caller is allowed.
3. Any other caller is refused with a non-zero exit code and the message `backend registry changes belong to the admiral or configured quartermaster (<name>)`, naming the role holder (or `the operator` when there is none).

The quartermaster role changes `status`, `notes`, and `lane_limits` within `lanes` on its own call, with limit moves under R-FLEET-125.
Adding or removing a backend and changing `lanes` follow the operator's word, so `add`, `remove`, and `set NAME lanes` require `--ruling LOG:N` when the caller is not the operator.

## Capacity View

Traces To: R-FLEET-144, R-FLEET-145

`fleet_backends.py usage [--fleet NAME]` reads the shared registry, each configured fleet's policy and agent entries, each fleet's task board, and the live herdr listing, and prints YAML:

```yaml
backends:
  - name: example-cloud
    type: cloud
    status: available
    notes: Best for long reviews.
    lanes: 6
    working: 4
    spare: 2
    fleets:
      - fleet: alpha
        limit: 4
        working: 4
        spare: 0
        ready_tasks: 3
      - fleet: beta
        limit: 2
        working: 0
        spare: 2
        ready_tasks: 0
```

- By default it covers every configured fleet on the host, and `--fleet NAME` filters the fleet list to one fleet.
- For each backend, `working` is the count of live `working` agents assigned to that backend across the fleets, and `spare` is `max(0, lanes - working)` (or `unknown` when herdr is unreadable).
- For each local backend, live load is included when readable, with Ollama's reading shown as `unknown` plus its loaded-model count rather than requests in flight.
- For each fleet entry, `allocation` is the fleet's `agents` allocation and `live` its live agents on the backend.
- For each fleet entry, `limit` is the fleet's lane limit on that backend (or `null`/omitted when none is set), `working` is the fleet's live `working` agents on that backend, `spare` is `max(0, limit - working)` when a limit is set (or `unknown` when unreadable), and `ready_tasks` counts unblocked, unstarted (`pending`, actionable) tasks on the fleet's board.
- Agents that R-FLEET-052 counts as `unassigned` are reported under an `unassigned` summary entry when present.
- Seats that [Seats With No Entry](#seats-with-no-entry) leaves unattributed are listed by name under `unattributed` when present.
- `notes` is printed here and by `show`, and omitted from wakes.
- Any value that cannot be read (unreadable registry, unreachable herdr, unreadable board, or unreadable fleet config) is reported as `unknown`, never `0`.
- `usage` is strictly read-only: it stores nothing and changes nothing.

The quartermaster runs `usage` before moving allocation under R-FLEET-125, and a captain may run it at any time.

## Host-Scoped Coordination and Admiral Resource Duties

Traces To: R-FLEET-030, R-FLEET-051, R-FLEET-098, R-FLEET-146

Resource tooling covers fleets on one host and provides no cross-host messaging or relay.
Fleets on different hosts communicate through a channel the user sets up, as [Armada](armada.md) describes.
The configured admiral holds shared-resource authority unless a separate quartermaster is configured, which then holds it.
That authority covers non-money grants, registry changes, and reading timed infrastructure check results, while keeping resource moves separate from strategic priorities.
Tools accept the admiral's pane for those duties and record that agent's actual role.
The number of configured fleets grants no implicit authority to a captain.
With neither quartermaster nor admiral, shared allocations stay configured, nothing is redistributed, and requests go to the operator.
Money pools, hard caps, allowances, reserves, reset-eve windows, and the R-FLEET-036 list remain operator-only.
[Optional Hierarchy and Role Resolution](agent-fleet.md#optional-hierarchy-and-role-resolution) defines the policy inputs and resolution order.

## Verification

Unit and functional tests cover this contract:

- Registry schema tests cover required and refused keys for `local` and `cloud`, `lane_limits` uniqueness, and the 500-character limit on `notes`.
- Agent classification and notional gate tests cover an agent on a `local` entry, a `cloud` entry, a missing entry, an unreadable registry, and no `backend`, with the gate allowing only the readable `local` entry and launch command generation accepting a cloud `backend` without a template.
- `fleet_backends.py` tests cover every create, read, update, and delete command, limit moves that preserve totals, refused invalid changes leaving the file untouched, comment preservation, event logging without endpoints, `remove` refusal when referenced by an agent entry, and caller and `--ruling` checks.
- Wake-trigger tests cover idle and working captains, low-work state entry and delivery, independent hourly duties, hang reasons, content-only reviews and blocked tasks, obsolete settings, and reminder delivery before the second outcome window.
  `TriggerTests.test_in_progress_is_not_ready_work` in the [wake-trigger tests](../../.ci_scripts/test_fleet_wake_triggers.py) proves that an `in_progress`-only board selects `backlog-review`.
- Full-fleet tests cover both held low-work reasons, their named log entries, hourly and hang wakes while full, the empty-board content, no outcome miss or alarm while full, unknown capacity permitting wakes, and first-tick release without cooldown, with backlog review sent once.
- Dispatch-wake tests cover the exact reminder, spare and unknown values, unavailable and over-limit backends, unused limited backends, the working-agent minimum line with and without backend lines, the default of 1, preserved configured values, and no-idle wording in wakes, kickoff, and the example.
- Review-wake tests cover local and cloud backend lines, `agents` wording, `OVER LIMIT`, `unassigned` agents, omitted `notes`, and Ollama's `load unknown (<n> models loaded)` wording.
- `usage` tests cover multi-fleet capacity output with a fake herdr, `--fleet` filtering, `ready_tasks`, and `unknown` reporting for unreadable boards, herdr, and registries.
- Role-resolution tests cover an admiral holding the quartermaster duties, a configured quartermaster, an admiral-only policy with resource settings, no resource authority, grants, registry mutation guards, wakes, and `fleet_monitor_policy.py check`.

## Traceability

- [Agent Fleet Coordination Requirements](agent-fleet-requirements.md) (R-FLEET-030, R-FLEET-051, R-FLEET-052, R-FLEET-053, R-FLEET-054, R-FLEET-055, R-FLEET-098, R-FLEET-125, R-FLEET-137, R-FLEET-140 through R-FLEET-150, R-FLEET-194, R-FLEET-195, R-FLEET-220, R-FLEET-221)
- [Agent Fleet Coordination](agent-fleet.md)
- [Fleet Configuration and Agent File Layout](fleet-config.md)

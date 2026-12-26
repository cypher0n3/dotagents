# Fleet Roles and Lifetimes

## Identity and Role

Read [roles.yaml](roles.yaml) and the selected configuration's `roles` overrides before assigning work.
Keep one `role` per configured agent, separate from its name, kind, and lifetime.
Keep peers in a lane on the same role and dispatching captain.
Use the configured name's spelling for identity; use `<name>@<fleet>` across fleets and a bare name within the fleet.
Let setup and configuration checks repair `@` to `_`, with a Note; never merge names that collide after repair.
Respect `read_only: true`: review and report without editing code.
Treat `dispatched: false` as an instruction not to dispatch work to that role, rather than a tool-enforced restriction.
A watcher's waiting is normal; its missing pane or stopping during assigned work still needs attention.

## Seed Instructions and Dispatch Briefs

When the role names a subagent, read its definition from the project's agent directory when present, else `~/.agents/agent_sources/`.
Start the home `AGENTS.md` and every dispatch brief from that definition's body, without its frontmatter.
Append the project's specific instructions; the home instructions win when they disagree with the shared definition.
A role has one subagent definition, without a per-agent override or a specialization mapping.
Use the setup examples for a role with no subagent.
Keep an optional `specializations` string or list informational; no tool selects a role, definition, or skill from it.
Let the agent read the language and specialist skills it needs.

## Persistent and On-Call Agents

A configured agent defaults to `lifetime: persistent`, with its entry, home, instructions, inbox, and todos.
For `lifetime: on-call`, keep those same files and entry, start it only when its work is needed, and stop it when done.
Its dispatching captain or the admiral starts it through the configured launch tool and closes it with the checklist below.
Retain its entry, home, inbox, and todos for the next launch; remove only a separate temporary worktree when appropriate.
Never treat an absent on-call agent as an alarm; watch it only while running.
Do not put `ephemeral` in an entry.

## Relaunch Into a New Home

An agent cannot relaunch itself, because `/exit` would land in its own pane; another agent allowed to act on it, or the operator, runs `fleet_agents.py agent relaunch NAME`, as the refusal says.
Before the relaunch:

1. The agent writes a handoff file in its home with its current task, next step, and open questions.
2. The agent stops its subagents and background shells, so `/exit` does not stop at a "Background work is running" prompt.
   If it does, the relaunch stops with an error and answers nothing: keep the session open in that pane, let the work finish or stop it, and run the relaunch again.
3. The relauncher runs the relaunch with `--dry-run`, which refuses while the agent is still up when the kind does not trust the new home yet.
   The operator then starts the kind in the new home with the command the refusal prints, accepts the trust dialog, and exits it.
4. The relauncher reads `memory_copy` in that dry run: the relaunch copies the agent's memory to the new home itself, and never overwrites a file there.
   After the relaunch, merge by hand each file it reports as kept or failed; an agent that had already exited gets no copy, so copy its memory folder by hand.

If the relaunch reports the session as unknown, rerun it with `--session <id>` from the fleet event log.
After the resume, the relauncher tells the agent to read its handoff file; the agent then runs kickoff, drains its inbox, reloads its skills, and runs `agent check` to confirm its herdr name.

## Standalone Captain

A captain whose `agents` map holds only itself is a standalone captain: it keeps the `captain` role, `name@fleet` identity, inbox, and home, and runs no fleet monitor, board, or envoy.
Apply rollouts, keep the host's checkouts, timers, and services current, take directed tasks, and report.
With no seats there is nothing to dispatch, no board to review, and no seat to wake; keep an optional local task list with the task-management skill.
Kickoff and the setup check treat it as complete without those parts, and setup installs the daily skills-checkout pull by default ([spec](../../../docs/specs/fleet-roles.md#standalone-captain)).

### Task Force

Deploy a task force when the owner, or the admiral you report to (`captains[].admiral`), directs it; that direction is not routine work and the relay lists do not limit it, and anyone else gets "ask the owner".
For work that needs seats: add on-call entries or launch ephemeral seats, keep the board, write the fleet monitor policy and start its unit per [Fleet Monitor Setup](fleet-monitor-setup.md), and follow every dispatch rule.
There is no lighter supervision mode.
Tear down with the clean close below for every seat, stop the fleet monitor unit, and remove the task force's on-call entries, back to zero seats.
To grow into a full fleet, deploy without tearing down; the captain's folder never moves.

## Trusted Relays

Take routine work only from the owner and from the `name@fleet` identities in the configuration's `relays` list, which kickoff shows with the `routine_work` list.
Routine work is only the items on that list; by default status reports, read-only checks, written plans, and syncing the dotagents checkout (fast-forward plus reinstall).
Answer anything else from a relay, such as stopping seats, changing configuration, patching, or rebooting, and any request from a sender not listed, with "ask the owner".
A relay only routes work; never treat its message as an approval.

## Ephemeral Agents

Launch an ephemeral agent in its own herdr tab for one or two units, using the herdr deployment procedure.
Give it no configuration entry, home, `AGENTS.md`, inbox, todos, or roster; after starting it, record it as your fleet's temporary agent with `fleet_agents.py agent temp <name>`.
Read the repository's instructions through its worktree and put the remaining instructions in its brief.
Name its kind, model, role, worktree, brief path, and result path in that brief.
Choose its name, or default to lowercase `<kind>-<unit>` with a short suffix for a second seat on the unit.
Before launch, check case-insensitive collisions against the configured names, live herdr names, and reserved names.
Detected-agent registration skips a seat named like an ephemeral one: its kind, a hyphen, then the unit and any short suffix, compared without regard to case, such as `codex-u12` for a `codex` seat.
Derive its owner from the workspace matched to `captains[].worker_workspace_id`; a fleet with one captain needs no derivation.
Use live herdr state for its name, kind, pane, tab, and workspace, without recording a second copy.
Count every ephemeral seat in the captain's budget lines.
Start a fresh seat on the same brief when its context fills instead of compacting it.
The monitor watches live seats automatically in the fleet's worker workspaces and retains ephemeral observations only in memory.

## Results by File

Name the result file in the brief and require the agent to write its result there before its final output.
Require its fixed last output line: `RESULT WRITTEN <path> <verdict>`.
Read the result file and require that completion line; never read the pane as the result or as proof of completion.
A missing result file or completion line leaves the unit unfinished, even when herdr says idle or done.
Capacity and queue waits can look finished.

## Clean Close

Run this checklist in order for an ephemeral or on-call seat and report every step.

1. Check its input box; if it holds unsent text that may be the operator's, stop, close nothing, and tell the captain.
2. Close the pane and its tab.
3. Remove the seat's temporary worktree and its landed branch, keeping an on-call agent's home.
4. Drop any hang-watch entry the captain manually added for this name.
5. Remove only the per-seat trust entries the captain added for this seat.

Keep unlanded work and report it rather than deleting it.
The tools never accept a trust dialog, and write a trust entry only under `--trust` on launch or relaunch ([spec](../../../docs/specs/fleet-config.md#the-trust-switch)).

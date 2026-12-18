# Fleet Roles and Lifetimes

## Identity and Role

Read [roles.yaml](roles.yaml) and the selected configuration's `roles` overrides before assigning work.
Keep one `role` per configured agent, separate from its name, kind, and lifetime.
Keep peers in a lane on the same role and dispatching lead.
Use the configured name's spelling for identity; use `<name>@<fleet>` across fleets and a bare name within the fleet.
Never assign `fleet-monitor` or an `operator*` name, in any case.
Let setup and configuration checks repair `@` to `_`, with a Note; never merge names that collide after repair.
Respect `read_only: true`: review and report without editing code.
Treat `dispatched: false` as an instruction not to dispatch work to that role, rather than a tool-enforced restriction.
A watcher's waiting is normal; its missing pane or stopping during assigned work still needs attention.

## Seed Instructions and Dispatch Briefs

When the role names a subagent, read its definition from the project's agent directory when present, else [agent_sources](../../../agent_sources/README.md).
Start the home `AGENTS.md` and every dispatch brief from that definition's body, without its frontmatter.
Append the project's specific instructions; the home instructions win when they disagree with the shared definition.
A role has one subagent definition, without a per-agent override or a specialization mapping.
Use the setup examples for a role with no subagent.
Keep an optional `specializations` string or list informational; no tool selects a role, definition, or skill from it.
Let the agent read the language and specialist skills it needs.

## Persistent and On-Call Agents

A configured agent defaults to `lifetime: persistent`, with its entry, home, instructions, inbox, and todos.
For `lifetime: on-call`, keep those same files and entry, start it only when its work is needed, and stop it when done.
Its dispatching lead or the admiral starts it through the configured launch tool and closes it with the checklist below.
Retain its entry, home, inbox, and todos for the next launch; remove only a separate temporary worktree when appropriate.
Never treat an absent on-call agent as an alarm; watch it only while running.
Do not put `ephemeral` in an entry.

## Ephemeral Agents

Launch an ephemeral agent in its own herdr tab for one or two units, using the herdr deployment procedure.
Give it no configuration entry, home, `AGENTS.md`, inbox, todos, roster, or tracking record.
Read the repository's instructions through its worktree and put the remaining instructions in its brief.
Name its kind, model, role, worktree, brief path, and result path in that brief.
Choose its name, or default to lowercase `<kind>-<unit>` with a short suffix for a second seat on the unit.
Before launch, check case-insensitive collisions against the configured names, live herdr names, and reserved names.
Detected-agent registration uses the [canonical ephemeral-name exclusion](../../../docs/specs/fleet-config.md#detected-agents); use that exclusion to keep a transient seat out of registration.
Derive its owner from the workspace matched to `leads[].worker_workspace_id`; a fleet with one lead needs no derivation.
Use live herdr state for its name, kind, pane, tab, and workspace, without recording a second copy.
Count every ephemeral seat in the lead's budget lines.
Start a fresh seat on the same brief when its context fills instead of compacting it.
The monitor watches live seats automatically in the fleet's worker workspaces and retains ephemeral observations only in memory.
Do not add ephemeral seats to a hang-watch list or a persistent seat watcher record.

## Results by File

Name the result file in the brief and require the agent to write its result there before its final output.
Require its fixed last output line: `RESULT WRITTEN <path> <verdict>`.
Read the result file and require that completion line; never read the pane as the result or as proof of completion.
A missing result file or completion line leaves the unit unfinished, even when herdr says idle or done.
Capacity and queue waits can look finished.

## Clean Close

Run this checklist in order for an ephemeral or on-call seat and report every step.

1. Check its input box; if it holds unsent text that may be the operator's, stop, close nothing, and tell the lead.
2. Close the pane and its tab.
3. Remove the seat's temporary worktree and its landed branch, keeping an on-call agent's home.
4. Drop any hang-watch entry the lead manually added for this name.
5. Remove only the per-seat trust entries the lead added for this seat.

Keep unlanded work and report it rather than deleting it.
The tools never accept a trust dialog or write a trust entry on the agent's behalf.

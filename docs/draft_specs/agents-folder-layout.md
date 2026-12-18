# Agents Folder Layout

## Status and Scope

Draft.
Proposed by the owner to simplify and standardize where a fleet's files live.
Open questions are at the end; answers are recorded there as they come.

## Proposed Layout

```text
<repo root>/
  AGENTS.md            # repo-wide instructions; fleet agents read it too
  agents/              # root folder for all agent-fleet agents
    AGENTS.md          # optional; shared instructions for every fleet agent
    fleet-config.yaml  # the fleet's configuration
    _data/             # shared records: todos, decision log, work log
    lead/              # the captain's folder
      _inbox/          # the captain's inbox
      AGENTS.md        # the captain's own instructions
    worker/            # same structure as lead/
    envoy/             # same structure as lead/
    +builders/         # lane folder: peers that work one lane
      AGENTS.md        # optional; shared instructions for the lane's peers
      builder1/        # a peer; same structure as lead/
      builder2/
```

- Each agent's folder holds its own `_inbox/` and `AGENTS.md`.
- Shared records move from per-purpose folders (`_todos/`, `lead/decisions.yaml`, `lead/worklog/`) into `agents/_data/`.
- Peers that work one lane sit in a lane folder, `agents/+<lane>/`; a leading `+` marks it; see [Peer Agents in Lanes](peer-agents.md).
- Instruction files read least specific first: user-wide, repo root `AGENTS.md`, `agents/AGENTS.md`, the lane's `AGENTS.md` for a peer, then the agent's own `AGENTS.md`.
- The tracked fleet file moves from the repo root to `agents/fleet-config.yaml`.

## Changes Elsewhere

Today's default `root: agent_files` with `{root}/{Name}/AGENTS.md`, `{root}/_inbox/{name}/`, and `{root}/_todos/todos.yaml` (docs/specs/fleet-config.md) changes to match.
Drafts that name the old paths are updated once the questions below are answered: meta-repos.md, peer-agents.md, fleet-setup-check.md, work-log.md, and the examples.

## Open Questions

1. Whether this layout is the default for every fleet or only for meta repositories, and what happens to existing `agent_files/` work roots.
   Answered by the owner: the default for every fleet, replacing `agent_files/`.
   No fallback to `agent_files/` and no move tool: the old layout ran in one personal fleet, which the owner migrates by hand.

2. Whether an agent's folder is named for the agent (`builder2/`) or its role, and where numbered peers that share one `AGENTS.md` keep their separate inboxes.
   Answered by the owner (superseded by item 5): named for the agent's lowercase base name.
   Numbered peers share one folder and its `AGENTS.md`, and each keeps its own inbox inside it: Builder and Builder2 use `agents/builder/_inbox/builder/` and `agents/builder/_inbox/builder2/`.
   An agent with no peers uses `agents/<name>/_inbox/` directly.
3. The file names inside `_data/`.
   Answered by the owner: `_data/todos.yaml`, `_data/decisions.yaml`, and `_data/worklog/` (the per-day work-log files in their month folders), all directly in `_data/`.
4. Whether `fleets.yaml` (several fleets in one repository) also moves under `agents/`.
   Answered by the owner: the preferred home for `fleets.yaml` is `${XDG_CONFIG_HOME:-~/.config}/agent-fleet/fleets.yaml`, for multi-fleet configuration and cross-fleet settings.
   A repository may also track `agents/fleets.yaml`, which is supported but not preferred; setup suggests the per-user file.
   A repository tracks `agents/fleet-config.yaml` for one fleet, or `agents/fleets.yaml` for several, never both.
   The per-user file wins over the tracked one, and neither is created when the other exists, as for `fleet-config.yaml`.

5. How peers that work one lane are laid out, marked, named, and addressed.
   Answered by the owner, replacing the numbered-name design of item 2:
   - Every agent has its own folder `agents/<name>/` with `_inbox/` and an optional `AGENTS.md`.
   - Peers of one lane sit in a lane folder, `agents/+builders/`, which holds a shared `AGENTS.md`; each peer has a subfolder, such as `agents/+builders/builder1/{_inbox/, AGENTS.md (optional)}` and `agents/+builders/builder2/_inbox/`.
   - A leading `+` marks a lane folder; the lane name is the folder name without it.
     `_` stays for non-agent data folders such as `_data` and `_inbox`, and `-` is rejected because a leading dash reads as a command option.
   - Agent names are free; tools never read numbers out of names.
   - Instruction order, least specific first: user-wide, repo-root `AGENTS.md`, `agents/AGENTS.md`, `agents/+<lane>/AGENTS.md`, the agent's own `AGENTS.md`; the most specific wins.
   - Kickoff identifies the agent from the folder it runs in, with no `--as`.
   - A todo may be assigned to a lane name (`assignee: builders`); a peer claims it (`claimed_by`) under the task lock before working, and is refused if another peer holds it; a todo may still name one agent.
   - Messages address agent names; a lane name as an address is refused with an error that lists the lane's agents.
   - Each peer keeps its own `agents` map entry with its own purpose, kind, and model, and there is no count shorthand; the entry gains `lane: <lane>`, which must match the folder, is derived from the folder when absent, and is an error on a mismatch.
   - Missing inboxes are still created for known agents, in their lane subfolder.

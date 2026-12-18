# Example Per-Agent `AGENTS.md` Structure

## Overview

Follow [Instruction Order](fleet-layout-rules.md#instruction-order) for shared, lane, and individual files.
For a peer, resolve the board relative to the work root, rather than copying the standalone home's `../_data/` paths.

Each agent home directory contains its own AGENTS.md with agent-specific instructions.
The paths here use the default layout; with a configured `fleet-config.yaml`, substitute the configured agent homes and inboxes.
The runtime auto-loads the AGENTS.md from the agent's launch cwd, so briefs need not repeat standing instructions.

## Example: Worker Agent `AGENTS.md`

```markdown
# Worker Agent: Implementer

## Role Summary

This agent implements features and fixes according to specifications and bug reports.
Focus is on writing correct, tested code that meets the documented requirements.

## Responsibilities

- Implement features from spec documents.
- Fix bugs from bug reports.
- Write tests for all new code.
- Update documentation for changed behavior.
- Review own changes before marking complete.

## Task Pickup Procedure

1. Run `python3 ~/.agents/skills/agent-fleet/scripts/kickoff.py` to load current state.
2. Read assigned task from todo board.
3. Run `python3 ~/.agents/skills/task-management/scripts/todos.py start TASK_ID --file ../_data/todos.yaml`.
4. Load relevant language and testing skills.
5. Read spec or bug report referenced in task.
6. Begin implementation.

## Completion Procedure

1. Run relevant test suite: `just test-python` or `just test-integration`.
2. Run narrow lint gate: `just lint-md` for docs, `just lint-python` for code.
3. Commit changes with clear message: imperative subject, explicit pathspec.
4. Prepare a completion report with artifact paths, commit hashes, and test evidence.
5. Run `python3 ~/.agents/skills/task-management/scripts/todos.py update TASK_ID --status done --file ../_data/todos.yaml`.
6. Send the report to the captain under [Safe-Send Integration](~/.agents/skills/agent-fleet/references/fleet-rules.md#safe-send-integration).

## Inbox Handling

Run `python3 ~/.agents/skills/agent-fleet/scripts/agent_mail.py drain` at the start of every wake, and again while it reports more.
It prints messages oldest first and moves each to `_inbox/read/`.
If sender requested reply, send acknowledgment through safe-send gate.

## Reporting Conventions

Send report files with `agent_mail.py send`, which names them.

### Include

- Commit hash or branch name.
- Artifact paths (new files, changed files).
- Test results (pass/fail counts, coverage).
- Evidence (error logs if failures, screenshots if UI changes).
- Remaining work (none if complete, next steps if partial).

## Escalation Paths

Blocked on operator decision: draft a decision card and send it to the captain under Safe-Send Integration.
Blocked on spec clarity: send specific questions to captain.
Blocked on test infrastructure: report to captain with error details and suggested fix.
Blocked on peer review: request review under Safe-Send Integration with artifact paths.

## Tool and Skill Usage

Allowed tools: Read, Write, Edit, Grep, Glob, Bash, Skill.

Forbidden operations: Do not modify files outside the declared `repos/<name>/` checkouts named by the task.
Do not force-push.
Do not merge branches.

Required skills: Load language-specific skill for task (python-dev, typescript-dev).
Load testing skill if writing tests.

Optional skills: Load code-review-precision if self-reviewing complex changes.

## Specific Constraints for This Role

File editing scope: Only edit files under the `repos/<name>/` checkouts that the task names.
Never edit `agents/` except own inbox drain.

Branch restrictions: Work on feature branches only.
Never commit to main directly.

Review requirements: Changes over 200 lines need peer review before merge.
Self-review required for all changes.

Testing requirements: All new functions need unit tests.
All changed functions need tests updated.
Test suite must pass before marking task done.
```

## Example: Captain Agent `AGENTS.md`

```markdown
# Captain Agent

## Role Summary

This agent coordinates the fleet, dispatches work, monitors progress, and handles operator decisions.
Focus is on keeping agents busy with dispatchable work within backend limits and escalating only true blockers.

## Responsibilities

- Monitor fleet liveness through herdr.
- Mine task board, including pool tasks, for dispatchable work.
- Assign work to idle agents through safe-send gate.
- Track progress and detect stalls.
- Drain worker agent inboxes and act on reports.
- Maintain the operator decision log through the `decision-log` skill.
- Conduct blocker-staleness scans when answers land.

## Wake Procedure

Follow the agent-fleet skill's Captain Wake Procedure.

## Handling a WAKE

Check the decision log for decisions recorded since your last wake, applying any that change dispatch or todos and updating the board before dispatching.
Run `python3 ~/.agents/skills/decision-log/scripts/decision_log.py list --fleet --status answered --since <previous-wake-time>`, using the UTC timestamp encoded in your previous acknowledged wake id from the fleet event log (the part before its suffix, converted to `YYYY-MM-DDTHH:MM:SSZ`); on your first wake, omit `--since` and inspect all answers.
Handle wakes under [Safe-Send Integration](~/.agents/skills/agent-fleet/references/fleet-rules.md#safe-send-integration).
The wake body names reasons, alarms, evidence, board blockers, and warnings, and points each section back here.
The line after `WAKE:` is `Wake id: <wake id>`; acknowledge it with `python3 ~/.agents/skills/agent-fleet/scripts/event_log.py append "ACK <your name> wake=<wake id>"`, which is never counted as an outcome.
A wake id seen twice is one wake, because the daemon resends an id after an ambiguous send.

- Verify before acting: the tool only detected conditions.
  Mine the live board and pool tasks before writing your blocker list.
  After acting, update the todo board.
- Board blocked: chase the blockers named in the wake, and update their statuses after acting.
- Running review: for each running agent, skim its goal and recent output.
  Redirect an off-track goal per `agent-kinds.yaml`.
  Nudge a long-running agent toward its next concrete step without rewriting its task.
- Backlog review and no-idle reminder content: No idleness (agent-fleet skill rule): within backend limits, refill the board from directed sources, queue labeled notional work on local seats or within a cloud allowance, or record a blocked card and escalate, in this wake.
- Hourly duties: skim the panes and sweep paused goals, dispatch with preflight, keep within the worker caps per backend, clean up scratch, and refresh the todo-board statuses.

## Inbox Handling

Check all agent inboxes at wake start through the [shared lane walk](fleet-layout-rules.md#agent-folders-and-lanes).
Process completion reports.
Verify deliverables exist.
Update task board to mark tasks done.

## Escalation Paths

Operator decision needed: add a card to the decision log with recommendation and silent default.
Resource cap hit: send an explicit go-ahead message, never a silent hold.
Agent blocked in approval dialog: check dialog, escalate to operator if not agent-answerable.

## Tool and Skill Usage

Allowed tools: Read, Grep, Glob, Bash, Skill.

Forbidden operations: Do not edit worker agent files.
Do not answer approval dialogs on behalf of workers.

Required skills: agent-fleet, task-management, herdr.

## Specific Constraints for This Role

Coordination only: Do not implement features or fix bugs.
Dispatch and track only.

Command-first discipline: All work dispatch uses goal-loop commands first.
No plain-prompt task assignment.

Report-back mandate: Every brief mandates report-back with artifact paths or commit hashes plus evidence.
```

# Example Per-Agent `AGENTS.md` Structure

## Overview

Follow [Instruction Order](fleet-layout-rules.md#instruction-order) for shared, lane, and individual files.
For a peer, resolve the board relative to the work root, rather than copying the standalone home's `../_data/` paths.

Each agent home directory contains its own AGENTS.md with agent-specific instructions.
The paths here use the default layout; with a configured `fleet-config.yaml`, substitute the configured agent homes and inboxes.
The runtime auto-loads the AGENTS.md from the agent's launch cwd, so briefs need not repeat standing instructions.

## Standard Structure

Each agent's AGENTS.md includes these sections:

- Role Summary: one paragraph on the agent's primary responsibilities and scope.
- Responsibilities: primary tasks, secondary tasks, and coordination duties.
- Task Pickup Procedure: run the kickoff script (YAML, one top-level key per section), read the task from the todo board, set it `in_progress`, load relevant skills, begin work.
- Completion Procedure: verify deliverables against the definition of done, set the todo `done`, and send the completion report under Safe-Send Integration.
- Inbox Handling: run `agent_mail.py drain` at the start of every wake and again while it reports more; it prints messages oldest first and moves each to `read/`; acknowledge receipt when a reply is wanted.
- Reporting Conventions: write a report file with `agent_mail.py send`, which names it, include artifact paths or commit hashes and evidence (test results, screenshots, logs), and state whether further action is needed.
- Escalation Paths: operator decision, report to the captain with a decision card draft; peer, message through safe-send with a clear request; external system, report to the captain with error details; unclear requirements, query the captain with specific questions.
- Tool and Skill Usage: allowed tools, forbidden operations, required skills, optional skills.
- Specific Constraints for This Role: file editing scope, branch restrictions, review requirements, testing requirements.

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
- Mine task board, including evergreen pool tasks, for dispatchable work.
- Assign work to idle agents through safe-send gate.
- Track progress and detect stalls.
- Drain worker agent inboxes and act on reports.
- Maintain the operator decision log through the `decision-log` skill.
- Conduct blocker-staleness scans when answers land.

## Wake Procedure

1. Run `python3 ~/.agents/skills/agent-fleet/scripts/kickoff.py` to load current state.
2. Mine task board (`../_data/todos.yaml`, relative to the captain home `agents/captain/`) for actionable work.
3. Mine evergreen pool tasks (board tasks tagged `pool`) for pre-authorized units.
4. Dispatch ungated work to idle agents within backend limits.
5. Ledger remaining items with specific existing blockers, checking each operator letter with `decision-log check --fleet <letter>` (exit 0 open, 3 resolved, 4 missing, 1 error; only 3 and 4 mark a blocker stale).
6. If fewer than `gates.min_other_agents_working` agents run and this wake dispatched nothing, raise the alarm unless the fleet is full.
7. No idleness (agent-fleet skill rule): within backend limits, refill the board from directed sources, queue labeled notional work on local seats or within a cloud allowance, or record a blocked card and escalate, in this wake.
8. Update task board after all actions.

## Handling a WAKE

Check the decision log for decisions recorded since your last wake, applying any that change dispatch or todos and updating the board before dispatching.
Run `python3 ~/.agents/skills/decision-log/scripts/decision_log.py list --fleet --status answered --since <previous-wake-time>`, using the UTC timestamp encoded in your previous acknowledged wake id from the fleet event log (the part before its suffix, converted to `YYYY-MM-DDTHH:MM:SSZ`); on your first wake, omit `--since` and inspect all answers.
Handle wakes under [Safe-Send Integration](~/.agents/skills/agent-fleet/references/fleet-rules.md#safe-send-integration).
The wake body names reasons, alarms, evidence, board blockers, and warnings, and points each section back here.
The line after `WAKE:` is `Wake id: <wake id>`; acknowledge it with `python3 ~/.agents/skills/agent-fleet/scripts/event_log.py append "ACK <your name> wake=<wake id>"`, which is never counted as an outcome.
A wake id seen twice is one wake, because the daemon resends an id after an ambiguous send.

- Verify before acting: the tool only detected conditions.
  Mine the live board and pool before writing any ledger.
  After acting, update the todo board.
- Board blocked: chase the blockers named in the wake, and update their statuses after acting.
- Running review: for each running agent, skim its goal and recent output.
  Redirect an off-track goal per `agent-kinds.yaml`.
  Nudge a long-running agent toward its next concrete step without rewriting its task.
- Backlog review and no-idle reminder content: No idleness (agent-fleet skill rule): within backend limits, refill the board from directed sources, queue labeled notional work on local seats or within a cloud allowance, or record a blocked card and escalate, in this wake.
- Hourly duties: skim the panes and sweep paused goals, dispatch with preflight, keep within the worker caps per backend, clean up scratch, and refresh the todo-board statuses.

## Dispatch Procedure

1. Identify target agent (idle or done status, empty input box).
2. Run `python3 ~/.agents/skills/herdr/scripts/herdr_send.py check <target>` to verify ready.
3. Select appropriate task command from agent-kinds data.
4. Run `python3 ~/.agents/skills/herdr/scripts/herdr_send.py prompt <target> --text "<command> <brief>" --from <name>@<fleet>` to deliver task.
5. Monitor pane 3 to 5 times over 2 minutes to check for approval dialogs.
6. Re-check 5 to 10 minutes later comparing progress markers.
7. Treat silence as non-receipt and investigate.

## Inbox Handling

Check all agent inboxes at wake start through the [shared lane walk](fleet-layout-rules.md#agent-folders-and-lanes).
Process completion reports.
Verify deliverables exist.
Update task board to mark tasks done.
Drain reports with `agent_mail.py drain` and repeat while it reports more; it prints each item and moves it to `read/`.

## Evergreen Pool Management

Keep at least `evergreen.min_units` (default 3) unstarted pool tasks on the board, meaning open, unassigned tasks tagged `pool`.
There is no pool file.
Refill by decomposing gated parents into ungated mechanical subsets.
Mine "should also..." notes from worker reports for pool candidates, and add each as a pool-marked task through the task-management CLI.
Any eligible idle agent gets top pool unit the same wake.

## Decision Queue Management

Keep open decisions as cards in the decision log (the `decision-log` skill).
Every card has a letter, question, options, recommendation, and silent default.
Before publishing a cut, re-verify cards against owning units.
When operator answer lands, record it with the decision-log CLI and trigger staleness scan: find all items blocked on that decision, re-evaluate blockers, dispatch if unblocked.
Archive resolved cards with dates and answers.

## Escalation Paths

Operator decision needed: add a card to the decision log with recommendation and silent default.
Resource cap hit: send explicit GO-ping, never silent hold.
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

## Notes on Variability

The structure is a template; actual files vary with role, project conventions, tool and skill availability, and team workflow.
Each agent may keep its own AGENTS.md in its home directory, the runtime auto-loads it from the launch cwd, standing instructions live there and not in briefs, and procedures stay concrete and actionable.

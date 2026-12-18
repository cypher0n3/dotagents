---
name: herdr
description: Control Herdr panes, tabs, workspaces, and other agents. Use this skill when the user mentions Herdr, and only then.
user-invocable: true
disable-model-invocation: false
---

# Herdr

The `herdr` CLI controls Herdr's workspaces, tabs, panes, and recognized coding agents.

Run `test "${HERDR_ENV:-}" = 1` first; if it fails, say you are not inside Herdr and stop.
`herdr --help` and `herdr --skill` give the syntax; the binary is authoritative.
Never run bare `herdr`, which launches the TUI, and never probe a mutating command by omitting arguments.

## Panes and Agents

Control commands return JSON, with errors as JSON on stderr and exit 1 (syntax errors exit 2); `pane read` and `agent read` print plain text.
IDs such as `w1`, `w1:t1`, and `w1:p1` are opaque, never reused, and scoped to one server; rediscover them on another host.
Use pane commands for shells and agent commands when Herdr must validate the agent.
Target agents by pane ID or unique name; read your own location from `HERDR_WORKSPACE_ID`, `HERDR_TAB_ID`, and `HERDR_PANE_ID`, or pass `--current`.
`idle` and `done` are ready, `working` is busy, `blocked` is an approval or question dialog, and `unknown` is unclassified, not finished.

Unless the user directs otherwise, open a new tab instead of a sibling pane, and create no workspace, worktree, or other working directory; when splitting, split wide panes right and narrow or tall ones down.
Deploy an agent in its own tab: `herdr tab create --workspace <wX> --cwd <path> --label <Name> --no-focus`, then in that tab's pane `herdr agent start <name_lower> --pane <wX:pX> --kind <kind>` at its shell prompt, with native arguments after `--`, then set its thread name to `<Name>` with its kind's `session_naming`.
To redeploy, exit with its `exit_command` from [agent-kinds.yaml](../agent-fleet/references/agent-kinds.yaml) and resume by default in the same pane of its existing tab under the [agent-fleet relaunch rule](../agent-fleet/SKILL.md#launching-agents).
A timeout or `agent_prompt_stalled` does not prove the prompt went undelivered; read the agent before resubmitting.
Read with `--source visible`, `recent`, `recent-unwrapped` (best for logs), or `detection`; for an alternate-screen TUI, ask the agent to write long output to a file.

## Sending to Agents

Follow [Fleet Message Routing](references/safe-send.md#fleet-message-routing) for agent-message routing, content placement, and documented last-resort sends.
Run `herdr_send.py prompt TARGET --text "MESSAGE" --from NAME@FLEET` to send, adding `--reply` when you expect an answer; tier 1 accepts short multi-line text for claude, pi, and codex, and every other kind and tier folds line breaks into ` / `, and a line after the first that starts with `[agent` or `[operator` is refused.
Omit `--from` only when the caller pane names exactly one configured agent; use the map key's spelling and derive its role from configuration.
Reject the removed `--from-role` and `--role` flags; they are not aliases.
Record an open question or review finding you send in the decision log first, as the `decision-log` skill's "When to Record" section requires.
The wrapper prefixes the line with `[agent <name>@<fleet> (<role>)@<pane>, not operator]`, adding `, reply wanted` before the `]` with `--reply`; `--from operator` and any `operator*` name are refused.
Send a slash command with `--no-header`, as in `--text "/name builder" --no-header` for a pi agent, so it starts the line; any other text is a usage error (`2`).
Its arguments arrive unlabelled, and the target cannot tell them from operator input, so keep them free of instructions.
It never types over unsubmitted text: it saves the message, retries until the input box reads empty, then sends, delivering older saved messages to that target first.
Send to a `working` target as to an idle one: each agent queues or steers a message it receives while working, and the wrapper steers through the kind's own method where one is verified (see [Safe Sends](references/safe-send.md#steering)), so rely on that built-in handling and never add `--disable-working` routinely or build your own queuing on top.
Run `herdr_send.py check TARGET` to test readiness without sending, and `herdr_send.py run PANE --text "COMMAND"` for a shell pane.
Every command prints one JSON line (`--yaml` for YAML); act on its `next_step`.
`prompt` waits at most 10 seconds by default; a message still refused then is `queued` (exit 0) for a background deliverer that sends it with every check once the target is ready, so do not wait on it or resend it; check `pending list` when delivery matters, and pass `--wait N` to wait for confirmation instead.
An identical `prompt` within 60 seconds returns the existing `message_id` instead.
`--again` sends a new copy instead of returning that message.
Change saved messages, kept under `$HERDR_SEND_STATE_DIR` (else `$XDG_STATE_HOME/herdr-send`, default `~/.local/state/herdr-send`), only with `herdr_send.py` (`prompt` saves them; `pending list` and `pending drop` manage them); never edit or delete them directly or with any other tool.
Never clear or submit someone's typed text, and never answer another agent's blocked dialog without the user's approval.
Silence is not receipt; confirm delivery when it matters.
Callers outside herdr, such as services, add `--external-caller`.
If `prompt` refuses for `no_profile`, `unrecognized_chrome`, or `target_missing`, retry with `--tui KIND`, then with `--raw-fallback` as well; follow Safe-Send Integration for the documented last resort.
See [Safe Sends](references/safe-send.md) for retries, saved messages, and exit codes, and [Command Examples](references/command-examples.md) for usage.

Use the `grok` profile for Grok Build, with `--tui grok` for tier 2; it sends no extra Enter, and its frame shapes and steering limits are in [Safe Sends](references/safe-send.md#grok).

Herdr has no `xorc` kind, so `herdr agent prompt` and `herdr agent start` refuse Xorc, though `agent list`, `get`, `wait`, and `read` work; send with `herdr_send.py prompt TARGET --tui xorc`.
Before you dispatch, unblock, or close an agy agent, read [Antigravity (agy) Agents in Herdr](references/agy-agents.md); never pick a persist or always-allow option in an agy dialog.
A script that follows lifecycle events through herdr's socket API uses `scripts/herdr_lib/events.py`; read [Event Stream](references/event-stream.md) first.

## Team Workflow

Expect long-lived sessions, one per role, sharing one git checkout; identify roles from the pane title or agent list, never hard-coded names.
Give each agent a defined role so the agents can sort the work out among themselves.
If you use the agent-fleet skill, use its roles.
Otherwise, for example: Architect for the spec and rules, Integrator for the plan and commits, Reviewer for re-validation, and Coordinator for routing work between them.
Keep durable state in committed files with one owner per file; code goes through git.

## Safety

Use `--no-focus` for background work unless asked.
Do not close workspaces, tabs, panes, or sessions you did not create, and never add `--group` to `herdr workspace close`.
Use `--trust-repository` only after the user verifies the repository.
Never run `herdr server stop` unless the user means to stop every pane, never kill the main process, and use a named `--session` for tests.
Check `herdr status` before relying on newer features; a missing method is not permission to stop or upgrade the server.
Change machine profiles only when asked.

`herdr_send.py` accepts switches in any position, a few synonyms, and enumerated values in any case, and shows a corrected example on a usage error.
Several sends can come from one YAML or JSON document with `--input FILE`; `--help` shows the format and an example.
Piped text with no `--text`, `--file`, or `-` is the message.

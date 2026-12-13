# Safe Sends

`scripts/herdr_send.py` delivers a message to another agent only when the target's input box reads empty, so it never types over someone's unsubmitted text.

## Checks

Each attempt refuses a target that is `blocked`, reports `interactive_ready` false, or changes state during the checks.
A `working` target passes these checks by default, because every supported agent queues or steers a message it receives while working; sends rely on that built-in handling instead of rebuilding queuing in the caller.
`--disable-working` refuses a working target with exit 12; it is a rare opt-in for a caller that must not reach a busy agent at all, not for routine use, and forcing it on every send duplicates the agent's own queuing.
It then reads the screen through the TUI's profile in [`tui-profiles.json`](../assets/tui-profiles.json) and accepts only known empty shapes; anything else is typed text.
Idle prompts, placeholders, and status bars are matched by exact text, so typed text identical to one of them reads as empty.
If `check` refuses an idle agent, report it rather than bypassing the gate.
An empty prompt row whose unknown lines sit below a blank line or known chrome, such as a new status bar, is refused as `unrecognized_chrome` rather than `typed_text`.
An unknown line directly below an empty prompt row, before any blank line or known chrome, is a typed continuation line and is refused as `typed_text`.

## Send Tiers

Try each tier in order, and move on only when the one before refused for a profile or detection reason.
Every report's `tier` field says which tier passed, and `raw_fallback_reason` names the refusal that allowed tier 3.

1. `prompt TARGET`: the detected kind's profile, sent through `herdr agent prompt`.
2. `prompt TARGET --tui KIND`: that kind's profile, sent through `herdr pane run`, which types the text and presses Enter; Xorc always uses this tier.
3. `prompt TARGET --tui KIND --raw-fallback`: the caller opts in, and the wrapper sends through `herdr pane run` without proving the input box empty.

Tier 3 applies only when the checks refuse with `no_profile`, `unrecognized_chrome`, or `target_missing` for a target given by exact pane ID; every other refusal, including `typed_text`, still refuses.
Before a tier-3 send the wrapper still reads the agent state and the visible screen, and it refuses a `blocked`, `working`, `unknown`, or not-ready agent, typed text the profile can identify, and any busy or dialog sign such as `esc to interrupt`, `ctrl+c to stop`, queued messages, `(y/n)`, or a trust prompt.
The tier-3 report shows `input: unverified`, the message is saved and logged like any other, and older saved messages for the target go out the same way first.
Never call `herdr agent prompt` or `herdr pane send-text` directly to message an agent; tier 3 is the raw path, so audit greps still show only the wrapper.

## Retries and Saved Messages

Retries back off from `--interval` (2 s), doubling to 30 s with jitter, for `--wait` seconds: 180 for `prompt` and 0 for `check`; `--wait 0` is one attempt.
Exits `13`, `14`, `20`, and `21` and a missing TUI profile without `--raw-fallback` stop at once.

`prompt` saves each message before sending.
A timed-out message stays saved (`kept: true`), and the next `prompt` to that target delivers it first.
A message whose send failed is never resent, since herdr may already have typed it.
Run `pending list [TARGET]` to see saved and dead messages; it also expires old ones.
Run `pending drop ID` or `pending drop --target TARGET --all` to cancel.
Saved messages keep the sender's `--from-role`; `pending list` and `pending drop --target TARGET` take `--from-role ROLE` to act only on that role's messages, and messages saved before roles were stored never match.
Bulk drops claim each message by rename, so one another caller is sending at that moment is skipped.
`pending drop --target TARGET --from-role ROLE` drops a subset of what `--target TARGET --all` already may, so it grants no new power.

## External Callers

A caller outside any herdr pane, such as a systemd service, runs `prompt` with `--external-caller --from-role ROLE`.
The flag skips only the `HERDR_ENV` check (exit `14`) and needs `--from-role`, which the header shows as `<role>@ext` in place of `<role>@<pane>`.
The own-pane check does not apply; every other check and saved-message rule still does.
The flag is a usage error (`2`) when `HERDR_ENV=1` or `HERDR_PANE_ID` is set, so an agent in a pane cannot claim to be external.
Roles are compared without regard to case, and two are reserved.
`leader-wake` is accepted only with `--external-caller`, so a pane agent cannot pose as the leader-wake daemon by mistake.
`operator`, and any role starting with `operator`, is refused for every sender, so no agent message can pose as the operator.
herdr_send keeps no send log; an external send's report carries `external_caller: true` and `from_role`, so the caller's own log, such as the service journal, records it.
The `pending` commands never check `HERDR_ENV`.
Dead messages are reported once, to the next `prompt` caller for that target, with their `sender_pane`.
The `HERDR_ENV` and `HERDR_PANE_ID` check guards against mistakes and is not a security boundary.
A pane able to unset its environment can still pose as `leader-wake`, but only for lines in the `WAKE` ping format.
The path and reasons of a `WAKE` ping are free text and can carry operator-looking prose.

## Sending Without a Header

`--no-header` drops the `[agent <role>@<pane>, not operator]` header so that a slash command starts the line.
It accepts only a one-line slash command, such as `/name builder`, after one trailing newline is stripped.
The line must start with a command token, a `/` followed by a letter and then letters, digits, `_`, `:`, `.`, or `-`, so a bare `/` or a `/` followed by a space is refused.
Any arguments after the token are free text that arrive unlabelled, and the target cannot tell them from operator input.
Keep the arguments of a headerless slash command free of instructions.
Any other text is a usage error (`2`), so only a one-line slash command or a leader-wake `WAKE` or `REPORT` ping can go without the header.
The remaining exposure is the free arguments of a slash command and the path and reasons of a leader-wake ping.
The one exception is the leader-wake daemon: `--external-caller --from-role leader-wake` may send its `WAKE <path>: <reasons>` ping to a lead, or its `REPORT: <path>` ping to a coordinator, without a header, since the reserved role and the fixed prefix identify it; any other line from that role still needs the header.
The path and reasons of these pings are free text and can carry operator-looking prose.

## Exit Codes

- `0`: sent, ready, listed, or dropped.
- `2`: a usage error, such as a misused `--external-caller`, a reserved `--from-role`, or `--no-header` with text that is not a one-line slash command; fix the command.
- `10`: typed text, an unrecognized status line, no input box or prompt row, a state change during the checks, a tier-3 busy sign, or no TUI profile; wait, and pass `--tui` or add a profile if none matched.
- `11`: a blocked dialog was still open; ask the user.
- `12`: working with `--disable-working`, an `unknown` state, a missing state field, or not ready; report it.
- `13`: a missing, ambiguous, own-pane, wrong-kind, or agent-owned `run` target, or result `dead` when another caller dropped or expired your message; fix the target, or resend.
- `14`: not inside Herdr; stop, or pass `--external-caller` when running outside herdr on purpose.
- `20`: a herdr command failed; inspect the error.
- `21`: invalid text, a missing header part, or an unreadable `--file`; fix the input.

For `10`, `11`, and `12`, the target was still refusing when the wait ran out.

# Safe Sends

`scripts/herdr_send.py` delivers a message to another agent only when the target's input box reads empty, so it never types over someone's unsubmitted text.

## Checks

Each attempt refuses a target that is `blocked`, reports `interactive_ready` false, or changes state during the checks.
A `working` target passes these checks by default; each agent queues or steers a message it receives while working in its own way, and sends rely on that built-in handling, through the profile's steer method below, instead of rebuilding queuing in the caller.
`--disable-working` refuses a working target with exit 12; it is a rare opt-in for a caller that must not reach a busy agent at all, not for routine use, and forcing it on every send duplicates the agent's own queuing.
It then reads the screen through the TUI's profile in [`tui-profiles.json`](../assets/tui-profiles.json) and accepts only known empty shapes; anything else is typed text.
Frame rules, footers, and status bars are matched by shape, not wording, so a release that rewords a label, status, or spinner still reads as chrome.
A frame rule is a line that begins at column 0 with a box-drawing rule character (`─` or `━`), ends with one, and holds a run of at least 20; anything between its ends, such as status labels, spinners, or a folder, is ignored, so a TUI release that relabels its rules still matches; a profile without `frame_rule_regex` or `prompt_regex` uses this shared shape, and Grok sets its own for its `╭╮╰╯` box.
The input box is the lines between the last two frame rules, and only when the top rule is no wider than the bottom one and at most 5 columns narrower (room for a titled top rule); otherwise a rule pasted into a draft could pass for the top rule, so the send is refused.
A rule pasted at column 0 and within 5 columns of the pane width still passes for the top rule; that gap remains.
A framed box reads as empty only when it holds exactly one line, the prompt row; a second line, even a blank one, is typed text.
A footer counts only as the trailing block of the screen, below a blank line, and each of its pieces is anchored to one fixed word, such as Codex's `Context N% used` or Cursor's `models N% used`, so a draft cannot pass as a footer.
Idle prompts and placeholders are still matched by exact text, since a looser placeholder would read typed text as empty; typed text identical to one of them reads as empty.
A profile with `faint_is_suggestion` reads the screen with `--ansi` and drops faint text (SGR 2) before matching, because Claude Code draws a suggested prompt in faint text inside an empty input box; text not drawn faint still counts as typed.
If `check` refuses an idle agent, report it; do not bypass the gate.
An empty prompt row whose unknown lines sit below a blank line or known chrome, such as a new status bar, is refused as `unrecognized_chrome` rather than `typed_text`.
An unknown line directly below an empty prompt row, before any blank line or known chrome, is a typed continuation line and is refused as `typed_text`.

## Send Tiers

Try each tier in order, and move on only when the one before refused for a profile or detection reason.
Every report's `tier` field says which tier passed, and `raw_fallback_reason` names the refusal that allowed tier 3.

1. `prompt TARGET`: the detected kind's profile, sent through `herdr agent prompt`, which delivers short multi-line text as one bracketed paste for claude, pi, and codex; other kinds and the raw tiers fold line breaks into ` / `, and a later line in the exact form of a header is prefixed with a pipe and a space (`|` then space).
   In an agent fleet, content placement follows the agent-fleet skill's Safe-Send Integration.
2. `prompt TARGET --tui KIND`: that kind's profile, sent through `herdr pane run`, which types the text and presses Enter; Xorc always uses this tier.
3. `prompt TARGET --tui KIND --raw-fallback`: the caller opts in, and the wrapper sends through `herdr pane run` without proving the input box empty.

Tier 3 applies only when the checks refuse with `no_profile`, `unrecognized_chrome`, or `target_missing` for a target given by exact pane ID; every other refusal, including `typed_text`, still refuses.
Before a tier-3 send the wrapper still reads the agent state and the visible screen, and it refuses a `blocked`, `working`, `unknown`, or not-ready agent, typed text the profile can identify, and any busy or dialog sign such as `esc to interrupt`, `ctrl+c to stop`, queued messages, `(y/n)`, or a trust prompt.
The tier-3 report shows `input: unverified`, the message is saved and logged like any other, and older saved messages for the target go out the same way first.
In an agent fleet, the agent-fleet skill's Safe-Send Integration documents the last resort for a missing or broken wrapper.

## Steering

A message to a working target should steer the running turn, so the agent reads it at its next step rather than after the turn.
Each profile in [`tui-profiles.json`](../assets/tui-profiles.json) names one `steer` method:

- `enter`: the submitting Enter steers; nothing more is sent (pi, codex, xorc).
- `enter_then_enter`: Enter queues the message, and a second Enter on the empty input box moves it into steering (cursor).
- `setting`: the agent is configured to steer, so nothing more is sent; no profile uses it yet.
- `none_verified`: no steering method is verified, so the message is sent as before and may queue behind the turn (claude, agy).

Claude, agy, and the cursor second Enter still await live confirmation; a method other than `none_verified` needs a live test first.
For `enter_then_enter`, the wrapper presses a second Enter only when the target was `working` at the check, the input box reads empty, and it can see the queued message without a `· steering` mark; otherwise it reports `sent_not_steered`.
It never presses a third Enter, which would interrupt the turn, and never resends the text.
Each send's report carries a `steer` block with `method` and `result`:

- `agent_handles`: the method sends no extra key (`enter`, `setting`, or `none_verified`).
- `steered`: the second Enter was sent after confirmation, or the message already showed as steering, so none was pressed.
- `not_needed`: the target was not working at the check, so the message started a turn and nothing was queued.
- `sent_not_steered`: the message was sent, but the second Enter failed or could not be confirmed; `detail` says why, and the message may be queued behind the turn.

### Grok

Use the `grok` profile for detected Grok Build seats or pass `--tui grok` for tier 2.
The profile checks the whole visible screen for queued follow-ups or an `Enter:send now` footer before proving the framed input empty.
Either sign refuses as `unsafe_submit` with exit 10 on both tiers, even with an empty prompt row, because the submitting Enter could force a queued message and cancel the turn.
Wait for Grok to drain the follow-up; never press send-now or clear queued input to bypass this check.
Welcome, idle, working, and narrow empty boxes are supported, including a top border that carries the session name after `/rename`; the bottom border may carry any label, so a new model, effort, or mode name still frames the box; typed and multi-line drafts and the folder-trust dialog refuse.
Grok steering is unverified: never send a second Enter, because its send-now action can cancel the turn.
When an operator wants next-step steering, recommend `[ui].follow_up_behavior = "steer"` in Grok's user config, as its [configuration reference](https://github.com/xai-org/grok-build/blob/main/crates/codegen/xai-grok-pager/docs/user-guide/26-config-reference.md) documents; never edit configuration while sending.
Both wrapper tiers fold Grok line breaks.

## Retries and Saved Messages

Retries back off from `--interval` (2 s), doubling to 30 s with jitter, for `--wait` seconds: 10 for `prompt` and 0 for `check`; `--wait 0` is one attempt.
Exits `13`, `14`, `20`, and `21` and a missing TUI profile without `--raw-fallback` stop at once and are never queued.

`prompt` saves each message before sending.
A timed-out message stays saved (`kept: true`) and is handed to the background deliverer below; the next `prompt` to that target also delivers it first.
A message whose send failed is never resent, since herdr may already have typed it.
Run `pending list [TARGET]` to see saved and dead messages, which also expires old ones, and `pending drop ID` or `pending drop --target TARGET --all` to cancel.
Saved messages keep the sender's `--from`; `pending list` and `pending drop --target TARGET` take `--from NAME` to act only on that sender's messages; a bare-name filter matches that name in the target's fleet.
Bulk drops claim each message by rename, so one another caller is sending at that moment is skipped.
`pending drop --target TARGET --from NAME` drops a subset of `--target TARGET --all`, so it grants no new power.
An identical `prompt` within 60 seconds returns the existing `message_id`; `--again` sends a new copy instead.
Saved messages live under `$HERDR_SEND_STATE_DIR`, else `$XDG_STATE_HOME/herdr-send`, default `~/.local/state/herdr-send`; change them only with `herdr_send.py`, never by editing or deleting the files.

## After the Send

Text and Enter go in one step on every tier; the wrapper never splits them.
Right after the send it re-reads the agent state once, before any steering key.
If the pane is now `blocked`, a prompt opened after the last check and the message may not have arrived.
herdr's state does not say which kind of prompt it is, so the report always allows that the text was entered in it, which matters for a password or key prompt or a form.
The result is `unconfirmed`, with exit `11`, `may_have_been_entered: true`, and the visible screen as `blocked_screen`.
The message moves to `dead/` as `unconfirmed_blocked`: it is not `sent`, never resent, and no key is sent after it, not even a steering Enter.
Read the pane; answer the prompt only with the user's approval, and resend only if the message is still needed.
The re-read records its status as `post_send_status` in `status_at_return`; steering still uses the status the passing check saw.
A failed re-read cannot show a prompt, so the send stays `sent` with `post_send_error` in `status_at_return`.

Nothing else goes to a pane after an unconfirmed send, from the caller or the background deliverer: every message still waiting for that pane, from any sender, moves to `dead/` as `not_sent_earlier_unconfirmed`.
The `prompt` report gives `not_sent_count`, and the deliverer logs how many.
When the unconfirmed message is an older saved one, the caller's own message is among them, and its `prompt` returns `result: unconfirmed` with `unconfirmed_message_id` (the older one), the screen, `may_have_been_entered: true`, and `sent: false`; resend it after reading the pane.
Senders learn of them as dead messages on their next `prompt` to the pane.

## Background Delivery

A `prompt` whose message is still refused when `--wait` runs out returns at once with `result: queued`, `kept: true`, the `message_id`, and exit 0; only `result: sent` means delivered; `result: unconfirmed` does not (After the Send).
It first starts the pane's background deliverer, `herdr_send.py deliver PANE`, detached in a new session so it outlives the caller, unless one already runs; the report's `deliverer` field reads `started` or `running`, and `log` names the log file.
Pass `--wait N` to wait for confirmation instead, and `--no-handoff` to keep the old result (`timeout` or `refused`, with the refusal's exit code) without starting a deliverer, as the fleet-monitor daemon does before it drops a stale wake.
If the deliverer cannot start, as on native Windows, the report carries `handoff_error`, keeps the old result and exit code, and the message stays saved.

One deliverer runs per pane: it holds an exclusive lock on the pane's `deliverer.lock` in the state directory, so a second one exits at once, and the lock goes when the process ends, even after a crash.
It sends the pane's saved messages oldest first through the same claim, sent, and expiry steps as `prompt`, with every check on every attempt, the steer method included, so it never types over text; it keeps no queue of its own.
A message that is still refused when it expires moves to `dead/` as `expired`, a pane that herdr no longer lists kills its messages as `target_gone`, a herdr failure is retried, and any other hard refusal kills the message as `failed_<reason>`.
A dropped message is no longer waiting, so the deliverer never sends it.
The deliverer exits when nothing waits.
It sweeps before every attempt, so a claim left by a caller that crashed mid-send is retired as `interrupted_during_send` after a minute instead of holding up the messages behind it, and it logs `expired` only when its own kill moved the message.
It logs every event, one line each, to `deliverer.log` in the state root (`$XDG_STATE_HOME/herdr-send` by default); `pending list` shows waiting, recently `sent` (kept an hour), and dead messages, and the next `prompt` to the pane reports dead ones.

## External Callers

A caller outside any herdr pane, such as a systemd service, runs `prompt` with `--external-caller --from NAME`.
The flag skips only the `HERDR_ENV` check (exit `14`) and needs `--from`, which the header shows as `<name>@<fleet> (<role>)@ext` in place of `<name>@<fleet> (<role>)@<pane>`.
The own-pane check does not apply; every other check and saved-message rule still does.
The flag is a usage error (`2`) when `HERDR_ENV=1` or `HERDR_PANE_ID` is set, so an agent in a pane cannot claim to be external.
Sender names are compared without regard to case, and two are reserved.
`fleet-monitor` is accepted only with `--external-caller`, so a pane agent cannot pose as the fleet-monitor daemon by mistake.
`operator`, and any name starting with `operator`, is refused for every sender, so no agent message can pose as the operator.
The `pending` commands never check `HERDR_ENV`.
Dead messages are reported once, to the next `prompt` caller for that target, with their `sender_pane`.
The `HERDR_ENV` and `HERDR_PANE_ID` check prevents mistakes; it is not a security boundary.

## Sending Without a Header

A `--no-header` send takes one slash command line, after one trailing newline is stripped.
The line must start with a command token, a `/` followed by a letter and then letters, digits, `_`, `:`, `.`, or `-`, so a bare `/` or a `/` followed by a space is refused.
Arguments after the token arrive unlabelled, and the target cannot tell them from operator input, so keep them free of instructions.

## Exit Codes

- `0`: sent, queued for the background deliverer (`result: queued`), ready, listed, or dropped.
- `2`: a usage error, such as a misused `--external-caller`, a reserved `--from`, or `--no-header` with text that is not a one-line slash command; fix the command.
- `10`: typed text, an unrecognized status line, no input box or prompt row, a state change during the checks, an unsafe submit action, a tier-3 busy sign, or no TUI profile; wait, and pass `--tui` or add a profile if none matched.
- `11`: a blocked dialog was still open, or a prompt opened right after the send (`result: unconfirmed`); ask the user.
- `12`: working with `--disable-working`, an `unknown` state, a missing state field, or not ready; report it.
- `13`: a missing, ambiguous, own-pane, wrong-kind, or agent-owned `run` target, or result `dead` when another caller dropped or expired your message; fix the target, or resend.
- `14`: not inside Herdr; stop, or pass `--external-caller` when running outside herdr on purpose.
- `20`: a herdr command failed; inspect the error.
- `21`: invalid text, a missing header part, or an unreadable `--file`; fix the input.

For `10`, `11`, and `12`, the target was still refusing when the wait ran out.

## Sender Names

Fleet identity uses the configuration's `fleet`, else its selected fleet name, else the workspace name in lowercase.
The wrapper prefixes each message with `[agent <name>@<fleet> (<role>)@<pane>, not operator]`, adding `, reply wanted` before the `]` with `--reply`.

## Fleet Message Routing

In an agent fleet, follow the agent-fleet skill's Safe-Send Integration for routing, content placement, and the documented last resort.

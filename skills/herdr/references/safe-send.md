# Safe Sends

`scripts/herdr_send.py` delivers a message to another agent only when the target's input box reads empty, so it never types over someone's unsubmitted text.

## Checks

Each attempt refuses a target that is `blocked`, reports `interactive_ready` false, or changes state during the checks.
A `working` target passes these checks by default; each agent queues or steers a message it receives while working in its own way, and sends rely on that built-in handling, through the profile's steer method below, instead of rebuilding queuing in the caller.
`--disable-working` refuses a working target with exit 12; it is a rare opt-in for a caller that must not reach a busy agent at all, not for routine use, and forcing it on every send duplicates the agent's own queuing.
It then reads the screen through the TUI's profile in [`tui-profiles.json`](../assets/tui-profiles.json) and accepts only known empty shapes; anything else is typed text.
Idle prompts, placeholders, and status bars are matched by exact text, so typed text identical to one of them reads as empty.
If `check` refuses an idle agent, report it; do not bypass the gate.
An empty prompt row whose unknown lines sit below a blank line or known chrome, such as a new status bar, is refused as `unrecognized_chrome` rather than `typed_text`.
An unknown line directly below an empty prompt row, before any blank line or known chrome, is a typed continuation line and is refused as `typed_text`.

## Send Tiers

Try each tier in order, and move on only when the one before refused for a profile or detection reason.
Every report's `tier` field says which tier passed, and `raw_fallback_reason` names the refusal that allowed tier 3.

1. `prompt TARGET`: the detected kind's profile, sent through `herdr agent prompt`, which delivers short multi-line text as one bracketed paste for claude, pi, and codex; other kinds and the raw tiers fold line breaks into ` / `, and a later line starting `[agent` or `[operator` is refused.
   Fleet content placement follows [Fleet Message Routing](#fleet-message-routing).
2. `prompt TARGET --tui KIND`: that kind's profile, sent through `herdr pane run`, which types the text and presses Enter; Xorc always uses this tier.
3. `prompt TARGET --tui KIND --raw-fallback`: the caller opts in, and the wrapper sends through `herdr pane run` without proving the input box empty.

Tier 3 applies only when the checks refuse with `no_profile`, `unrecognized_chrome`, or `target_missing` for a target given by exact pane ID; every other refusal, including `typed_text`, still refuses.
Before a tier-3 send the wrapper still reads the agent state and the visible screen, and it refuses a `blocked`, `working`, `unknown`, or not-ready agent, typed text the profile can identify, and any busy or dialog sign such as `esc to interrupt`, `ctrl+c to stop`, queued messages, `(y/n)`, or a trust prompt.
The tier-3 report shows `input: unverified`, the message is saved and logged like any other, and older saved messages for the target go out the same way first.
Direct-herdr recovery follows the documented last-resort contract in [Direct-Herdr Last Resort](#direct-herdr-last-resort).

## Steering

A message to a working target should steer the running turn, so the agent reads it at its next step rather than after the turn.
Each profile in [`tui-profiles.json`](../assets/tui-profiles.json) names one `steer` method:

- `enter`: the submitting Enter steers; nothing more is sent (pi, codex, xorc).
- `enter_then_enter`: Enter queues the message, and a second Enter on the empty input box moves it into steering (cursor).
- `setting`: the agent is configured to steer, so nothing more is sent; no profile uses it yet.
- `none_verified`: no steering method is verified, so the message is sent as before and may queue behind the turn (claude, agy).

Claude, agy, and the cursor second Enter still await live confirmation; a method other than `none_verified` needs a live test first.
For `enter_then_enter`, after the text and its Enter go out, the wrapper re-reads the screen up to three times and presses Enter once with `herdr pane send-keys PANE enter` only when the target was `working` at the check, the input box reads empty, and the queued message shows without a `· steering` mark.
Current Cursor builds draw queued messages in a framed follow-ups box above the spinner and tip rows: when a box whose top border starts `┌─ follow-ups` begins within 15 rows above the prompt row and its `└` bottom border sits above the prompt row, only the rows inside it are read, without the `│` frame.
Without that box, the queued rows are the six rows directly above the prompt row.
The match is the message's header plus the opening of its body, so messages from one sender stay apart, and it must begin at the start of a row (after one leading glyph from `•·›>→*○-`), continuing onto the rows below when the message wraps; whitespace is ignored, a match inside a row never counts, a body shorter than 24 characters must fill its rows exactly, and a steering mark, or Cursor's `enter interrupt and send` hint, on any row of the block or below it counts as already steering.
A headerless body that itself starts with one of those glyphs loses it to the strip, so it never matches and is reported `sent_not_steered`; that limit fails closed.
It presses nothing, and reports `sent_not_steered`, when the match is ambiguous: the body matches more than once, it was already on the screen the passing check read before the send, or a steering mark sits ahead of it, which means an earlier message is steering and another Enter would interrupt.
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
Welcome, idle, working, and narrow empty boxes are supported; typed and multi-line drafts, unknown frame labels, and the folder-trust dialog refuse.
Captured with Grok 2.0.21 and herdr 0.9.5, the supported effort labels are `low`, `medium`, `high`, and `xhigh`, matching the [CLI effort documentation](https://github.com/xai-org/grok-build/blob/main/crates/codegen/xai-grok-pager/docs/user-guide/04-slash-commands.md#effort-level).
The captured Shift+Tab cycle is Normal (no mode suffix), Plan (`plan`), Ask (`ask`), Auto-review (`auto-review`), and Always-approve (`always-approve`); the frame pattern lists those suffixes explicitly and accepts no other effort or mode.
Each mode and effort was captured with an empty box and a typed draft; all use the same input row, and only the empty row passes.
A working-turn message queued by default and ran as a separate turn.
Keep the profile's `none_verified` method and never send a second Enter to Grok, because its send-now action can cancel the turn.
Grok documents `[ui].follow_up_behavior = "steer"` as a user-scoped setting in its [configuration reference](https://github.com/xai-org/grok-build/blob/main/crates/codegen/xai-grok-pager/docs/user-guide/26-config-reference.md).
Recommend that setting when an operator wants next-step steering, but do not edit configuration as part of sending.
The scratch project config appeared in `grok inspect` yet still queued the follow-up, so the user-level setting remains unverified by these tests.
Native `herdr agent prompt` submitted one two-line test as one message; both wrapper tiers still fold Grok line breaks pending broader verification.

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

## Background Delivery

A `prompt` whose message is still refused when `--wait` runs out returns at once with `result: queued`, `kept: true`, the `message_id`, and exit 0; only `result: sent` means delivered.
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
herdr_send keeps no send log; an external send's report carries `external_caller: true` and `from_name`, so the caller's own log, such as the service journal, records it.
The `pending` commands never check `HERDR_ENV`.
Dead messages are reported once, to the next `prompt` caller for that target, with their `sender_pane`.
The `HERDR_ENV` and `HERDR_PANE_ID` check guards against mistakes and is not a security boundary.
A pane able to unset its environment can still pose as `fleet-monitor`; its messages retain the standard agent header.

## Sending Without a Header

`--no-header` drops the `[agent <name>@<fleet> (<role>)@<pane>, not operator]` header so that a slash command starts the line.
It accepts only a one-line slash command, such as `/name builder`, after one trailing newline is stripped.
The line must start with a command token, a `/` followed by a letter and then letters, digits, `_`, `:`, `.`, or `-`, so a bare `/` or a `/` followed by a space is refused.
Arguments after the token are free text that arrive unlabelled, and the target cannot tell them from operator input, so keep them free of instructions.
Any other text is a usage error (`2`), including daemon wakes and report pointers.
The remaining exposure is a slash command's free arguments.

## Exit Codes

- `0`: sent, queued for the background deliverer (`result: queued`), ready, listed, or dropped.
- `2`: a usage error, such as a misused `--external-caller`, a reserved `--from`, or `--no-header` with text that is not a one-line slash command; fix the command.
- `10`: typed text, an unrecognized status line, no input box or prompt row, a state change during the checks, an unsafe submit action, a tier-3 busy sign, or no TUI profile; wait, and pass `--tui` or add a profile if none matched.
- `11`: a blocked dialog was still open; ask the user.
- `12`: working with `--disable-working`, an `unknown` state, a missing state field, or not ready; report it.
- `13`: a missing, ambiguous, own-pane, wrong-kind, or agent-owned `run` target, or result `dead` when another caller dropped or expired your message; fix the target, or resend.
- `14`: not inside Herdr; stop, or pass `--external-caller` when running outside herdr on purpose.
- `20`: a herdr command failed; inspect the error.
- `21`: invalid text, a missing header part, or an unreadable `--file`; fix the input.

For `10`, `11`, and `12`, the target was still refusing when the wait ran out.

## Steer Methods

Each profile in [`tui-profiles.json`](../assets/tui-profiles.json) carries a `steer` key, and this reference is authoritative for how the wrapper applies it.
The profile is the one place for this data because `herdr_send.py` reads the profiles on every send and the herdr skill works without the agent-fleet skill, whose `agent-kinds.yaml` it never reads.

- **Kind:** pi
  - method: `enter`
  - evidence: Live round 8: queued wakes arrived as steers
  - status: Verified
- **Kind:** codex
  - method: `enter`
  - evidence: Live: applied at the next tool call; Tab would queue instead
  - status: Verified
- **Kind:** xorc
  - method: `enter`
  - evidence: Repository notes: plain text steers a running goal
  - status: Verified
- **Kind:** cursor
  - method: `enter_then_enter`
  - evidence: Cursor staff forum reply and the installed `queued-message-enter.ts`: Enter queues, a second Enter on the empty box steers, a third interrupts
  - status: Second Enter not yet live-verified
- **Kind:** claude
  - method: `none_verified`
  - evidence: Live: Enter queues; Ctrl+Enter sends a queued message now but may interrupt
  - status: Unverified
- **Kind:** agy
  - method: `none_verified`
  - evidence: Docs: queues by default; Alt+M sends one message the opposite way
  - status: Unverified

Grok uses the `grok` profile for both tiers, with queued-input refusal and unverified steering; see [Grok](#grok).
[Steering](#steering) describes how the wrapper applies each method and what the report's `steer` block says.

## Sender Names and Cutover

Use `--from NAME` within a fleet or `--from NAME@FLEET` for a full identity.
Without it, the caller pane must name exactly one configured agent, matched without regard to case; otherwise pass `--from` explicitly.
The header uses the configured spelling and role, with the role omitted when none is known.
Fleet identity uses the configuration's `fleet`, else its selected fleet name, else the workspace name in lowercase.
External callers still supply `--from`; `fleet-monitor` is allowed only for them, and `operator*` is always refused.
`--sender` and `--name` mean `--from`; the removed `--from-role` and `--role` flags are usage errors.
The first command after the cutover archives queued records holding `from_role` in `dead/`, prevents their delivery, and prints one Note with their count.
A dry run leaves saved state unchanged.

## Fleet Message Routing

Derived from docs/specs/agent-fleet.md, which stays the source of truth.

Route every fleet message the same way, including dispatch, reports, coordination, and wakes.

1. Use native agent-to-agent messaging when sender and recipient share a reachable native channel.
   A daemon has no native endpoint and cannot use this route.
   Start the message with the sender's `<name>@<fleet>` identity and its role as separate metadata, and state that it is not from the operator.
   Log target, time, topic, and outcome (delivered, refused, or unknown) in your event log.
   Try the wrapper only after a definite channel-unavailable result.
   After a refusal or an ambiguous delivery, never resend through another transport.
2. Otherwise send with `herdr_send.py`, using the kind's delivery settings.
3. Use direct herdr only when the wrapper is missing or demonstrably broken, as the last resort below allows.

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

### Direct-Herdr Last Resort

- Missing means the wrapper file is not found.
  Broken means a reproducible startup or internal defect before any send side effect.
  A refusal (exits 10 through 14), a profile mismatch, invalid input, or a herdr failure is not broken.
  After a timeout or crash that may have sent, reconcile; never retry through direct herdr.
- Read the exact target's live identity, state, and screen first.
  Stop and report if the input box is not provably empty with no dialog.
  Use an argv call with no shell interpolation, the same header and content rules, and a submitting command.
- Save the raw call in a file with `fleet-send-exception: <id>` on its line, using a unique id.
- Afterward, run the fleet's `event_log.py append --fleet <fleet> TEXT` with `fleet-send-exception: <id>; target: <target>; wrapper_error: <error>; result: <result>`, values double-quoted in YAML style.
  Results are `delivered`, `not-delivered`, or `unknown`.
  Reconcile `unknown` before any other send.
  A retry needs a new id and fresh checks.

# Safe Sends

`scripts/herdr_send.py` delivers a message to another agent only when the target's input box reads empty, so it never types over someone's unsubmitted text.

## Checks

Each attempt refuses a target that is `blocked`, reports `interactive_ready` false, or changes state during the checks, and a `working` target when `--disable-working` is set.
It then reads the screen through the TUI's profile in [`tui-profiles.json`](../assets/tui-profiles.json) and accepts only known empty shapes; anything else is typed text.
Idle prompts, placeholders, and status bars are matched by exact text, so typed text identical to one of them reads as empty.
If `check` refuses an idle agent, report it rather than bypassing the gate.

## Retries and Saved Messages

Retries back off from `--interval` (2 s), doubling to 30 s with jitter, for `--wait` seconds: 180 for `prompt` and 0 for `check`; `--wait 0` is one attempt.
Exits `13`, `14`, `20`, and `21` and a missing TUI profile stop at once.

`prompt` saves each message before sending.
A timed-out message stays saved (`kept: true`), and the next `prompt` to that target delivers it first.
A message whose send failed is never resent, since herdr may already have typed it.
Run `pending list [TARGET]` to see saved and dead messages; it also expires old ones.
Run `pending drop ID` or `pending drop --target TARGET --all` to cancel.
Dead messages are reported once, to the next `prompt` caller for that target, with their `sender_pane`.

## Exit Codes

- `0`: sent, ready, listed, or dropped.
- `2`: a usage error; fix the command.
- `10`: typed text, no input box or prompt row, a state change during the checks, or no TUI profile; wait, and pass `--tui` or add a profile if none matched.
- `11`: a blocked dialog was still open; ask the user.
- `12`: working with `--disable-working`, an `unknown` state, a missing state field, or not ready; report it.
- `13`: a missing, ambiguous, own-pane, wrong-kind, or agent-owned `run` target, or result `dead` when another caller dropped or expired your message; fix the target, or resend.
- `14`: not inside Herdr; stop.
- `20`: a herdr command failed; inspect the error.
- `21`: invalid text, a missing header part, or an unreadable `--file`; fix the input.

For `10`, `11`, and `12`, the target was still refusing when the wait ran out.

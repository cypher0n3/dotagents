# Antigravity (Agy) Agents in Herdr

## Overview

Read this before you dispatch, supervise, unblock, or close an Antigravity CLI (`agy`) agent in Herdr.
Each section below is a problem that has stopped agy seats in practice, with the remedy that works.
agy needs more setup and supervision than Codex, Cursor, or Claude Code, so do every step in the dispatch checklist before the seat starts rather than fixing stalls one at a time afterwards.

## Dispatch Checklist

1. Pick a unit that fits agy: read-only second-opinion reviews, spec-conformance reads, test-gap suggestions written as text, and long-context document reading.
   Do not give agy coding or write work unless the user has allowed it for that unit.
   Do not let an agy review gate a landing; land on the normal gates whatever it finds.
2. Pick a Gemini model.
   Do not use agy's Claude or GPT-OSS models for bulk or worker work; see [Quotas and Models](#quotas-and-models).
3. Create the seat's worktree and confirm it is a real one: `git -C <path> rev-parse --show-toplevel` must print the path itself.
   If `git worktree add` failed, for example because the branch is still checked out in another worktree, a plain folder left behind would start the seat inside the parent checkout.
   Then trust the seat's folder before the seat starts; see [Folder Trust](#folder-trust).
4. Start the seat with a Herdr name, so watchers and hang checks can find it:
   `herdr agent start <name> --kind agy --pane <pane-id> -- --mode auto` (or `--mode accept-edits`; see [Launch Mode](#launch-mode)).
   An agy pane started any other way shows a null name in `herdr agent list`, and name-based hang watches miss it.
5. Give one complete brief in a single prompt: role, unit, worktree, allowed commands, what to write and where, the finish line to print, and the instruction to clean up its own scratch.
   agy has no custom-agent personas, so the role and limits must be in the brief.
6. Tell whoever watches for hung seats the seat's name, and remove it from that list when the seat closes.

## Launch Mode

Launch every agy seat in `--mode auto` where the user has approved it, or in `--mode accept-edits` at least, and resume with the same `--mode` flag after `agy --conversation <id>`.
`auto` lets agy decide which actions need a prompt, while deny rules still apply; `accept-edits` approves file edits only, and commands still follow the allow, ask, and deny lists.
Auto mode depends on the account: an account without it prints "auto mode is not available for this account" and falls back to the default mode, which prompts for everything.
Check the seat's status line after launch to confirm which mode it actually got.
Because `auto` and `accept-edits` both let a seat edit files without a prompt, a read-only seat's brief must forbid tracked edits, and the lead checks `git status` and `HEAD` in its worktree before acting on its verdict.
`--dangerously-skip-permissions` still honors deny rules, but use it only when the user has approved unattended runs for that seat.

## Folder Trust

agy asks "Do you trust this folder?"
the first time it opens a folder that is not in `trustedWorkspaces` in `~/.gemini/antigravity-cli/settings.json`, and the seat waits there.
Make adding that folder part of the dispatch:

1. Back up the settings file, with a timestamp and the seat name in the backup's name.
2. Add only the seat's exact working folder to `trustedWorkspaces`.
   Trust each worktree path itself; do not rely on a parent folder's entry covering it.
3. Record the change in the shared change log: time, who made it, seat, folder, and backup name.
4. Start the seat.
5. When the seat closes and its worktree is removed, delete the entry the same way and log it.

Never answer the trust prompt inside a running seat, and never let the seat answer it, because the dialog persists choices nobody has reviewed.
Touch nothing else in the settings file while adding trust.
If your own permission guard or classifier stops the edit, ask the user to approve it in your session, and never route around it.
The permission-prompt dialog never offers a folder-trust option, so a command prompt is not evidence of a trust problem.

## Permission Rules

agy's shared rules live in `permissions.allow`, `permissions.ask`, and `permissions.deny` in `~/.gemini/antigravity-cli/settings.json`, one file shared by every agy seat on the host.
Rules take the forms `command(<prefix>)`, `read_file(<absolute path>)`, `write_file(<absolute path>)`, and `mcp(<server>/<tool>)`.

- Command rules match by prefix: `command(git status)` also covers `git status --short`.
  So `command(git branch)` would also allow `-d`, `-D`, `-m`, and branch creation; allow the exact read-only forms instead, such as `git branch --show-current`.
- Deny beats allow, and deny rules hold even under `--dangerously-skip-permissions`.
- Deny rules match only the start of the command, so a wrapper slips past them: `git -C <path> config` ran while `git config` was denied.
  Keep these wrappers denied: `git -C`, `git -c`, `git --git-dir`, `git --work-tree`, `bash`, `sh`, `zsh`, `env`, `xargs`, `eval`, `exec`, `nohup`, `timeout`, `nice`, `stdbuf`, `setsid`, and `script`.
- Chained commands (`a && b`, `a; b`, `a | b`) are checked part by part, and in practice they stall more often than they run.
- A headless run auto-denies any command no rule covers.
- Rules cannot be scoped to one seat or one folder; every rule applies to every agy seat on the host.
- Keep credential paths (SSH keys, OAuth tokens, other agents' auth files, message-bridge config) and destructive commands on the deny list.
- Change rules only through whoever owns the shared file, with a backup first and the reviewed copy updated after.
  Adding an allow rule needs the user's approval unless the user has given standing approval for that class, such as clearly read-only commands; tightening a deny does not.

## Settings Load Only at Start

A running agy process never re-reads `settings.json`.
A seat started before a rule change keeps prompting on a command the file now allows, while a fresh run executes it.
After any rule or trust change, resume each affected seat at its next unit boundary with `agy --conversation <id>` and its `--mode` flag, which keeps its context.

## Seat Behavior Rules

agy wanders off its allowed commands more than other agents, and each detour becomes a prompt that stalls the seat.
State these rules in every agy brief, or put them in the agy-only instructions file agy loads; see [Instructions agy Loads](#instructions-agy-loads):

- Run one plain command per tool call, with no `&&`, `;`, or `|` chains.
- Do not write one-off scratch scripts, and do not use `python3 -c`; search with `rg`, `grep`, `git grep`, `git log`, and `git show` instead.
- Do not use `git -C`, `git checkout`, or `git restore`; `cd` into the worktree instead.
- Run searches as a separate step rather than piping one command into `grep`.
- Read git output directly; never redirect it into a file, and never write into a worktree other than the seat's own.
- When a command needs approval, prefer an already-allowed command that does the same job over waiting at the prompt.
- Search plain folders rather than glob patterns, which prompt.
- Remove its own scratch before reporting done: temporary clones, worktrees it made, stray git pointer files, and background processes.

## Answering a Blocked Seat

Read the pane first with `herdr agent read <name> --source recent-unwrapped --lines 120`.
agy keeps the menu highlight wherever the last answer left it, so a blind "Down, Enter" has landed on "Persist to settings.json" more than once.
Count the moves from the currently highlighted line, read the screen again, and press Enter only when the highlight is on the option you mean.

- The lead who dispatched the seat answers its one-time prompts, approving or declining each on whether the command is safe and reasonable in that seat's own worktree.
- Never choose a persist, always-allow, or remember option; a rule change goes through whoever owns the shared settings file.
- Never answer a blocked dialog for another lead's seat.
- After declining, prompt the seat to use an already-allowed command for the same job.
- If a seat answers a decline by trying a workaround instead, such as redirecting output into a file, decoding raw git objects with `zlib-flate`, or reaching the same data through a different tool, decline that too and close the seat; a seat that hunts for a way around a denial is not safe to leave running.

Fix repeated stalls at the root (launch mode, rules, brief, trust) rather than nudging the seat each time, and route a stalled seat to its lead, not to the user.
A stall watcher that tells the lead after about 5 minutes and declines with a "No" option after about 30 minutes, never approving, keeps unattended seats moving.

## Quotas and Models

agy has separate quota pools: a Gemini pool, and a pool shared by its Claude and GPT-OSS models, each with a weekly window and 5-hour burst limits.

- Read usage with `agy --print /usage`, which prints tab-separated values and never touches a running seat's pane.
- A Claude model in agy drains the shared pool very fast: one Opus Thinking seat used half its weekly window and all of its 5-hour limit in about 30 minutes, and one Sonnet seat took it from 6% to 43% in minutes.
  Never offer that pool as spare coding capacity; if it is used for coding, run one seat at a time on a lighter model.
- A pool's reset time may read as `1970-01-01T00:00:00Z` before its first use in a window, so its window is unknown; start that pool's pacing line at its first use.
- Spread work across the burst limit rather than starting many seats at once.

## Instructions Agy Loads

- agy reads `~/.gemini/GEMINI.md`, which can link to the shared agent instructions, and skills through `~/.gemini/config/skills`.
- It has no custom-agent feature (only its built-in self, research, and image-generator agents), so shared agent personas do not reach it.
- Its other customizations are rules, skills, plugins, `hooks.json`, and `mcp_config.json` under `~/.gemini/config/`.
- Keep agy-only rules in a file that only agy's instructions include, not in the instructions every agent shares.
- agy's MCP configuration is global with no per-project scope, so a tool server added for one agent (mail, calendar, documents) reaches every agy seat.
  Keep such servers off, or have the server refuse to start outside the one folder meant to use it.

## Account and Privacy

- The Enable Telemetry setting is saved with the Google account, not in the local settings file.
  Change it through agy's interactive `/config` (alias `/settings`) panel, read it back after a restart, and treat the change as covering every host signed in to that account.
- With telemetry on, the repository code agy reads can be used for training, so confirm it is off before agy reads private code.
- On a host without a secret-service keyring, agy keeps its OAuth token in a file under `~/.gemini/antigravity-cli/`.
  If that file disappears, running seats keep working on their in-memory token, but every new launch asks for a Google sign-in.
  Only the user completes that sign-in, so never open or follow the login link for them, and never restart working seats while the token is missing.

## Supervision and Cleanup

- Check agy seats more often than other workers; the lead that dispatched them babysits them.
- Close an agy seat when its unit is done rather than keeping it idle, because idle seats still hold memory; reopen it when the next unit is ready.
- When an agy seat closes: remove its trust entry, remove its worktree once its work is landed, and take it off the hang-watch list.
- Audit regularly by reading agy transcripts for commands that no rule covers, that were denied, or that chained or wrapped commands, and fix the briefs before adding rules.
- If the shared settings file changes without a logged change, someone picked a persist option; compare it with the reviewed copy, restore it, and find the seat.

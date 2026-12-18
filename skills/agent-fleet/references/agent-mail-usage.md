# Agent Mail Usage

## Overview

Use `agent_mail.py` for every message file in an agent inbox: send, list, read, and delete.
Never write, move, or remove inbox files by hand.
`agent_mail.py --help` lists every command and option.

Run it by its installed path from any directory:

```bash
python3 ~/.agents/skills/agent-fleet/scripts/agent_mail.py --help
```

The `--help` text holds the input document format and its block YAML example; examples live only there.

## Commands

- `send AGENT --text TEXT` or `send AGENT --file PATH`, with an optional `--subject TEXT`, writes one message and prints its `id` and `path`.
- `drain [AGENT]` prints up to 10 unread messages oldest first, each in full, and moves each to `read/` once printed; `--limit N` or the fleet configuration's `mail.drain_limit` changes the 10.
  When more remain it says how many; run it again.
- `list [AGENT]` prints the unread items, oldest first; `--all` adds those in `read/`.
- `read ID` prints a message and moves it to `read/`; `--keep` leaves it unread.
- `delete ID` moves a message to `read/` without printing it.
- `--dry-run` on any command prints what would happen and changes nothing.

`read` and `delete` search the inbox of `--agent AGENT`, else the inbox of the agent folder you are in.
An id is the file name without `.md`; any unique leading part of it works, in any case.

## Names

- Give agents by their `agents` map key, in any case; a lane is not an address.
- `send` names you from `--from NAME`, else the agent folder you are in, else your herdr pane's name.
- Never send as `fleet-monitor` or as a name starting with `operator`.

## Rules

- Run `delete --force`, which removes the file for good, only with the user's explicit approval.
- At kickoff and on each wake, run `drain`, and run it again while it reports more; never pipe it through `head` or `tail`.
- Wake files from the daemon list as `kind: wake`; read them like messages.
- Send several messages in one call with a `--input` document, one `send:` item each; every item is checked before any is sent.
- `herdr_send.py` writes content over 2000 characters through this tool and sends `REPORT: <path>`; read that path with `read`.
- Missing agent folders, inboxes, `read/`, and `.gitignore` are created for map agents, each with a `Note:` line.

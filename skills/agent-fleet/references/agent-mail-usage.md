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

- `drain [AGENT]` prints up to 10 unread messages oldest first, each in full, and moves each to `read/` once printed; `--limit N` or the fleet configuration's `mail.drain_limit` changes the 10.
  When more remain it says how many; run it again.
- An id is the file name without `.md`; any unique leading part of it works, in any case.

## Names

- Address agents by their `agents` map key, in any case; a lane is not an address.
- `send` names you from `--from NAME`, else the agent folder you are in, else your herdr pane's name.

## Rules

- Run `delete --force`, which removes the file for good, only with the user's explicit approval.
- Never pipe `drain` through `head` or `tail`.
- Wake files from the daemon list as `kind: wake`; read them like messages.
- Send several messages in one call with a `--input` document, one `send:` item each; every item is checked before any is sent.
- `herdr_send.py` writes content over 2000 characters through this tool and sends `REPORT: <path>`; read that path with `read`.
- Missing agent folders, inboxes, `read/`, and `.gitignore` are created for map agents, each with a `Note:` line.

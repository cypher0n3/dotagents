# Fleet Search Requirements

## Overview

These requirements cover searching a fleet's records together with `fleet_search.py`, and the matcher that tool shares with every `list --search`.
[Fleet Search](fleet-search.md) specifies how they are met, and [Fleet Search Usage](../../skills/agent-fleet/references/fleet-search-usage.md) shows agents how to use it.

## Requirements

Each requirement below carries the next free `R-FLEET` number, continuing the [Agent Fleet Coordination Requirements](agent-fleet-requirements.md), whose last requirement, R-FLEET-243, closes that document's length limit.

### R-FLEET-244: One Rg-Style Matcher

One shared matcher SHALL serve `fleet_search.py` and the `list --search` option of `decision_log.py`, `work_log.py`, and `todos.py`.
It SHALL read each pattern as a regular expression, or as plain text with `-F`, and SHALL accept `-e PATTERN` repeated, a hit being any pattern, and the `-i`, `-s`, `-S`, `-w`, `-x`, `-v`, and `-U` switches with the meaning they have in `rg`.
It SHALL ignore case, with no switch given, only when no pattern has a capital letter.
An invalid pattern SHALL be refused with an error that names the pattern.

Rationale: One search language means an agent learns it once, and a plain lowercase word keeps the meaning `list --search` had.

### R-FLEET-245: Searchable Fleet Records

`fleet_search.py` SHALL search the decision logs, the work logs, the task boards, and the inboxes together, by default, and SHALL narrow them with `--source` to any of `decision`, `worklog`, `todos`, and `mail`.
It SHALL search archived, answered, and closed cards, every day of the work log, done and cancelled tasks, and read and unread messages, and SHALL NOT search a message the daemon moved to `dead/`.

Rationale: The cards that are no longer open hold the rulings and results an agent wants before it asks or does the work again.

### R-FLEET-246: Fleet Scope of a Search

`fleet_search.py` SHALL search the current fleet, found as the other fleet tools find it, and outside a fleet SHALL search the per-user files those tools use.
`--fleet NAME`, repeated, SHALL search the named fleets instead, and `--all-fleets` SHALL search every fleet on the host.
Every hit SHALL name its fleet, and a fleet that is unknown or whose files cannot be read SHALL be reported without hiding the hits of the others.

### R-FLEET-247: Ranked Hits With Their Cards

`fleet_search.py` SHALL print YAML, and SHALL print every hit, or the first `--limit` hits when `--limit` is given, each with its fleet, source, file path, item id, matched lines with `-C` lines of context, and its whole card.
It SHALL list a match in a title or key before a match in a question or description, those before a match in a body, an append, or an answer note, then the hit with more matches, with an open item, meaning an open decision, an unfinished task, or an unread message, ranked as having more; it SHALL break ties newest first and list an undated item last.

### R-FLEET-248: Hits Past the Limit

`--limit` SHALL have no default, and when it cuts hits the output SHALL state how many were left out.

Rationale: Output over 200 lines goes to a file, so a full card costs the reader nothing extra, and a cut is never silent.

### R-FLEET-249: Hit Lists and Counts

`-l` SHALL print only the `source:id` of each hit, and `-c` SHALL print the number of hits for each searched source, both over every hit and not only the first `--limit`.

# Work Log

## Overview

This document specifies the `work-log` skill against the [Work Log Requirements](work-log-requirements.md): a stable, append-only log of what was done and learned, kept as one file per day, with commands to create, read, append to, and delete records.
It is a sister to the [Decision Log](decision-log.md) and to the task board of [Task Management](task-management.md), and it copies their patterns instead of adding new ones.
It mirrors [Decision Log](decision-log.md) wherever the two have the same concern, and says so rather than restating it.

The captain, quartermaster, and admiral follow the shipped [Armada](../specs/armada.md) terminology.

## Skill Layout

Traces To: R-WORKLOG-004

The skill follows the decision-log layout:

- `skills/work-log/SKILL.md` and `agents/openai.yaml`.
- `skills/work-log/scripts/work_log.py`, a thin entry point, over the library package `work_log_lib/` in the same folder.
- `skills/work-log/assets/work-log-schema.json`, the validation schema within the [schema subset](yaml-lite.md#schema-subset).
- `skills/work-log/assets/timezone-codes.yaml`, the table of time zone codes; see [Zone Codes](#zone-codes).
- `skills/work-log/scripts/refresh_timezone_codes.py`, which regenerates that table.

The tool needs only the Python 3 standard library and the `skills/_lib` folder beside the skill.
It reads and writes YAML through `yaml_lite` and `schema_lite`, takes its locks from `locked_file`, repairs hand-edit drift with `file_repair` as [Tool-Maintained File Repair](file-repair.md) defines, and reads its command line through `cli_tolerance`, with the tool's section in [Tolerant CLI](cli-tolerance.md#work_logpy).
The tests live in `.ci_scripts/` and run offline.

## What Goes Where

Traces To: R-WORKLOG-001

A work log entry records something that happened or was learned: a unit started or finished, a result and the evidence for it, a hand-off, a finding, a problem and what was done about it.
It is a statement of fact at a point in time, and it never changes except by appending a later fact.

- A decision card asks the owner to choose, or records the choice the owner made.
  Anything that asks something belongs in the [Decision Log](decision-log.md).
- A todo is work still to be done, with a status that changes.
  Work to do belongs on the task board.
- A work log entry is what already happened.
  It may cite a todo or a card, and it never replaces either.

An entry that turns into a question is closed by an append and followed by a card; it is not edited.

## Storage

Traces To: R-WORKLOG-004, R-WORKLOG-006, R-WORKLOG-007

The log is one YAML file per day, in a folder per month, under the work log root:

```text
<work log root>/2026-12-usnyc/2026-12-17.yaml
```

- The folder is `YYYY-MM-<code>` and the file is `YYYY-MM-DD.yaml`, both dated in the root's time zone, and `<code>` is the zone's code from [Zone Codes](#zone-codes), in lowercase; see [Time Zone](#time-zone).
- The tool creates the folder and the file when a command first needs them, and picks today's file by itself, with today's date in the root's zone.
  A user never names a file, and names a date for a new entry only with `add-history`; see [Historical Entries](#historical-entries).
- A month folder holds at most one file per day of that month.
  After a zone change, a month can have folders with two suffixes, and a date can then have a file in each; see [Reading Across Zones](#reading-across-zones).
- The only setting is the work log root.
  It comes from, highest first, the `--root PATH` flag, the environment variable `WORK_LOG_ROOT`, the `work_log.root` key of the fleet configuration, and the default root.
  The fleet configuration is found with the same `--config` flag, `AGENT_FLEET_CONFIG` variable, and precedence as for the [decision log](decision-log.md#storage), and its schema holds the `work_log` key.
  `work_log.root` is an absolute path or a path starting with `~/`, which expands to the user's home folder; any other value, such as a relative path or `~user/...`, is an error that names the key and the file, with exit `1`.
  A root set by the flag, the variable, or the key is a root override for strict fleet mode.
- The default root, inside a fleet work root, is `{root}/_data/worklog/`, beside the decision log in the shared `_data/` folder, where `root` comes from the fleet configuration and defaults to `agents`.
  Outside a fleet work root it is the per-user folder `work-log/` under `$XDG_DATA_HOME`, with the usual fallback to `~/.local/share`.
- `--fleet`, or `WORK_LOG_FLEET` set to a non-empty value, is strict fleet mode: a command that finds no work root and no root override fails with exit `1` instead of using the per-user folder.
- There is no option that names a single file.

Every command prints the resolved file or files it used, and the tool keeps no cache.
The lock file sits beside the day's file.

Each day's file is a mapping with two keys, in this order:

- `meta`: `id`, the date `YYYY-MM-DD`, which is the log identifier; `timezone`, the zone the file was written in; `created`, the timestamp of the file; and `last_entry`, the highest entry number assigned in this file so far, starting at `0`.
- `entries`: the list of that day's entries, oldest first.

## Time Zone

Traces To: R-WORKLOG-007

The root has one time zone, so agents on hosts in other zones, or on a host whose zone changes, still write to the same day.

- The zone is an IANA name such as `America/New_York`, never an offset, so daylight saving is applied by the zone data.
- The root file `<root>/work-log.yaml` holds `timezone` and `created`.
  The tool creates it when the first work log under the root is created, with the host's default time zone: the `TZ` variable when it names a zone, else the zone that `/etc/localtime` points to.
  When the tool cannot find an IANA name, `add` fails with an `Error:` line that names the `timezone` command below, and writes nothing.
- Every day file and every month folder under the root is dated in the root's zone, whatever the host's current zone is.
  "Today" is the date of the current instant in that zone.
- Each day file's `meta.timezone` records the zone in force when the file was created, and the file's timestamps use that zone's offsets.
  A file written under an earlier zone keeps its own `timezone` after the root changes, and an append to it carries the offset of the root's zone at the time of the append.
- `timezone` with no name prints the root file's path, the root's zone as `timezone` (`null` before the first entry), and the host's current zone as `host_timezone`.
- `timezone NAME --force` changes the root file's zone, and is the only change the tool ever makes to the zone.
  It checks that `NAME` is a known IANA zone, writes the root file with the lock, keeps its `created`, and prints the old and new zones as `old_timezone` and `timezone`.
  A `NAME` that matches a table entry only when case is ignored is read as that entry, with a `Note:` line, and `NAME` equal to the current zone changes nothing and needs no `--force`.
  A root file whose zone is unknown can be set this way, with `--force`.
  When the root file is missing or unreadable but day files exist, the current zone is the one [Root File Repair](#root-file-repair) would find, `--force` is still needed, and an unreadable root file is copied to the temporary directory before it is replaced.
  Without `--force` it changes nothing, exits `1`, and prints the corrected command; with no root file and no day file yet, `timezone NAME` creates the root file without `--force`, since nothing exists to move.
  The skill instructions require the user's explicit approval before a change, because it moves every future day boundary.
- Existing files and folders are never renamed or moved.
  A changed zone starts new month folders with the new suffix from the next write, and the folders already there are untouched.
  The day containing the change can end earlier or later than 24 hours, and an entry is written to the file of the current date in the new zone, in the folder with the new suffix, which can leave two files for one date; see [Reading Across Zones](#reading-across-zones).

## Zone Codes

Traces To: R-WORKLOG-007

The suffix of a month folder is the zone's Unicode CLDR BCP 47 time zone ID, such as `usnyc` for `America/New_York`.
That ID does not change with daylight saving and is unique worldwide, unlike an abbreviation such as `EST`, which names two zones at different times of year.
The root file keeps the full IANA name, and the code is derived from it, never stored on its own.

- Python's standard library has no table of these IDs, so the skill ships one: `skills/work-log/assets/timezone-codes.yaml`, with `cldr_version`, the CLDR release it came from, and `zones`, a map from each IANA name to its code.
  Every alias of a zone in CLDR's `timezone.xml`, such as `US/Eastern`, is a key of the same code.
- `skills/work-log/scripts/refresh_timezone_codes.py PATH` regenerates the table from a local copy of CLDR's `bcp47/timezone.xml`, reading the `name` of each type as the code and its `alias` attribute as the IANA names, and records the CLDR version it read.
  It does no network access; the person refreshing gets the file from the CLDR release, and the skill's instructions say how and when to refresh, such as when `timezone` reports an unknown zone that a new release holds.
- The script reads the version from a `cldrVersion` element of the file when it has one, else from the `cldrVersion` value that the release's `ldmlBCP47.dtd` fixes, found where the file's `DOCTYPE` points, so the release's `common/dtd/` folder must sit beside its `common/bcp47/` folder.
  Without either, or with a name given two codes, or with no types, the script stops with an `Error:` line and writes nothing.
  A type without an `alias`, such as a deprecated one, adds no key.
- A code is lowercase letters and digits only, since it is part of a folder name; the script and the tool both refuse a table entry with any other code, with an `Error:` line that names it.
- The shipped table comes from CLDR 49.
- An IANA name that is not in the table is an `Error:` line that names the zone, and the tool writes nothing, so it never guesses a code.
- The tests use a small fixture of the same shape, and need no network.

## Reading Across Zones

Traces To: R-WORKLOG-007

Reading by date finds a day in any month folder of that month, whatever its suffix: it looks in every folder named `YYYY-MM-*` for `YYYY-MM-DD.yaml`.
A range lists the root's month folders once and reads only those in its months, so a range far in the past costs no more than the folders that exist.

- Two files for the same date under different suffixes, written across a zone change, are both read and listed, in order of their `created` times, and each entry shows its file's zone in `timezone`.
- A citation `<date>:<number>` that matches an entry in more than one file is an error that lists the full forms; the full form is `<date>@<code>:<number>`, such as `2026-12-17@usnyc:3`, and it is always accepted.
- `list` prints the full form for the entries of a date that has more than one file, and the short form otherwise.
- `append` to such an entry goes into the entry's own file, as for any entry.
- A `--date` value also takes the form `DATE@<code>`, such as `2026-12-17@usnyc`, to read one of the date's files; `delete --log` of a date with more than one file needs it, and without it is a usage error that lists the forms.

## Root File Repair

Traces To: R-WORKLOG-007

A root with day files but no root file, or a root file that does not parse, is a repair case, handled as [Tool-Maintained File Repair](file-repair.md) defines, with a copy in the temporary directory first.
The tool finds the newest day file by its name, reads `meta.timezone`, writes the root file with that zone and the current time as `created`, and prints `Note: recreated <root>/work-log.yaml with timezone <zone> from <day file>` on standard error.
When no day file holds a valid zone, the tool stops with an `Error:` line that names the `timezone` command, and changes nothing.
A root file whose zone is not a known IANA name is an error, never repaired by guessing.
A read-only command repairs only in memory: it prints `Note: would recreate ...` and writes nothing.
A reader on a root with no root file and no day file dates "today" in the host's zone, else in UTC, and writes nothing.

## Entry Schema

Traces To: R-WORKLOG-001, R-WORKLOG-002

An entry is a mapping with these keys, in this order:

- `id`: a positive integer, one more than `meta.last_entry` of the day's file when the entry is added, and never reused within that file.
  Numbers restart at 1 in each day's file, so an entry is cited as `<date>:<number>`, such as `2026-12-17:3`, and the date is the log identifier.
  A bare number in a command means today's file.
- `key`: an optional idempotency key, as in [Idempotency Keys](decision-log.md#idempotency-keys), kept within the day's file; `add --key KEY` with an entry in today's file already holding the key changes nothing and reports that entry.
- `kind`: one of `done`, `progress`, `finding`, `handoff`, or `note`.
- `title`: one line saying what happened.
- `body`: optional text with the detail, and the evidence for it.
  It is set when the entry is added and never changed.
- `agent`: who wrote the entry, found as `recorded_by.agent` is found in the decision log; when the caller is in no agent home it is `--agent NAME` or left out.
- `task`: optional, a task-management task ID.
- `repos`: optional, a list of repository names, as a task's `repos`.
- `refs`: optional, a list of citations or identifiers the entry points to, such as commits, task IDs, or decision cards as `<log-id>:<letter>`.
- `created`: the timestamp the entry was added; for a historical entry, the start of its day in the root's zone; see [Historical Entries](#historical-entries).
- `historical`: optional, `true` only on an entry `add-history` wrote.
- `recorded_at`: present exactly when `historical` is, the UTC instant the entry was added, in the form `2026-12-18T14:30:00Z`.
- `appends`: optional, a list, oldest first, of mappings that each hold `at`, the append's timestamp, an optional `by`, the agent that appended, an optional `kind`, one of `result`, `landed`, or `note`, and `text`.

Every timestamp carries the offset of the root's zone at that moment, in the form `2026-12-17T09:30:00-05:00`, so it names one instant and shows the local time.
`created` and every `at` are set by the tool from its clock, never by the caller, and the `at` values of one entry never decrease: a clock behind the entry's last time is handled as [Commands](#commands) says for `append`.
The tool changes no other key of an existing entry, so the entry's `title`, `body`, `created`, and earlier appends read the same for the life of the log.
The file validation checks this shape, a unique `id`, `last_entry` at least the highest `id`, that `meta.id` matches the file's name, that the folder's suffix is the code of `meta.timezone`, and the order of the timestamps.

## Commands

Traces To: R-WORKLOG-001, R-WORKLOG-003, R-WORKLOG-005, R-WORKLOG-006, R-WORKLOG-008

Every command accepts `--root PATH`, `--config PATH`, and `--fleet`, before or after the command name.
The switch synonyms, case-insensitive enumerated values, and derived defaults are those of [Tolerant CLI](cli-tolerance.md).
A command that changes a file validates the result and writes nothing when validation fails.
A `Note:` line for a repaired input is printed only once the command has succeeded, so a failed command prints none.
There is no `init`: `add` creates today's folder and file.

- `add TITLE --kind KIND [--body TEXT] [--task ID] [--repo NAME ...] [--ref TEXT ...] [--key KEY] [--agent NAME]` adds an entry to today's file and prints its citation, and `created: true` or, for a repeated key or request, `created: false` with the existing citation.
  A repeated request is an entry in today's file without a key whose `kind`, `title`, `body`, `agent`, `task`, `repos`, and `refs` all equal the new entry's.
  `--agent`, when given, is the entry's `agent` in place of the inferred one.
- `add-history DATE TITLE --kind KIND [--time HH:MM] [...]` takes every switch of `add`, plus `--time`, and adds a historical entry to the file of `DATE`, as [Historical Entries](#historical-entries) defines.
- `append ID --text TEXT [--kind KIND] [--agent NAME]` adds one item to the entry's `appends` with the current timestamp.
  `ID` is a citation, or a bare number for today's file.
  The append goes into that entry's own day file, wherever it lives, never into today's file, and the entry stays where it is.
  It is the only command that changes an existing entry.
  It prints the citation and the append's `at`.
  `by` is `--agent`, else the agent found as for `add`, else the entry's own `agent` with a `Note: defaulted --agent to <agent>` line; with none of these, `by` is left out, as `agent` is for `add`, with a `Note:` line.
  An append whose time is earlier than the entry's last time, as when the clock moved back, takes that last time as its `at`, with a `Note:` line, so the `at` values never decrease.
  A clock more than 24 hours behind the entry's last time is an error that writes nothing and names the remedy: set the clock right, then append again.
- `list` prints a summary of each matching entry: its citation, `kind`, `title`, `agent`, `task`, `created`, `changed_at` (the last append's time, else `created`), and `appends` as a count.
  It reads today's file by default; `--date DATE` reads one day, and `--from DATE --to DATE` reads every day file from the first date to the last, inclusive, in date order.
  A date is `YYYY-MM-DD`, and `today` and `yesterday` are accepted.
  It filters with `--agent`, `--task`, `--repo`, `--kind` (the entry's kind), `--append-kind KIND` (entries with at least one append of that kind), and `--search PATTERN` over title, body, and appends, read as [The Matcher](fleet-search.md#the-matcher) reads patterns, with `-e`, `-F`, `-i`, `-s`, `-S`, `-w`, `-x`, `-v`, and `-U`, where a pattern with no capital letter ignores case, and it takes `--limit N` for the newest `N`.
  A day with no file adds nothing and is not an error.
  `--from` without `--to` ends today, and `--to` without `--from` reads that one day, each with a `Note:` line.
  `--date` with only `--from` ends the range at the date, and with only `--to` starts it there, with a `Note:` line; with both, `--date` is ignored, with a `Note:` line.
  A range whose `--from` is after its `--to` is read with the two swapped, with a `Note:` line.
  Each summary also holds the file's zone as `timezone`, and a historical entry's summary holds `historical: true` and its `recorded_at`.
- `show ID` prints the whole entry with its appends, and takes `--date DATE` to place a bare number.
- `export [--format markdown] [--date DATE | --from DATE --to DATE] [filters]` prints the matching entries as a Markdown section, one heading per entry in order, as lists and with each sentence on its own line, like the decision log's `export`; a historical entry's list holds a `Historical: recorded <recorded_at>` line.
- `delete ID [ID ...] --force` removes the named entries from their day files.
  `delete --log [--date DATE] --force` removes one day's file, today's by default, under its lock.
  It keeps the lock file and the month folder, so a writer waiting on that lock and a later writer share one lock, and an `add` racing the delete never finds its folder gone.
  Without `--force`, `delete` changes nothing, exits `1`, and prints `Error:` with the corrected command that adds `--force`; the tool never adds `--force` itself, because it guards a destructive change, and this is the one exception to fixing input when the intent is clear.
  A delete leaves `last_entry` as it was, so the number is never reused in a file that remains.
  An unknown `ID` is an error and nothing is deleted.
- `timezone [NAME --force]` prints or changes the root's zone, as [Time Zone](#time-zone) defines.
- There is no command that edits or replaces `title`, `body`, or an append.
  An entry found wrong is corrected by an append, or by a new entry that cites it.

Output, errors, exit codes, and concurrency follow [Decision Log](decision-log.md#exit-codes): `0` success, `1` an error, `2` a usage error, output as YAML, `Error:` lines on standard error, and every write under the exclusive lock of `locked_file` with a temporary file, a rename, and a directory sync.
A command on one day's file prints `file` and `log` (the date); a command over several days prints `files`, and every entry is named by its citation.
Readers take no lock, and `export` prints Markdown.

## Historical Entries

Traces To: R-WORKLOG-001, R-WORKLOG-008

`add-history` moves history kept elsewhere, such as an older tracker, into the log, onto the day it happened.
It is for backfill only; a record of something happening now uses `add`, and the command's help says so.

- `DATE` is a day as `--date` reads it: `YYYY-MM-DD`, `today`, or `yesterday`, in any case and after stripping surrounding whitespace.
  A zone code suffix such as `@usnyc` is dropped with a `Note:` line, since the entry goes to the root's zone.
  Any other text, or an impossible date, is a usage error that names the form, with exit `1`.
- A `DATE` after today in the root's zone is an error that says to use `add` for something happening now, with an `Error:` line, and writes nothing.
  Today is accepted, and the entry is still marked historical.
- The entry goes into the file of `DATE` in the month folder of the root's current zone, created when absent with `meta.created` set to the current time, as `add` creates today's file.
  It is appended after the file's existing entries with the next number, and no existing entry changes.
- The entry holds `historical: true` and `recorded_at`, the current UTC instant.
  Its `created` is `DATE` at `--time HH:MM`, 24-hour, in the root's zone, or midnight of `DATE` without `--time`, since a source may give the day and not the time; `recorded_at` holds when it was really written.
- `--time` is read after stripping surrounding whitespace; `H:MM`, `HMM`, and `HHMM` are read as `HH:MM`, with a `Note:` line, and any other text is a usage error that names the form, with exit `1`.
- `--key` and the repeated-request check work as for `add`, within the file of `DATE`; a repeated request matches only another historical entry.
- `append`, `show`, `list`, `export`, and `delete` treat a historical entry like any other; `show` prints its `historical` and `recorded_at` as stored.

## Skill Instructions

Traces To: R-WORKLOG-003, R-WORKLOG-007

`skills/work-log/SKILL.md` says, in plain prose:

- Change the log only with the tool; never edit the file by hand or with another tool.
- Record what happened as an entry when it happens, and add to an entry with `append` rather than rewriting it.
- Send questions to the decision log and work to do to the task board.
- Never run `delete`, with or without `--force`, without the user's explicit approval for that delete in the same conversation; a delete is permanent, and the approval names the entries or the log.
  Approval for one delete is not approval for the next.
- Never run `timezone NAME --force` without the user's explicit approval, since it moves every future day boundary.

Because the skill is prose, the approval rule is kept by the agent and not by code; `--force` is the only mechanical gate.

## Fleet Use

Traces To: R-WORKLOG-005

The captain and workers add an entry when a unit starts, lands, or is handed off, citing the task and the commits, and append to it as the unit changes, so each agent's account of its work stays in order and in one place.
The envoy of [Envoy Agents](envoy-agents.md) pulls status from the log when the user asks, with `list --from`, so no agent has to send it routine status.
The log is not a status mirror file under R-FLEET-019: it holds a record of past work, never live state, and liveness still comes from herdr.

## Design Choices

- An entry has one of the kinds `done`, `progress`, `finding`, `handoff`, or `note`, a fixed list.
- An entry is cited as `<log-id>:<number>` with a positive integer, and with one file per day the log id is the date, as in `2026-12-17:3`.
- The default work log root, the only location a user can set, is `{root}/_data/worklog/` under the fleet work root, beside the decision log (see [Storage](#storage)).
- `delete` of one entry leaves no tombstone: the entry is removed and its number is never reused.
- Any agent may append to an entry, with `by` recording who.
- An `append` may carry an optional `kind` besides text, from a fixed list (`result`, `landed`, `note`), filterable in `list` (see [Entry Schema](#entry-schema) and [Commands](#commands)).
- The root's time zone changes only through `timezone NAME --force` plus the user's approval, effective at once from the next write; new month folders get the new suffix and existing folders are untouched.

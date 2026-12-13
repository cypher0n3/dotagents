# Tolerant CLI

## Overview

This specification defines the tolerant command-line rules that every Python tool an agent invokes from a published skill follows, the one shared helper that implements them, and the few per-tool tables that configure it.
It was prompted by an agent that needed eight tool calls to update a decision log because it wrote `answer --choice A` for `--option A`, left out the `--evidence-where` and `--evidence-when` values the tool could have derived, and put `--file` where the parser did not accept it.
The requirements are in [Agent Fleet Coordination Requirements](agent-fleet-requirements.md#tolerant-cli-requirements).

Traces To: R-FLEET-077 through R-FLEET-084

The rules forgive a slip only when exactly one meaning is plausible.
Each rule below is a contract that the tests in `.ci_scripts/` check, once for the helper and once per tool for its table.

## Scope

The tools in scope, each an `argparse` command line, are:

- `skills/decision-log/scripts/decision_log.py`
- `skills/herdr/scripts/herdr_send.py`, the only herdr CLI
- `skills/task-management/scripts/todos.py`
- `skills/agent-fleet/scripts/kickoff.py`, `leader_wake_policy.py`, `meter_reader.py`, `event_log.py`, `leader_wake.py`, `leader_wake_watchdog.py`, `seat_watch.py`, and `repo_hygiene.py`

The `herdr` binary and any non-Python command are out of scope.
Every tool has a section under [Tool Sections](#tool-sections), and a tool whose section lists nothing for a rule uses the shared rule alone.

## Shared Helper

The helper is the package `skills/_lib/cli_tolerance/`, standard library only, imported by each tool the way it already imports its other `skills/_lib` packages.
It provides these parts, and a tool uses nothing else for tolerance.

- `TolerantParser`, a subclass of `argparse.ArgumentParser` used for the root parser and, through `parser_class`, for every subparser.
  It takes an optional `synonyms` mapping of synonym switch to canonical switch for its own command, and overrides `error` as [Usage Errors](#usage-errors) describes.
- `parse(parser, argv)`, which rewrites `argv` as [Argument Rewrite](#argument-rewrite) orders, keeps the rewritten vector on the root parser, points every parser in the tree at that root, and calls the parser's own `parse_args` on the vector.
- `fold_choice(choices)` and `fold_letter`, the `type` callables of [Case Folding](#case-folding).
- `parse_timestamp(text)`, of [Timestamps](#timestamps).
- `note_default(stream, switch, value)`, which writes the line of [Derived Defaults](#derived-defaults).

A tool's table is data passed to these parts, and its code adds no tolerance logic of its own.

## Argument Rewrite

`parse` rewrites the argument vector in this order, and the rewritten vector is what `argparse` sees and what [Usage Errors](#usage-errors) quote.

1. Locate the command path.
   Scan tokens left to right, stopping at a bare `--`.
   A token that starts with `-` and is not exactly `-` is a switch, so a negative number such as `-1` is never taken as a switch's value by the rewrite.
   A switch takes its value from the next token unless it is written `--name=value`, or its declarations take no value.
   The arity of a switch is read from the parser tree, and when the declarations of one switch name disagree on arity the switch is never relocated.
   A non-switch token that equals, ignoring case, one command name at the current level is a command; replace it with the canonical name and descend.
   The first other non-switch token ends the descent.
2. Resolve synonyms.
   A switch token that is exactly a canonical switch of the located command is left alone.
   Otherwise a switch token, with or without `=value`, that is in the tool-wide table or the located command's table is replaced by its canonical switch.
   Every other token is left alone, so an unknown switch reaches `argparse` unchanged.
3. Relocate switches.
   A switch that exactly one level of the located command path declares, with no value or one value, moves with its value to that level's position: the start of the vector for the root level, otherwise immediately after that level's command token.
   A switch declared at more than one level, or taking a variable number of values, stays where it was given.
4. Detect conflicts.
   When at least one occurrence of a switch had to move, every occurrence of it is compared, and two different values are a usage error that names both values.
   Its example keeps the switch once, at its own level, with the placeholder `<NAME>` as its value.
   Equal values collapse to one.
   A switch repeated only at its own level is left to `argparse`, so an `append` switch still collects every value.

Prefix abbreviation is left to `argparse`.
Every tool keeps `allow_abbrev` at its default, `True`, and the helper never passes `False` and never matches an abbreviation itself.
An ambiguous prefix is therefore `argparse`'s own error, which names the candidates.
A synonym in a table is never equal to a canonical switch of its command and is never a prefix of one, so a synonym cannot hide an abbreviation.

## Case Folding

`TolerantParser` wraps the `type` of every action that has `choices`, apart from the command action, in `fold_choice(choices)`.
`fold_choice` returns the value unchanged when it is a choice.
Otherwise it returns the single choice equal to it ignoring case, raises an error that names every candidate when two or more are equal ignoring case, and returns the value unchanged when none is, so `argparse` reports the invalid choice and lists the valid ones.
Command names are folded by [Argument Rewrite](#argument-rewrite).

A letter argument is one a tool lists in its section as holding a card letter or an option ID.
Each listed argument takes `fold_letter` as its `type`.
`fold_letter` upper-cases a value made only of ASCII letters, and upper-cases the part after the last `:` of a value shaped `<prefix>:<letters>`, so `alpha:c` becomes `alpha:C` and `alpha:12` is unchanged.
Every other value is returned unchanged.

## Timestamps

`parse_timestamp(text)` accepts, after stripping surrounding whitespace, a date `YYYY-MM-DD`, then `T`, `t`, or one space, then `HH:MM` with optional `:SS` and optional `.` and one to nine fraction digits, then an optional zone: `Z`, `z`, `+HH:MM`, `-HH:MM`, `+HHMM`, `-HHMM`, or `+HH`.
A missing `SS` is `00`, a fraction is dropped, and a missing zone is UTC.
It also accepts any text that Python's `datetime.fromisoformat` accepts and that has a time part after `T`, `t`, or a space, such as `2026-10-01T09+02:00` or `20261001T090000Z`, so no timestamp a tool accepted before is refused.
It returns the moment converted to UTC, which the caller writes as `YYYY-MM-DDTHH:MM:SSZ`.
A date alone, a text outside these forms, an impossible date, and a moment outside the years 1 to 9999 once converted to UTC are not accepted, and the caller reports them as a usage error that names the accepted form.
When the text was not already in the canonical form, the caller also calls `note_default` with the switch and the normalised value, so the value used is echoed on standard error.
Any later rule the tool applies to the value, such as the decision log's refusal of evidence more than 5 minutes in the future, applies to the normalised moment.

## Derived Defaults

A tool declares a switch it can derive as not required to the parser.
After parsing, when the switch is absent the tool fills it from the source its section names and calls `note_default(stream, switch, value)`, which writes one line to standard error: `Note: defaulted <switch> to <value>`.
When the source yields nothing, the tool calls the parser's `error` with the standard required-argument message for that switch, so the usage error of [Usage Errors](#usage-errors) follows.
A derived default never replaces a value the caller gave.

## Usage Errors

A usage error is any error reported through the parser's `error`, including the missing-value error of [Derived Defaults](#derived-defaults) and the conflict of [Argument Rewrite](#argument-rewrite).
An argument error that a tool detects itself after parsing, such as a question card missing `--owner` or `--context`, is also a usage error and is reported through the parser's `error` with the exit code the tool already uses for it, so that code is unchanged: `2` only where it already was `2`.
The helper's `error` therefore takes an optional exit code, defaulting to the `2` that `argparse` uses.
A refused state change or other failure that is not about the arguments is not a usage error and is unchanged.
A tool reports such an error through the root parser's `error`, with `argparse`'s own wording where one fits: `argument <switch>: invalid ...` for a rejected value, and `the following arguments are required: <switch>` for a missing one, so the example below can correct it.
The overridden `error` writes to standard error, in order:

1. the usage line of the located command, found by locating the command path of the rewritten vector again.
2. the `argparse` message, as `<prog>: error: <message>`.
3. one line, `Example: <command>`, built as below.

The example is built from the rewritten vector, so a synonym, a relocated switch, and a folded command name already appear in their canonical form.
It follows these steps, in order:

1. Drop each unrecognised switch with the one value token that follows it when that token is not a switch.
2. Replace a value rejected as an invalid choice with `<a|b|c>`, listing the valid choices, and any other rejected value with `<NAME>`, the upper-cased metavar or destination of its switch; a timestamp switch declares the metavar `TIMESTAMP`.
3. Replace an ambiguous abbreviation with `<--a|--b>`, listing the candidates.
4. Append `--switch <NAME>` for each required switch that is still missing, with `NAME` the upper-cased metavar or destination, and `<NAME>` for each missing positional.
   A switch the tool can derive counts as present, unless its derivation yielded nothing.
5. Quote each token that needs it for a POSIX shell.

The command is `<prog>` followed by the command path and the remaining tokens.
When no command path was located, the command is `<prog> <a|b|c>` listing the commands.
The example may hold a placeholder, and then it is a template and not a runnable command.

## Tool Sections

Each section lists only what the tool adds to the shared rules.
A tool-wide synonym applies to every command of the tool, and a command synonym applies only to that command.
Enumerated values of every `choices` argument are folded without being listed.
Every switch is position-independent without being listed, the commands of a nested group such as `pending list` and `watch add` included.

### `decision_log.py`

Tool-wide synonyms:

- `--path` and `--log-file` resolve to `--file`.

Command synonyms:

- `add` and `promote`: `--choice` resolves to `--option`, `--why` to `--reason`, `--recommendation` to `--recommend`, `--silent-default` to `--default`, and `--due` to `--deadline`.
- `add` only: `--asker` resolves to `--requester`.
- `answer`: `--choice` and `--chosen` resolve to `--option`; `--quote` and `--words` to `--evidence`; `--where` to `--evidence-where`; `--when` to `--evidence-when`; `--comment` to `--note`; `--answered-by` to `--by`; `--ref` to `--record`.
- `close`: `--why` resolves to `--reason`, and `--replaced-by` to `--superseded-by`.
- `list`: `--query` resolves to `--search`, and `--state` to `--status`.

Letter arguments:

- `add`: `--recommend`, `--parent`, and `--follows`.
- `promote`: `LETTER` and `--recommend`.
- `answer`: `LETTER` and `--option`.
- `close`: `LETTER` and `--superseded-by`.
- `check`: `LETTER`.
- `archive`: each `LETTER`.
- `show`: `CITATION`.

The `--option` of `add` and `promote` is option text and is never folded.

Derived defaults, for `answer`, which declares both switches not required:

- `--evidence-when` is the tool's current time, in UTC.
- `--evidence-where` is `herdr pane <id>`, where `<id>` is the value of the environment variable `HERDR_PANE_ID` when it is set and non-empty.
  The source is that one variable, the one the answer's `recorded_by.pane` already uses, so the two agree.
  When it is unset or empty nothing is derived, and the missing switch is a usage error.
- `--evidence` is never derived, since it is the operator's own words.

`--evidence-where` is derived before `--evidence-when`, so a missing pane is reported before any `Note:` line is written.

Timestamps: `--evidence-when` and the timestamp form of `--deadline` go through `parse_timestamp`, and both declare the metavar `TIMESTAMP`; a `--deadline` that is a duration such as `24h` is read as a duration first, as before.
The [Evidence](decision-log.md#evidence) rule on timestamps still applies to the normalised value.

Argument errors are usage errors that keep exit code `1`:

- a question card missing `--owner` or `--context`, and `--superseded-by` with `--key`.
- a timestamp outside the accepted forms or more than 5 minutes in the future.
- the option rules of a card: at least two `--option` for a decision, between 2 and 26 options, `--recommend` with `--reason`, a recommendation naming one of the options, `--deadline` with `--default`, and no silent default on a question.
- an answer without `--option` or `--note`.
- an invalid citation, a citation of another log, a ruling where a letter is needed, a letter where a ruling is needed, and an invalid `--log-id`.

An error about the log's state, such as an unknown letter, a card that is not open, or an option the card lacks, is not a usage error.

### `herdr_send.py`

Tool-wide synonyms: none.

Command synonyms:

- `check`, `prompt`, and `run`: `--profile` resolves to `--tui`.
- `prompt` and `run`: `--message` and `--msg` resolve to `--text`, and `--text-file` to `--file`.
- `check` and `prompt`: `--kind` resolves to `--expect-kind`, and `--timeout` to `--wait`.
- `prompt`, `pending list`, and `pending drop`: `--role` resolves to `--from-role`.

Letter arguments: none.
Derived defaults: none; the sender's role is not in the environment, so `--from-role` stays explicit.
The `-` token that reads standard input is a positional and is never treated as a switch.
Usage errors keep the exit code `2`.

### `todos.py`

Tool-wide synonyms:

- `--path` resolves to `--file`.

Command synonyms:

- `add`, `update`, and `list`: `--state` resolves to `--status`.

Letter arguments: none.
Derived defaults: none beyond the existing `$TODOS_FILE` default.
Timestamps: the `--created` of `update` and `meta` goes through `parse_timestamp` and is stored in the canonical UTC form; an empty value still clears the field.
`--due` stays a calendar date, `YYYY-MM-DD`, since a due date has no time of day.
Argument errors, each a usage error that keeps exit code `1`: `move` without exactly one of `--parent` and `--root`, a `--created` outside the accepted forms, a `--due` that is not a calendar date, and `--blocked-reason` with a `--status` other than `blocked`.
The existing singular list-field aliases, such as `--add-tag` for `--add-tags`, stay as `argparse` aliases and are not repeated in a table.

### `kickoff.py`

Tool-wide synonyms:

- `--fleet-name` resolves to `--fleet`.

Command synonyms:

- `--agent` and `--name` resolve to `--as`, and `--fleet-config` resolves to `--config`.

Letter arguments: none.
Derived defaults: the existing ones stay, namely `--as` from the working directory, `--fleet` from `LEADER_WAKE_FLEET`, and `--config` from `AGENT_FLEET_CONFIG`; each is reported with `note_default` when used.

### `leader_wake_policy.py`

Tool-wide synonyms:

- `--fleet-name` resolves to `--fleet`.

Command synonyms:

- `set`: `--from-file` resolves to `--file`.
- `local add`: `--backend-name` resolves to `--backend`, and `--pattern` to `--name-pattern`.
- `notional-gate`: `--reasoning-effort` resolves to `--effort`, and `--budget-pool` to `--pool`.

Letter arguments: none.
Derived defaults: `--fleet` from `LEADER_WAKE_FLEET`, as before, reported with `note_default` when used.
Argument errors, each a usage error that keeps exit code `1`: a `notional-gate` seat name, `--kind`, `--model`, or `--effort` that is not one word of printable characters, and a `local add` with `--kind` but no `--model` or with `--model` and `--name-pattern`.
The tool declares `--fleet` on the root parser only, so `show --fleet NAME` is made valid by relocation.

### Fleet Tools With Only Tool-Wide Synonyms

`meter_reader.py`, `event_log.py`, `leader_wake_watchdog.py`, and `seat_watch.py` add `--fleet-name`, resolving to `--fleet`, and nothing else; `--fleet` from `LEADER_WAKE_FLEET` is reported with `note_default` when used.
`event_log.py` declares `--fleet` on its `append` command only, so `--fleet NAME append TEXT` is made valid by relocation.

`leader_wake.py` adds `--fleet-name`, resolving to `--fleet`, and `--agents-dir`, resolving to `--agents-root`; its `status` command name is folded.

`repo_hygiene.py` adds `--fleet-name`, resolving to `--fleet`, and the command synonyms `--max-branches` for `--branch-cap`, `--max-worktrees` for `--worktree-cap`, and `--output` for `--result`.

## Traceability

- [R-FLEET-077: Switches Are Position-Independent](agent-fleet-requirements.md#r-fleet-077-switches-are-position-independent)
- [R-FLEET-078: Closed Synonym Table per Tool](agent-fleet-requirements.md#r-fleet-078-closed-synonym-table-per-tool)
- [R-FLEET-079: Letters and Enum Values Are Case-Insensitive](agent-fleet-requirements.md#r-fleet-079-letters-and-enum-values-are-case-insensitive)
- [R-FLEET-080: Derivable Values Are Defaulted](agent-fleet-requirements.md#r-fleet-080-derivable-values-are-defaulted)
- [R-FLEET-081: Common Timestamp Forms Are Accepted](agent-fleet-requirements.md#r-fleet-081-common-timestamp-forms-are-accepted)
- [R-FLEET-082: Usage Errors Show a Corrected Example](agent-fleet-requirements.md#r-fleet-082-usage-errors-show-a-corrected-example)
- [R-FLEET-083: Ambiguity Stays an Error](agent-fleet-requirements.md#r-fleet-083-ambiguity-stays-an-error)
- [R-FLEET-084: One Shared Helper](agent-fleet-requirements.md#r-fleet-084-one-shared-helper)

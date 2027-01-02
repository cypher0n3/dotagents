# Tolerant CLI

## Overview

This specification defines the tolerant command-line rules that every Python tool an agent invokes from a published skill follows, the one shared helper that implements them, and the few per-tool tables that configure it.
It was prompted by an agent that needed eight tool calls to update a decision log because it wrote `answer --choice A` for `--option A`, left out the `--evidence-where` and `--evidence-when` values the tool could have derived, and put `--file` where the parser did not accept it.
The requirements are in [Agent Fleet Coordination Requirements](agent-fleet-requirements.md#tolerant-cli-requirements).

Traces To: R-FLEET-077 through R-FLEET-093, R-FLEET-097, R-FLEET-151 through R-FLEET-156, and R-FLEET-178 through R-FLEET-183

## Golden Rule

When an agent's input has a clear intent, the tool fixes it automatically and reports each fix on standard error in the style of `note_default`, a line that starts `Note:`.
Only genuine ambiguity, two plausible meanings, stays an error; the error names the candidates and shows a corrected example.
Where the tool keeps history, it keeps the exact input there.
Every fix reports, including each rewrite of [Argument Rewrite](#argument-rewrite) and each fold of [Case Folding](#case-folding).
Every rule below applies this one, and each forgives a slip only when exactly one meaning is plausible.
Each rule below is a contract that the tests in `.ci_scripts/` check, once for the helper and once per tool for its table.

## Scope

The tools in scope, each an `argparse` command line, are:

- `skills/decision-log/scripts/decision_log.py`
- `skills/herdr/scripts/herdr_send.py`, the safe-send CLI
- `skills/task-management/scripts/todos.py`
- `skills/work-log/scripts/work_log.py` and `refresh_timezone_codes.py`
- `skills/agent-fleet/scripts/kickoff.py`, `fleet_monitor_policy.py`, `meter_reader.py`, `event_log.py`, `fleet_monitor.py`, `fleet_monitor_watchdog.py`, `seat_watch.py`, `repo_hygiene.py`, `fleet_agents.py`, `fleet_backends.py`, `fleet_notify.py`, `agent_mail.py`, and `fleet_search.py`

The `herdr` binary and any non-Python command are out of scope.
Every tool has a section under [Tool Sections](#tool-sections), and a tool whose section lists nothing for a rule uses the shared rule alone.

## Shared Helper

The helper is the package `skills/_lib/cli_tolerance/`, standard library only, imported by each tool the way it already imports its other `skills/_lib` packages.
It provides these parts, and a tool uses nothing else for tolerance.

- `TolerantParser`, a subclass of `argparse.ArgumentParser` used for the root parser and, through `parser_class`, for every subparser.
  It sets `allow_abbrev=False` on every instance, so a prefix of a switch is never expanded, as [Argument Rewrite](#argument-rewrite) states.
  It takes an optional `synonyms` mapping of synonym switch to canonical switch for its own command, an optional `stray_switch` that its usage examples move unrecognised positional words behind, and overrides `error` as [Usage Errors](#usage-errors) describes.
- `parse(parser, argv)`, which rewrites `argv` as [Argument Rewrite](#argument-rewrite) orders, keeps the rewritten vector on the root parser, points every parser in the tree at that root, and calls the parser's own `parse_args` on the vector.
- `fold_choice(choices)` and `fold_letter`, the `type` callables of [Case Folding](#case-folding).
- `parse_timestamp(text)`, of [Timestamps](#timestamps).
- `normalise_timestamp(parser, args, switch)`, which replaces a timestamp switch's value, or a date alone read as the start of that UTC day, with its `YYYY-MM-DDTHH:MM:SSZ` form and reports it with `note_default`, or reports `argument SWITCH: invalid timestamp ...` as a usage error with exit code 1.
- `normalise_past_timestamp(parser, args, switch, now)`, of [Past Times](#past-times).
- `note_default(stream, switch, value)`, which writes the line of [Derived Defaults](#derived-defaults).
- `read_escaped_breaks(switch, value, stream)`, `fold_breaks(value)`, and `clean_text(value, stream, what)`, of [Escaped Line Breaks](#escaped-line-breaks), [Single-Line Text](#single-line-text), and [Free-Text Characters](#free-text-characters).
- `note_fix(stream, text)`, which writes `Note: <text>` for any other fix, as [Golden Rule](#golden-rule) requires.
- `correct_choice(value, choices, stream, what)` and `takes_mapping(parse)`, of [Choice Slips](#choice-slips) and [Document Shape](#document-shape).
- `run_with_input(run, argv)`, which reads a document of operations and runs them, as [Command Input](#command-input) describes.
- `ToolError`, the base class of every tool's own errors, so a batch records a tool's failure as a failed operation; its `label`, `Error` unless a tool's spec pins another lead-in, starts the line the error prints.
- `UsageError`, the `ToolError` for an argument the command line reports as a usage error, with an optional switch and value that the corrected example puts in place of the one given.
- `report_tool_error(parser, error)`, which each tool's `main` calls once for any `ToolError`: a `UsageError` goes to the parser's `error` with exit code 1, and any other prints `<label>: <message>` on standard error and returns 1.

A tool's table is data passed to these parts, and its code adds no tolerance logic of its own.
The same package holds the output parts of [Agent-Friendly Output](#agent-friendly-output).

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

Each replacement made by steps 1 to 3 is reported with `note_fix`, one line per token changed, and a switch that did not change is not reported:

- a command name: `Note: read <given> as command <canonical>`.
- a synonym: `Note: read <given> as <canonical>`.
- a relocated switch: `Note: moved <switch> to <position>`, with `<position>` `the start` or `after <command>`.

Each switch whose equal values step 4 collapses is reported once, before the relocation lines, as `Note: collapsed repeated <switch> into one`.

Prefix abbreviation is off.
`TolerantParser` passes `allow_abbrev=False` to `argparse` for the root parser and every subparser, and the helper never matches an abbreviation itself, so `--evid` is an unrecognised switch and not `--evidence`.
An unrecognised switch is a usage error whose example drops it, as [Usage Errors](#usage-errors) orders, and a switch is accepted only as its canonical name or as a synonym of the command's table.

## Case Folding

`TolerantParser` wraps the `type` of every action that has `choices`, apart from the command action, in `fold_choice(choices)`.
`fold_choice` returns the value unchanged when it is a choice.
Otherwise it returns the single choice equal to it ignoring case, raises an error that names every candidate when two or more are equal ignoring case, and returns the value unchanged when none is, so `argparse` reports the invalid choice and lists the valid ones.
Command names are folded by [Argument Rewrite](#argument-rewrite).
Each fold, of a choice or of a letter, is reported with `note_fix` as `Note: read <given> as <folded>` when the folded value differs from the given one.

A letter argument is one a tool lists in its section as holding a card letter or an option ID.
Each listed argument takes `fold_letter` as its `type`.
`fold_letter` upper-cases a value made only of ASCII letters, and upper-cases the part after the last `:` of a value shaped `<prefix>:<letters>`, so `alpha:c` becomes `alpha:C` and `alpha:12` is unchanged.
Every other value is returned unchanged.

## Choice Slips

A value from an open-ended list that a tool checks itself, such as a configurable kind name, goes through `correct_choice(value, choices, stream, what)`, which returns the choice the value names or `None` for no choice.

1. A value in `choices` is returned as it is.
2. A value equal to one choice ignoring case is that choice.
3. Otherwise the choice whose `difflib.SequenceMatcher` ratio with the folded value is highest, and at least 0.75, is the choice; two choices tied at that ratio raise `ValueError` with `ambiguous WHAT 'VALUE': could be A or B`.
4. Otherwise it returns `None`, and the tool reports the unknown value.

A fix in step 2 or 3 is reported with `note_fix` as `read VALUE as CHOICE`.
A tool that refuses an unknown name names at most the three nearest choices, not the whole list, and says how to list them when none is near.
An agent name is never corrected, since a near name is another agent: the fleet tools match it ignoring case only, strip surrounding whitespace with `tidy_name`, reported as `Note: read name 'X' as 'Y'`, and refuse any other unknown name through `refuse_unknown_agent`, which suggests the nearest names as `did you mean A or B?` and acts on none.
A fixed `choices` list uses `fold_choice` and the parser instead, as [Case Folding](#case-folding) describes.

## Escaped Line Breaks

A free-text switch is a switch or positional that a tool section lists as holding free text.
The helper reads the value of each one as the caller typed it, before any other rule of the tool applies, and turns each two-character sequence of a backslash and `n` into one line feed when that backslash is not itself preceded by a backslash, so `\\n` stays as written.
Each switch whose value changed is reported once with `note_fix` as `Note: read \n in <switch> as a line break`.
A value read from a file or standard input is never converted, and history keeps the converted value, since that is the input the tool used.

## Single-Line Text

Free text that must stay on one line, the event log's `TEXT` and the `--text` that `herdr_send.py` sends by a raw path, is folded and not refused, so a line break is one clear intent.
`fold_breaks(value)` replaces each maximal run of line feeds and carriage returns, with the spaces and tabs beside it, by ` / `, and drops a run at the start or end of the value.
A value that is empty after folding is refused.
A non-printable character is refused or repaired as [Free-Text Characters](#free-text-characters) orders, before the fold.
Each fold is reported with `note_fix` as `Note: folded line breaks in <switch> into " / "`.
The text is one line afterwards, so the event log's own timestamp prefix and the herdr header, which sit on the first line, cannot be imitated by a later line.

## Free-Text Characters

`clean_text(value, stream, what)` repairs the characters that only look odd, and refuses the ones that can drive a terminal.
It applies to the text a tool sends or logs: the event log's `TEXT`, the budget `--source`, and the `--text` of `herdr_send.py`.

- A space separator other than the ASCII space, such as U+00A0 or U+3000, is read as a space.
- U+200B to U+200F, U+2060, U+00AD, U+034F, U+115F, U+3164, and U+FEFF are dropped, since they have no visible effect or render blank.
- U+2028 and U+2029 are read as line feeds, which the tool's own line-break rule then handles.
- Each kind of fix is reported once with `note_fix`, as `Note: read non-breaking and other space characters in <what> as spaces`, `Note: dropped invisible characters from <what>`, or `Note: read line and paragraph separators in <what> as line breaks`.
- A C0 or C1 control character, ESC, a bidi override (U+202A to U+202E, U+2066 to U+2069), or any other character that is not printable is refused with a `ValueError`, whose message names the character and its offset and says to remove it and send again.
  Tab, line feed, and carriage return are not refused.

## Retried Commands

An agent that cannot tell whether a command landed repeats it, so a repeat that is exactly the first command changes nothing.
Each rule applies only when the caller gave no key or id, since a key or id is already the caller's own way to say it, except the `todos.py add --id` rule below, which compares what the id names; each is decided under the lock the write takes.
A repeat is reported with `note_fix` as `Note: returned the existing <item>, which already holds this request`.

- `decision_log.py add` without `--key`, after the option cleaning of [Option References](decision-log.md#option-references), returns an open card of the same `type`, `question`, and option texts in the same order.
  It writes nothing, exits `0`, and prints `created: false` with that card's letter, as for a repeated key.
  A card that is answered, withdrawn, or superseded never matches.
  With `--at`, only a historical card with the same `created` matches.
- `todos.py add` without `--id` returns a task at the same parent, or at the root when there is no `--parent`, whose title equals the given one after trimming surrounding whitespace and whose status is neither `done` nor `cancelled`.
  It writes nothing, exits `0`, and prints the task's `id` with `created: false`.
  With `--at`, only a historical task with the same `created` matches.
- `todos.py add --id ID` returns the task `ID` names when its title equals the given one after trimming and its parent is the given one, or the root, in any status, with the same output.
  A task `ID` with another title or parent is an error that names the difference.
- `herdr_send.py prompt`, except from the external `fleet-monitor` sender, looks in the target's store for a record with the same `from_name` and `text` that is waiting and was created, or was delivered, within the last 60 seconds.
  A dead record never matches, and neither does a message shorter than 20 characters after the header, so a second short reply such as `OK` or `done` is sent.
  A waiting match saves no new copy, and the command waits for delivery of that message as if it were its own; a delivered match sends nothing, reports the result `sent`, and exits `0`.
  `--again` skips this match and sends the prompt.
  Either way the report carries the existing `message_id`.
  So that a delivered match can be found, the record of a delivered message is not removed when its sender reads it, and stays until the one-hour sweep of delivered records.

## Timestamps

`parse_timestamp(text)` accepts, after stripping surrounding whitespace, a date `YYYY-MM-DD`, then `T`, `t`, or one space, then `HH:MM` with optional `:SS` and optional `.` and one to nine fraction digits, then an optional zone: `Z`, `z`, `+HH:MM`, `-HH:MM`, `+HHMM`, `-HHMM`, or `+HH`.
A missing `SS` is `00`, a fraction is dropped, and a missing zone is UTC.
It also accepts any text that Python's `datetime.fromisoformat` accepts and that has a time part after `T`, `t`, or a space, such as `2026-10-01T09+02:00` or `20261001T090000Z`, so no timestamp a tool accepted before is refused.
It returns the moment converted to UTC, which the caller writes as `YYYY-MM-DDTHH:MM:SSZ`.
A date alone is not accepted by `parse_timestamp`, which callers with a date form handle first; `normalise_timestamp` reads it as `YYYY-MM-DDT00:00:00Z`.
A text outside these forms, an impossible date, and a moment outside the years 1 to 9999 once converted to UTC are not accepted, and the caller reports them as a usage error that names the accepted form.
When the text was not already in the canonical form, the caller also calls `note_default` with the switch and the normalised value, so the value used is echoed on standard error.
Any later rule the tool applies to the value, such as the decision log's refusal of evidence more than 5 minutes in the future, applies to the normalised moment.

## Past Times

The `--at` switch of `decision_log.py add` and of `todos.py` `add`, `update`, `done`, and `start` backdates what the command records, and declares the metavar `TIMESTAMP`.
Its value goes through `normalise_timestamp`, which reads a plain date `YYYY-MM-DD` as the start of that UTC day.
A moment after the tool's current time is a usage error with exit code 1; unlike evidence, a backfill gets no allowance for clock skew.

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
   When the located command declares a `stray_switch`, replace its unrecognised positional words, the last occurrence of each, with that switch followed by the words joined by spaces as one value, at the place of the first.
2. Replace a value rejected as an invalid choice with `<a|b|c>`, listing the valid choices, and any other rejected value with `<NAME>`, the upper-cased metavar or destination of its switch; a timestamp switch declares the metavar `TIMESTAMP`.
3. Append `--switch <NAME>` for each required switch that is still missing, with `NAME` the upper-cased metavar or destination, and `<NAME>` for each missing positional.
   A switch the tool can derive counts as present, unless its derivation yielded nothing.
4. Quote each token that needs it for a POSIX shell.

The command is `<prog>` followed by the command path and the remaining tokens.
When no command path was located, the command is `<prog> <a|b|c>` listing the commands.
The example may hold a placeholder, and then it is a template and not a runnable command.

## Command Input

Every tool in scope takes its subcommands and options from a YAML or JSON document, given as a file or piped on standard input, so an agent can pass many options, or several operations, without one long command line.
The helper's `run_with_input(run, argv)` implements it once, and a tool adds no input logic of its own: the tool's entry script passes it a callable that runs the tool's own `main` on one argument vector, and the helper turns the document into one vector per operation.
A tool that takes a message on standard input, which today is `herdr_send.py` or `fleet_notify.py`, declares its message switches to the helper, as [Message on Standard Input](#message-on-standard-input) describes.

### Giving Input

- `--input FILE` reads the document from a file.
- `--input -` reads it from standard input and waits for it.
- A document file may also be named as the first positional argument, such as `todos.py opts.yaml`, when that argument is not a subcommand name and names an existing file.
- With no `--input` and no document path, a document on standard input, piped or redirected from a file, is read as if `--input -` were given, under [Reading Standard Input](#reading-standard-input).

Standard input holds the document itself, YAML or JSON, or a path to it: when it holds exactly one line and nothing else, and that line names an existing file, that file is the document, so `echo opts.yaml | todos.py` reads `opts.yaml`.
One line that names no existing file is read as before, as a document, which is then usually not a valid one.
This holds however standard input is read, for `--input -` and for a pipe or redirected file alike.

A first positional argument is a document path only for a tool with subcommands, or for a tool with no positional arguments at all.
Once a subcommand is given, positionals keep their normal meaning, so `todos.py add notes.yaml` adds a task called `notes.yaml`.
A first positional that names a missing file is left to the tool, which reports its normal unknown-subcommand error.
A tool with no subcommands whose first positional is data keeps it as data: `meter_reader.py`, whose first positional is the pool, and `fleet_monitor.py`, whose first positional is the `status` command.
A tool does not take a document from a `--file`-style switch: in every tool in scope `--file` already names the file the tool keeps, such as the task board or the decision log, or a message file.

JSON is accepted as YAML, so a `.json` file needs no other option.
`--input` is a root option of every tool in scope, and no tool uses it for anything else.
The helper takes `--input` out of the argument vector, before any bare `--`, before the tool's parser sees it.
`parse` also declares `--input FILE` on every root parser, so each tool's `--help` and usage line list it, and `input` is never an option key of a document.

### Document Shape

The document is a mapping whose keys are subcommands, each holding that subcommand's options:

```yaml
add:
  title: "Fix the build"
  assignee-kind: "agent"
  agent-type: "coder"
  tags:
    - "ci"
    - "urgent"
done:
  task_id: "task-3"
```

- An option key is the option's long name without the leading dashes, and an underscore is read as a hyphen.
- An option key may be any long spelling the parser accepts for the option: its name, an alias it declares, or a synonym from the command's or the tool-wide table, so `msg`, `message`, and `text` all name `herdr_send.py`'s `--text`.
- A positional argument is given by its name in the tool's usage text.
- A list value becomes the option repeated once per item, and `true` on a switch that takes no value sets it.
- A nested subcommand nests; this document runs `fleet_agents.py entry set`:

  ```yaml
  entry:
    set:
      name: "coder"
      key: "model"
      value: "example-model"
  ```

- The same subcommand more than once is written as a list of one-key mappings, because a mapping cannot repeat a key:

  ```yaml
  - add:
      title: "Fix the build"
  - add:
      title: "Update the README"
  ```

- A subcommand given on the command line takes a document of that subcommand's options alone, such as `todos.py add --input task.yaml`.
- A tool with no subcommands takes a document of options alone.

Options given on the command line override the same key in every operation of the document.
The most specific source wins, in the fixed order runtime flag, then the document given for this call, then environment variable, then configuration file (`cli.yaml` or the fleet policy), then built-in default, so a document's `file` key beats `TODOS_FILE`, and `DOTAGENTS_CLI_STDIN_WAIT_SECONDS` beats `cli.yaml`.
The helper gets this order by passing a document key to the tool as its flag, which a tool already prefers to its environment and configuration defaults.

The helper builds each operation's vector from the parser the tool already has, so the rules of the sections above apply to it unchanged:

- A key is looked up as `--<key>` on the operation's command and every command above it, through the command's synonym table and then the tool-wide one as [Argument Rewrite](#argument-rewrite) resolves a switch, then as a positional of the operation's command by its metavar or destination, ignoring case.
- Two keys that name one option, such as a synonym and its canonical name, are a problem.
- A subcommand key is matched ignoring case, as [Argument Rewrite](#argument-rewrite) matches a command name.
- A switch that takes no value accepts `true`, which gives the switch, and `false`, which gives a two-way switch's `--no-` form, such as `--no-requires-human-review`, and leaves any other switch out.
- An option that takes several values at once, such as `nargs="+"`, takes a list as those values; any other option given a list is repeated once per item.
- `null`, a mapping, or a list holding a mapping, as the value of an option, is a value of the wrong type, except for an option whose `type` is wrapped with `takes_mapping`, which receives each mapping as its JSON text for its `type` to parse.
- A key whose switch, or a synonym of it, is on the command line is left out of the operation, and the command-line switch is added to every operation.

### Running a Batch

Every operation is parsed and validated before any runs.
When any operation is invalid, nothing runs, and the tool reports every problem it found, not only the first, each naming the operation by its position and subcommand, the key, and what is wrong.
Problems include an unknown subcommand or key, a value of the wrong type, a missing required option, a document that does not parse, and a top-level value that is neither a mapping nor a list of mappings.

The helper validates an operation by running the tool's own parser on its vector, so every rule `argparse` and this specification check at parse time is checked before any operation runs.
A problem is written to standard error as one line, `Error: operation <n> <subcommand>: <what is wrong>`, or `Error: <what is wrong>` for the document as a whole, and the exit code is `2`.
A tool that checks its own arguments after parsing, such as a question card without `--owner` or a derived default with no source, declares `checks_after_parse=True` on its root `TolerantParser` and calls `arguments_checked()` once those checks are done and before it acts.
In the check pass `parse` then lets the tool's checks run, and `arguments_checked()` stops the tool there, so their usage errors are problems found before any operation runs.
No `Note:` line is written in the check pass: `note_fix` and `note_default` write nothing there, so each note is written once, by the real run.
The tools that declare it are `decision_log.py`, `todos.py`, `herdr_send.py`, `fleet_monitor_policy.py`, `meter_reader.py`, `event_log.py`, `fleet_monitor.py`, `fleet_monitor_watchdog.py`, `seat_watch.py`, `fleet_agents.py`, `fleet_backends.py`, and `fleet_notify.py`.
`kickoff.py` does not, because its later folder-identity check depends on the fleet configuration and working directory.
A check that needs the tool's own files, such as the decision log's option rules against an existing card or a grant's pool, can only run with its operation and fails that operation.

The operations then run in document order.
When one fails, the rest are skipped.

The tool prints one YAML result for the batch, with one entry per operation in order:

```yaml
operations:
  - op: 1 add
    status: done
  - op: 2 answer
    status: failed
    reason: decision D-12 is already answered
  - op: 3 add
    status: skipped
```

`status` is `done`, `failed`, or `skipped`.
A failed operation carries `reason`, taken from the tool's own error, and a reason the tool cannot determine is given as `unknown`, with the exit code.
Each operation's own output is kept under its entry as `output`.
The exit code is `0` when every operation is done, and otherwise the code of the failed operation.

The helper runs each operation with standard output and standard error captured.
The captured standard error is written on to standard error as the operation ends, so its `Note:` lines still reach the caller.
`reason` is the last line of that error that starts `Error:`, without the prefix, or else the message of the last `<prog>: error: <message>` line, or else the last `usage: <message>` line, which `fleet_agents.py` writes for its own usage errors, and otherwise `unknown`; a failed entry also carries `exit_code`.
`op` is the operation's position followed by its command path, and the position alone for a tool with no subcommands.
`output` is left out when the operation wrote nothing to standard output.
An error the tool does not handle, such as an `OSError` from a file it opens, fails its operation with `reason` `<type>: <text>` and exit code `1`, so the result of the operations before it is still printed.
The helper records `ToolError`, the base class it provides and every tool's own error classes derive from, and the built-in error families from `ArithmeticError` to `ValueError`; it does not catch every `Exception`, because the lint rules refuse a catch-all.

### Reading Standard Input

Standard input is read without `--input` only when the command line names no operation, meaning no subcommand and no positional argument, and no document path.
This is decided from the command line alone, before standard input is touched, so a command run inside a shell loop such as `printf 'a\nb\n' | while read -r t; do todos.py add "$t"; done` never takes the loop's input.
A switch and its value are not an operation, so `todos.py --file t.yaml` with a piped document still reads it.
When an operation is named, standard input is read only for `--input -`.
Standard input is read without `--input` only when it is a pipe or a redirected file, never a terminal.
When no data arrives within the wait, the tool goes on with its command-line options alone and writes nothing about it, since no input is not a problem.
A pipe that ends with nothing written is no input at once, without the wait.
A `Note:` line is written only when something was read but cannot be used as it was.
The wait defaults to 2 seconds.
It is set by `stdin_wait_seconds` in the optional file `${XDG_CONFIG_HOME:-~/.config}/dotagents/cli.yaml`, laid out by [Fleet Configuration Folder](config-paths.md), which the environment variable `DOTAGENTS_CLI_STDIN_WAIT_SECONDS` overrides.
`--input -` waits for the whole stream with no limit.
Every tool reports piped input that is not a valid document as a usage error.

`XDG_CONFIG_HOME` counts when it is set and not empty, as for the user-wide `fleet-config.yaml`.
A wait that is not a number of zero or more seconds, or a `cli.yaml` that does not parse, is reported with a `Note:` line naming its source, and the next source is used.
A stream that ends before the wait with nothing but whitespace is no input too.
Once data arrives within the wait, the tool reads the stream to its end.
The wait watches standard input with `select`, so data already waiting is read even with a wait of `0`, and no reader is left blocked on standard input; on Windows, where `select` cannot watch a pipe, a reader thread waits instead.
A unit test forces that reader-thread path on a real pipe, but the path has not been checked on a live Windows host.

### Message on Standard Input

A tool that already reads a message from standard input, which today is `herdr_send.py` or `fleet_notify.py`, keeps doing so, and the helper does the reading.
The tool declares its message switches with `MessageSwitches`: the switch that takes the text, the switch that reads standard input, and any other switch that gives the message; `herdr_send.py` declares `--text`, `-`, and `--file`.
The tool reads the message through the helper's `stdin_message()` and never reads standard input itself.

For a command that declares the standard-input switch:

- A message switch on the command line, or a synonym of one, gives the message, and standard input is left unread, except that `-` reads it in full, with no wait and no note.
- With no message switch, standard input is read when it is a pipe or a redirected file, under the wait of [Reading Standard Input](#reading-standard-input), although the command line names an operation.
- What it holds is read as a document only when it is a mapping whose keys are all known for the command and one of them names the message switch, by any spelling the parser accepts, so `msg`, `message`, and `text` all qualify.
  The document holds that command's options, and it runs as a batch of one.
- Anything else, such as plain text, a list, text that does not parse, or a mapping without the message, is the message, and the tool writes `Note: read stdin as the message`.
- One line naming an existing file is read as that file for the document test, and is the message itself when the file is not such a document.
- No input within the wait leaves the command to the tool, which reports its missing message as before.
- Standard input that is a terminal is never read for the message, so a command with no message switch run at a terminal reports its missing message, the usage error it gave before command input.
  Only `-` reads a terminal, as before.

### Not Covered

- Undoing finished operations when a later one fails: these tools send messages and start agents, which cannot be undone safely.
- Continuing after a failure; a later `continue_on_error` key can add it.
- Tools outside the scope of this specification.

## Agent-Friendly Output

Traces To: R-FLEET-178 through R-FLEET-183

The module `cli_tolerance.output`, exported from the package, shapes what a tool prints so an agent reads all of it.
A tool that adopts it uses these parts and keeps no output-shaping logic of its own:

- `add_output_switches(parser)` adds `--all`, with `--full` as an alias, a flag stored as `all`.
- `cap(items, show_all, pointer="")` returns the list unchanged when `show_all` is set or it holds at most `MAX_ITEMS`, 20, items.
  Otherwise it returns the first 20 items and one more item, `... N more; rerun with --all`, where `N` is the number cut.
  A `pointer`, such as the file the list came from, adds `or read POINTER` to that item.
- `triage(items, is_problem, status, show_all)` returns the items to show and a mapping of status to count for the fine items, an item being fine when `is_problem` is false for it.
  The items to show are every problem, in the order given, then, only when `show_all` is set, every fine item in the order given.
  The counts keep the order in which each status first appears, and are returned whether or not `show_all` is set.
  Problems are never passed to `cap`.
- `summary(text, hidden=0)` returns the summary line, `Summary: TEXT`, with `; N fine items not listed; rerun with --all` added when `hidden` is above zero.
- `emit(text, out, err, tool, env)` writes `text`, whose last line is the summary line, to `out`.
  When `text` has more than `MAX_LINES`, 200, lines, it instead saves `text` to a new file `<tool>-<random>.txt` in the folder `agent-tool-output-<uid>` under `$TMPDIR` from the environment, else `tempfile.gettempdir()`, and writes `Output: N lines saved to PATH` and then the summary line.
  The folder is created with mode `0700`; a folder the user owns with looser permissions is set back to `0700`.
  If the folder is a symlink or not a folder, or another user owns it, `emit` refuses it, never follows it, and prints as it does when the file cannot be written.
  If the file cannot be written, it writes `text` to `out` unchanged and reports the failure with `note_fix` on `err`, so no output is lost.
  Each save then deletes the regular files in that folder, named `<tool>-<random>.txt`, whose modification time is more than 30 days old; `AGENT_TOOL_OUTPUT_DAYS`, a whole number of days of at least 1, replaces the 30, and any other value is reported with `note_fix` on `err` and the 30 is used.
  A failure to list or delete is reported with `note_fix` on `err` and never fails the command or loses the output just printed.
- `on_terminal(stream)` is true only when `stream` is a terminal.
  A tool writes a banner, colour codes, or progress output only to a stream for which it is true; the adopting tools below write none.

Notes, such as `note_default` and `note_fix` lines, go to standard error, as [Golden Rule](#golden-rule) already orders.

The adopting tools are `kickoff.py`, `fleet_setup_check.py`, the `agent check` command of `fleet_agents.py`, the `refs` and `list` commands of `todos.py`, the `list` command of `decision_log.py`, the `list` command of `work_log.py`, the `list` command of `fleet_backends.py`, the `list` command of `agent_mail.py`, the `list` command of `fleet_budget.py`, `fleet_search.py`, and the `pending list` command of `herdr_send.py` with `--yaml`; adopting the other tools in [Scope](#scope) is later work.
`event_log.py` prints one line per call and never a list, so it has nothing to adopt.

- `kickoff.py` passes the `items` of `todos` and the `unread` of `inbox` through `cap`, with the board or inbox path as the pointer.
  Its summary gives the open task count, the unread count, and the number of `Error:` lines; its YAML parses the summary line as one more top-level key, `Summary`.
- `fleet_setup_check.py` passes its items through `triage`, a `missing` or `wrong` item being a problem, and prints the counts as `fine`, a mapping of status to count, after `items`.
  Its summary is the `check_report` summary line, which already ends its output, with the `hidden` addition of `summary` when fine items were not listed.
- `fleet_agents.py agent check` passes its `differences` through `triage`, an `unlisted`, `wrong_kind`, or `wrong_home` row being a problem, and prints the counts as `fine` after `differences`.
  Its summary gives the number of rows that need a fix, with the `hidden` addition of `summary` when fine rows were not listed.
- `todos.py list` passes its task blocks, each the task line, its title, and any `BLOCKED:` line, through `cap`, with the board path as the pointer.
  Its summary is `N tasks listed`, or `no tasks match` after the `No ... found` line.
- `decision_log.py list` passes its `cards` through `cap`, with the log path as the pointer; a sub-question stays inside its parent's card.
  Its summary is `N cards listed`, or `no cards match`.
- `work_log.py list` passes its `entries` through `cap`, after `--limit`, with no pointer, since the entries may come from several day files.
  Its summary is `N entries listed`, or `no entries match`.
- `fleet_backends.py list` passes its `backends` through `cap`, with no pointer, since the entries may come from several registries.
  Its summary is `N backends listed`, or `no backends match`.
- `agent_mail.py list` prints a mapping whose `items` key holds its items, passed through `cap` with the inbox path as the pointer.
  `--all` lists the items in `read/` as well, so it shows every item.
  Its summary is `N items listed`, or `no items match`, and parses as one more top-level key, `Summary`.
- `fleet_budget.py list` prints a mapping whose `records` key holds its records, passed through `cap` with the records file as the pointer.
  `--all` lists the ended, expired, and superseded records as well, so it shows every record.
  Its summary is `N records listed`, or `no records match`, and parses as one more top-level key, `Summary`.
- `herdr_send.py pending list --yaml` passes each pane's `waiting`, `dead`, and `sent` lists through `cap`, with no pointer, and adds `--all`, which lists every message.
  Its summary is `W waiting, D dead, S sent`, the counts before the cap, and parses as one more top-level key, `Summary`.
  Without `--yaml` it prints its one JSON line unchanged, with no cap and no summary line.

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
- `list`: `--query` resolves to `--search`, and `--state` to `--status`; `--search`, with `-e` and `--regexp`, is the pattern switch of [The Matcher](fleet-search.md#the-matcher), whose other switches `list` takes too.

Letter arguments:

- `add`: `--parent` and `--follows`.
- `promote`: `LETTER`.
- `answer`: `LETTER`.
- `close`: `LETTER` and `--superseded-by`.
- `check`: `LETTER`.
- `archive`: each `LETTER`.
- `show`: `CITATION`.

The `--option` of `add` and `promote` is option text and is never folded.
The `--recommend` of `add` and `promote` and the `--option` of `answer` hold an option reference, which may be a letter or text, so none of them is folded; the [option rules](decision-log.md#option-references) resolve them and report each fix as a `Note:` line.
`answer` also takes `--option-text`, the text of an option the answer adds; without `--option` it adds an option with the next letter and a `Note:` line.

Free-text switches: the `QUESTION` of `add`, `--context`, `--reason`, `--note`, `--evidence`, and `--option-text`.

Derived defaults, for `answer`, which declares both switches not required:

- `--evidence-when` is the tool's current time, in UTC.
- `--evidence-where` is `herdr pane <id>`, where `<id>` is the value of the environment variable `HERDR_PANE_ID` when it is set and non-empty.
  The source is that one variable, the one the answer's `recorded_by.pane` already uses, so the two agree.
  When it is unset or empty nothing is derived, and the missing switch is a usage error.
- `--evidence` is never derived, since it is the operator's own words.

`--evidence-where` is derived before `--evidence-when`, so a missing pane is reported before any `Note:` line is written.

Timestamps: `--evidence-when` and the timestamp form of `--deadline` go through `parse_timestamp`, and both declare the metavar `TIMESTAMP`; a `--deadline` that is a duration such as `24h` is read as a duration first, as before.
The `list --since` and `--until` bounds use that same timestamp parser under the [Decision Log listing contract](decision-log.md#list), with metavar `WHEN` for its timestamp, date, and duration forms.
The `--at` of `add` follows [Past Times](#past-times).
The [Evidence](decision-log.md#evidence) rule on timestamps still applies to the normalised value.

Argument errors are usage errors that keep exit code `1`:

- a question card missing `--owner` or `--context`, and `--superseded-by` with `--key`.
- a timestamp outside the accepted forms or more than 5 minutes in the future.
- the option rules of a card: at least two `--option` for a decision, between 2 and 26 options, `--recommend` with `--reason`, a recommendation naming one of the options, `--deadline` with `--default`, and no silent default on a question.
- an answer without `--option` or `--note`, an answer that would add an option to a card holding 26, and an `--option` or `--recommend` that is a letter, or a letter prefix with no text, that the card lacks, which lists the card's options.
- `answer --append` with `--evidence`, `--note`, `--option-text`, or `--operator`, even when empty, and `answer --append` with an empty TEXT; an `answer` without `--evidence` or `--append` is a missing-argument error with exit code `2`.
- an invalid citation, a citation of another log, a ruling where a letter is needed, a letter where a ruling is needed, and an invalid `--log-id`.

An error about the log's state, such as an unknown letter or a card that is not open, is not a usage error.

### `work_log.py`

The [Work Log](work-log.md#commands) tool.

Tool-wide synonyms:

- `--dir` resolves to `--root`.

Command synonyms:

- `add`, `add-history`, and `append`: `--type` resolves to `--kind`.
- `append`: `--message` and `--note` resolve to `--text`.
- `list` and `export`: `--query` resolves to `--search`, `--since` to `--from`, `--until` to `--to`, and `--day` to `--date`; `--search` takes the switches of [The Matcher](fleet-search.md#the-matcher).
- `show` and `delete`: `--day` resolves to `--date`.

Free-text switches: the `TITLE` of `add` and `add-history`, `--body`, and `--text`.

Derived defaults: `--to` of `list` and `export` is today in the root's zone when `--from` is given without it, and the `agent` of `add` and `add-history` and the `by` of `append` are the agent whose home holds the working directory.

`--force` of `delete` and `timezone` is never derived; [Work Log](work-log.md#commands) says why.

`refresh_timezone_codes.py` uses the shared rules alone.

### `herdr_send.py`

Tool-wide synonyms: none.

Command synonyms:

- `check`, `prompt`, and `run`: `--profile` resolves to `--tui`.
- `prompt` and `run`: `--message` and `--msg` resolve to `--text`, and `--text-file` to `--file`.
- `check` and `prompt`: `--kind` resolves to `--expect-kind`, and `--timeout` to `--wait`.
- `prompt`, `pending list`, and `pending drop`: `--sender` and `--name` resolve to `--from`.

Letter arguments: none.
Free-text switches: `--text`.
A line break in the text follows the delivery path, as [Safe-Send Integration](agent-fleet.md#safe-send-integration) defines: tier 1 accepts it for claude, pi, and codex, every other kind and every raw path folds it as [Single-Line Text](#single-line-text) orders, a carriage return becomes a line feed, and a later line that imitates a header in its exact form is prefixed with a pipe and a space (`|` then space) and reported with a `Note:` line.
Odd spaces, invisible characters, and line separators in the text are repaired as [Free-Text Characters](#free-text-characters) orders; a control character is an invalid-input error that names it.
Derived default: `--from` uses the caller pane's unique configured agent name and workspace fleet identity; an external caller still supplies it.
The removed `--from-role` and `--role` flags are usage errors.
The `-` token that reads standard input is a positional and is never treated as a switch.
Usage errors keep the exit code `2`.

### `todos.py`

Tool-wide synonyms:

- `--path` resolves to `--file`.

Command synonyms:

- `add`, `update`, and `list`: `--state` resolves to `--status`.

Letter arguments: none.
Free-text switches: the `TITLE` of `add`, `--title` of `update` and `meta`, `--description`, and `--blocked-reason`.
Output and errors: each error is written to standard error as one line starting `Error:`, with the exit code it had, and `add` prints a YAML mapping on standard output, as the decision log's output does, holding `id`, the identifier of the task added or returned, and `created`, `true` or `false` as [Retried Commands](#retried-commands) defines.
Derived defaults: none beyond the existing `$TODOS_FILE` default.
Timestamps: the `--created` of `update` and `meta` goes through `parse_timestamp` and is stored in the canonical UTC form; an empty value still clears the field.
The `--at` of `add`, `update`, `done`, and `start` follows [Past Times](#past-times).
`--due` stays a calendar date, `YYYY-MM-DD`, since a due date has no time of day; an unpadded or `/` or `.` separated date, or one followed by a time, is rewritten to it with a `Note:` line.
Argument errors, each a usage error that keeps exit code `1`: `move` without exactly one of `--parent` and `--root`, a `--created` outside the accepted forms, a `--due` that is no calendar date even after that repair, `--blocked-reason` with a `--status` other than `blocked`, and on `update`, `--at` with no `--status` or `--blocked-reason`, or with `--created`.
The existing singular list-field aliases, such as `--add-tag` for `--add-tags`, stay as `argparse` aliases and are not repeated in a table.
The ref switches of `add` and `update` take a mapping through `takes_mapping`, and ref kinds and tracker names go through `correct_choice`, as [Task Management](task-management.md#refs) describes.
`refs` adopts [Agent-Friendly Output](#agent-friendly-output) as that specification's [Refs Command](task-management.md#refs-command) describes.

### `kickoff.py`

Tool-wide synonyms:

- `--fleet-name` resolves to `--fleet`.

Command synonyms:

- `--fleet-config` resolves to `--config`; there is no identity option or synonym.

Letter arguments: none.
Derived defaults: `--fleet` from `FLEET_MONITOR_FLEET`, else the work root's `fleet` key ([Fleet Name](fleet-config.md#fleet-name)), and `--config` from `AGENT_FLEET_CONFIG`, each reported with `note_default` when used.
Agent identity comes only from [the agent folder](fleet-config.md#inferring-the-agent-from-the-working-directory).

### `fleet_monitor_policy.py`

Tool-wide synonyms:

- `--fleet-name` resolves to `--fleet`.

Command synonyms:

- `set`: `--from-file` resolves to `--file`.
- `notional-gate`: `--reasoning-effort` resolves to `--effort`, and `--budget-pool` to `--pool`.
- `grant add`: `--expires` and `--expiry` resolve to `--until`.

Letter arguments: none.
Derived defaults: `--fleet` from `FLEET_MONITOR_FLEET`, else the work root's `fleet` key ([Fleet Name](fleet-config.md#fleet-name)), reported with `note_default` when used.
Argument errors, each a usage error that keeps exit code `1`: a `notional-gate` seat name, `--kind`, `--model`, or `--effort` that is not one word of printable characters.
A `set` word `KEY=VALUE` in a key position reads as `KEY VALUE`, split at the first `=`, and `KEY=` as `KEY` with an empty value, each with a Note.
A `set` that leaves a key with no value, or with `--file` and anything but one key, is a usage error that keeps exit code `1`.
The tool declares `--fleet` on the root parser only, so `show --fleet NAME` is made valid by relocation.
Argument errors, each a usage error that keeps exit code `1`: a `grant add` amount outside 1 to 100, an unknown pool, and an `--until` that is not in the future; the guard's refusal is a refused state change and not a usage error.

### Fleet Tools With Only Tool-Wide Synonyms

`meter_reader.py`, `event_log.py`, `fleet_monitor_watchdog.py`, and `seat_watch.py` add `--fleet-name`, resolving to `--fleet`, and nothing else; `--fleet` from `FLEET_MONITOR_FLEET` or the work root's `fleet` key ([Fleet Name](fleet-config.md#fleet-name)) is reported with `note_default` when used.
`event_log.py` declares `--fleet` on its `append` command only, so `--fleet NAME append TEXT` is made valid by relocation.
Its free-text argument is the `TEXT` of `append`, which is read as [Escaped Line Breaks](#escaped-line-breaks) orders and then folded as [Single-Line Text](#single-line-text) orders.

`fleet_monitor.py` adds `--fleet-name`, resolving to `--fleet`, and `--agents-dir`, resolving to `--agents-root`; its `status` command name is folded.

`repo_hygiene.py` adds `--fleet-name`, resolving to `--fleet`, and the command synonyms `--max-branches` for `--branch-cap`, `--max-worktrees` for `--worktree-cap`, and `--output` for `--result`.

### `fleet_agents.py` and `fleet_backends.py`

`fleet_agents.py` adds `--fleet-name`, resolving to `--fleet`, and reads `--fleet` when it is absent as [Fleet Name](fleet-config.md#fleet-name) defines.
Its `--arg` takes the next word as its value even when that word starts with a dash, before the rewrite sees the vector.
`fleet_backends.py` adds no synonym, letter argument, or derived default.

### `fleet_notify.py`

`fleet_notify.py` adds `--fleet-name`, resolving to `--fleet`, and reads `--fleet` when it is absent as [Fleet Name](fleet-config.md#fleet-name) defines, reported with `note_default`.
Its `note` command declares its message switches as `--body`, which takes the text, and `-`, which reads standard input, so piped plain text is the body, and a piped mapping whose keys are all `note` options, one of them `body`, is a document, as [Message on Standard Input](#message-on-standard-input) orders.
Letter arguments: none.
Free-text switches: `--body`.
Argument errors, each a usage error with exit code `1`: an empty or over-long title or body, and a link that is neither an existing local path nor an `https://` URL.
An error the parser itself reports, and any problem in a document, keeps exit code `2`.

### `agent_mail.py`

`agent_mail.py` adds no tool-wide synonym and no derived default beyond the sender and inbox owner of [Agent Mail](agent-mail.md#sender-identity).

Command synonyms:

- `send`: `--body`, `--message`, and `--msg` resolve to `--text`; `--text-file` to `--file`; and `--title` to `--subject`.
  `--to` is a switch that gives the positional `AGENT`; giving both with different agents is a usage error.

Letter arguments: none.
Free-text switches: `--text`, read as [Escaped Line Breaks](#escaped-line-breaks) orders.
Agent names are folded to their `agents` map key, with a `Note:` line, as [Naming Agents](agent-mail.md#naming-agents) says.
Usage errors keep exit code `2`; a refused name or a missing id exits `1`.

### `fleet_search.py`

`fleet_search.py` adds the tool-wide synonyms `--search` and `--query`, resolving to `--regexp`, `--sources`, resolving to `--source`, and `--fleet-name`, resolving to `--fleet`.
The pattern is the optional positional `PATTERN`, or `-e`/`--regexp`; a value that starts with `-` is given as `--regexp=VALUE`.
`--source` takes names separated by commas and may repeat; the names are folded to lower case.
Letter arguments: none.
Free-text switches: none.
Derived defaults: none; the current fleet is found as [Fleet Search](fleet-search.md) says, and `--fleet` is never read from `$FLEET_MONITOR_FLEET`.
Usage errors, each with exit code `2` and a corrected example: no pattern, an invalid pattern, an unknown source, a `--limit` below `1`, a negative `-C`, and `-l` with `-c`.
A fleet that is unknown, or whose files cannot be read, is a runtime error or problem with exit code `1`.
It adopts [Agent-Friendly Output](#agent-friendly-output): its summary is `N hits`, with `; K left out by --limit; rerun without it` when `--limit` cut hits and `; P problems` when files could not be read, or `no hits`, and it parses as one more top-level key, `Summary`.

## Traceability

- [R-FLEET-077: Switches Are Position-Independent](agent-fleet-requirements.md#r-fleet-077-switches-are-position-independent)
- [R-FLEET-078: Closed Synonym Table per Tool](agent-fleet-requirements.md#r-fleet-078-closed-synonym-table-per-tool)
- [R-FLEET-079: Letters and Enum Values Are Case-Insensitive](agent-fleet-requirements.md#r-fleet-079-letters-and-enum-values-are-case-insensitive)
- [R-FLEET-080: Derivable Values Are Defaulted](agent-fleet-requirements.md#r-fleet-080-derivable-values-are-defaulted)
- [R-FLEET-081: Common Timestamp Forms Are Accepted](agent-fleet-requirements.md#r-fleet-081-common-timestamp-forms-are-accepted)
- [R-FLEET-082: Usage Errors Show a Corrected Example](agent-fleet-requirements.md#r-fleet-082-usage-errors-show-a-corrected-example)
- [R-FLEET-083: Ambiguity Stays an Error](agent-fleet-requirements.md#r-fleet-083-ambiguity-stays-an-error)
- [R-FLEET-084: One Shared Helper](agent-fleet-requirements.md#r-fleet-084-one-shared-helper)
- [R-FLEET-085: Clear Intent Is Fixed and Reported](agent-fleet-requirements.md#r-fleet-085-clear-intent-is-fixed-and-reported)
- [R-FLEET-086: Answers Resolve and Add Options](agent-fleet-requirements.md#r-fleet-086-answers-resolve-and-add-options)
- [R-FLEET-087: Option Input Is Cleaned](agent-fleet-requirements.md#r-fleet-087-option-input-is-cleaned)
- [R-FLEET-088: Switch Prefixes Are Not Expanded](agent-fleet-requirements.md#r-fleet-088-switch-prefixes-are-not-expanded)
- [R-FLEET-089: Escaped Line Breaks Are Read as Line Breaks](agent-fleet-requirements.md#r-fleet-089-escaped-line-breaks-are-read-as-line-breaks)
- [R-FLEET-090: Event Text Is Folded to One Line](agent-fleet-requirements.md#r-fleet-090-event-text-is-folded-to-one-line)
- [R-FLEET-091: Retried Adds Return the Existing Item](agent-fleet-requirements.md#r-fleet-091-retried-adds-return-the-existing-item)
- [R-FLEET-092: A Retried Send Is Not Saved Twice](agent-fleet-requirements.md#r-fleet-092-a-retried-send-is-not-saved-twice)
- [R-FLEET-093: Todos Output Follows the Other Tools](agent-fleet-requirements.md#r-fleet-093-todos-output-follows-the-other-tools)
- [R-FLEET-097: Typed Multi-Line Text Follows the Delivery Path](agent-fleet-requirements.md#r-fleet-097-typed-multi-line-text-follows-the-delivery-path)
- [R-FLEET-151: Input From a Document](cli-input-requirements.md#r-fleet-151-input-from-a-document)
- [R-FLEET-152: Document Shape](cli-input-requirements.md#r-fleet-152-document-shape)
- [R-FLEET-153: The Whole Batch Is Validated First](cli-input-requirements.md#r-fleet-153-the-whole-batch-is-validated-first)
- [R-FLEET-154: A Batch Runs in Order and Stops at the First Failure](cli-input-requirements.md#r-fleet-154-a-batch-runs-in-order-and-stops-at-the-first-failure)
- [R-FLEET-155: One Result per Batch](cli-input-requirements.md#r-fleet-155-one-result-per-batch)
- [R-FLEET-156: Piped Input Is Read Only From a Pipe or a File](cli-input-requirements.md#r-fleet-156-piped-input-is-read-only-from-a-pipe-or-a-file)
- [R-FLEET-178: Lists Are Short by Default](cli-output-requirements.md#r-fleet-178-lists-are-short-by-default)
- [R-FLEET-179: Everything on Request](cli-output-requirements.md#r-fleet-179-everything-on-request)
- [R-FLEET-180: Problems First and Fine Items Counted](cli-output-requirements.md#r-fleet-180-problems-first-and-fine-items-counted)
- [R-FLEET-181: Summary Line Last](cli-output-requirements.md#r-fleet-181-summary-line-last)
- [R-FLEET-182: Large Output Is Saved to a File](cli-output-requirements.md#r-fleet-182-large-output-is-saved-to-a-file)
- [R-FLEET-183: Notes on Standard Error and No Terminal Decoration](cli-output-requirements.md#r-fleet-183-notes-on-standard-error-and-no-terminal-decoration)

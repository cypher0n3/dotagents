# Decision Log

## Overview

This specification defines the standalone `decision-log` skill: a command-line tool over one YAML file that holds the decisions an operator owes, open questions (in grill-me sessions or otherwise), and unfixed review findings, as lettered cards.
It keeps the operator decision queue of the [agent fleet specification](agent-fleet.md#operator-decision-queue) outside the `agent-fleet` skill and outside task-management.
Any project or agent can use it; the fleet is one user among others.
It supports grill-me sessions fully: question cards, sessions with sub-questions and follow-ups, answer revisions with their history, and a Markdown export.
It also records standing operator rulings directly, as ruling cards, and an agent's interim ruling on an open card before the operator answers.

The skill follows the task-management pattern: a thin entry point, `skills/decision-log/scripts/decision_log.py`, over a library package, `decision_log_lib/`, that reads and writes YAML through the shared `yaml_lite` and `schema_lite` packages described in [YAML Lite and Schema Lite](yaml-lite.md#library-location).
The tool needs only the Python 3 standard library and the `skills/_lib` folder beside the skill, whose `locked_file` package provides the [locked writes](yaml-lite.md#locked-file-writes).

Each rule below is a contract that the tests in `.ci_scripts/` check.

## Storage

The decision log is one YAML file.

- `--file PATH` names the file.
- Without `--file`, the environment variable `DECISION_LOG_FILE` names it.
- Without either, inside a fleet work root, the file is the fleet's shared log, `{root}/_data/decisions.yaml` under the work root, where `root` comes from the [fleet configuration](fleet-config.md) and defaults to `agents`.
- Outside a fleet, the file is the per-user log `decision-log/decisions.yaml` under `$XDG_DATA_HOME`, which falls back to `~/.local/share` when the variable is unset or empty, as the XDG Base Directory specification defines.
  The fleet quartermaster keeps its own cards and rulings in this per-user log, never in a fleet's work root.

The fleet configuration is read through the shared reader of [Fleet Configuration and Agent File Layout](fleet-config.md#shared-reader), with the same `--config` flag, `AGENT_FLEET_CONFIG` variable, user-wide file, and precedence, so `root` may come from any of them.
The work root is resolved as [kickoff resolves it](agent-fleet.md#kickoff-ritual):

1. When `AGENT_WORK_ROOT` is set, it is the work root, and it must hold the configured root directory (`agents/` by default); otherwise a command that needs the work root fails rather than fall back, while one whose file `--file` or `DECISION_LOG_FILE` names reads it without checking.
2. Otherwise the work root is the first directory at or above the current directory that the shared [fleet discovery](fleet-config.md#discovery-and-precedence) selects.
3. Otherwise there is no work root, and the per-user log applies.

Strict fleet mode refuses that last step.
With `--fleet`, or with `DECISION_LOG_FLEET` set to a non-empty value, a command that finds no work root fails with exit `1` instead of using the per-user log.
`--file` and `DECISION_LOG_FILE` still name the file in strict mode.
The fleet-monitor daemon and fleet agents run in strict mode, so a missing work root is an error to report, never a silent write to a private log.

The tool never uses an ad-hoc dot directory; any per-user location it needs comes from the XDG base directories with their standard fallbacks.
The lock file sits beside the log, as [Concurrency](#concurrency) describes, so it needs no per-user location of its own, and the tool keeps no cache.

`init` creates the log's parent directories when they are missing.
Every command prints the resolved path of the file it used, so a caller can see which log it read or changed.

The file is a mapping with three keys, in this order:

- `meta`: a mapping with `id`, the log's identifier, an optional `title`, the `created` timestamp of the file, and `last_ruling`, the highest ruling number assigned so far, starting at `0`.
- `open`: the list of cards that still need attention, oldest first.
- `answered`: the list of archived cards, in the order they were archived.

A card enters `open` when it is added and stays there after it is answered or closed, until `archive` moves it to `answered`.
A resolved card left in `open` is the signal that its staleness scan has not yet run.
The `answered` section also holds withdrawn and superseded cards, since archiving takes every resolved card.

Comments and layout in the file survive every write, because the tool reads and writes through `yaml_lite`.
The file is changed only through mutating commands; an ambiguous hand edit that breaks the schema makes every command fail until it is fixed.
The read commands `list`, `show`, `check`, and `export` use the shared helper's in-memory dry-run view and leave the source file unchanged.

### Log Identifiers

Each log has an identifier, set once at `init`, so cards and rulings can be cited across logs.

- An identifier is lowercase ASCII letters, digits, `.`, `_`, and `-`, starting with a letter or digit.
- `init --log-id ID` sets it.
- Without `--log-id`, the per-user log takes `quartermaster`.
  Any other log takes the fleet name from `FLEET_MONITOR_FLEET` when set, otherwise the work root's folder name when a work root resolves, and otherwise the name of the folder holding the file.
  A derived name is lowercased, each run of characters outside the allowed set becomes `-`, and leading and trailing `-`, `.`, and `_` are stripped; an empty result is an error that asks for `--log-id`.
- A card is cited as `<log-id>:<letter>`, such as `alpha:C`, and a ruling as `<log-id>:<number>`, such as `alpha:12`.

Every command's output names the log's identifier as `log`.

## Card Schema

A card is a mapping with these keys, written in this order:

- `letter`: the card's identifier, one or more uppercase ASCII letters.
- `type`: `decision`, `question`, or `ruling`; see [Card Types](#card-types).
- `key`: an optional idempotency key, a non-empty string; see [Idempotency Keys](#idempotency-keys).
- `session`: optional; the name of the grill-me session the card belongs to; see [Sessions](#sessions).
- `ask`: present exactly when `session` is; the card's place in the session's ask sequence, such as `Q7` or `Q7a`.
- `parent`: optional; the letter of the session card this sub-question belongs to.
- `follows`: optional; the letter of the card this one follows up.
- `question`: what needs deciding or answering, with enough context to answer without reading anything else; a ruling card has none.
- `statement`: ruling cards only; the standing ruling, in one or more sentences, with any [appended](#ruling-card-follow-ups) follow-up on further lines.
- `evidence`: ruling cards only; a non-empty list with one mapping per operator message, oldest first, each with `quote`, `where`, and `when`; see [Evidence](#evidence).
- `scope`: optional, ruling cards only; what the ruling covers.
- `tags`: optional, ruling cards only; a list of unique, non-empty strings.
- `ruling`: ruling cards only; the card's ruling number; see [Rulings](#rulings).
- `context`: what the answerer needs to know; required on a question and optional on a decision.
- `owner`: who answers: `operator`, an agent's name, or `research`; required on a question and optional on a decision.
- `options`: one to 26 choices, each a mapping with an `id` and a `text`; `add` and `promote` still require two or more, and only an [answer that adds an option](#option-references) can leave a card with one.
- `option_history`: optional; a list, oldest first, of mappings that each hold `at`, the timestamp of the change, `options`, the card's option list before an answer added an option, and `given`, the exact `--option` value that caused the change, or the `--option-text` value when the answer gave no `--option`.
- `recommendation`: a mapping with `option`, the `id` of the recommended choice, and `reason`, one sentence of reasoning.
- `silent_default`: a mapping with `text`, what happens if no answer arrives, and an optional `deadline` timestamp after which that default applies.
- `status`: one of `open`, `interim`, `answered`, `withdrawn`, or `superseded`.
- `interim`: present when `status` is `interim`, and kept as audit on a card that was answered, withdrawn, or superseded after an interim ruling; see [Interim Rulings](#interim-rulings).
- `requester`: optional; who opened the card, such as `captain` or `fleet-monitor`.
- `blocks`: optional; a list of unique, non-empty identifiers of the work this card blocks, such as task-management task IDs.
- `created`: the timestamp the card was added; for a historical card, the past time given with `--at`; see [Historical Cards](#historical-cards).
- `historical`: optional, `true` only on a card added with `--at`.
- `recorded_at`: present exactly when `historical` is, the timestamp the card was really added.
- `answer`: present only when `status` is `answered` and the card is not a ruling card; see [Answers](#answers).
- `revisions`: optional; the card's earlier answers, oldest first, or for a ruling card its earlier states, each a mapping with `statement`, `evidence`, and `ruling` as they were, and `recorded_by` and `at`, who replaced that state and when, as for an answer; see [Answer Revisions](#answer-revisions) and [Ruling Card Follow-Ups](#ruling-card-follow-ups).
- `closed`: present only when `status` is `withdrawn` or `superseded`; see [Closing a Card](#closing-a-card).

Every timestamp is UTC in the form `2026-12-11T10:00:00Z`.

### Card Types

A `decision` is a choice the operator owes.
It needs `options`, a `recommendation`, and a `silent_default`, and every answer it holds is an operator ruling with a ruling number.

A `question` is anything asked of the operator, of an agent, or of research, in a grill-me session or otherwise, and also any review finding left unfixed by the change that found it.
It needs `owner` and `context`, and it may carry `options` and a `recommendation`, but it has no `silent_default`.
A recommendation needs options and names one of them.
A question's answer takes a ruling number only when the answer is the operator's; see [Rulings](#rulings).
`promote` turns an open question into a decision.

A `ruling` is a standing operator ruling recorded directly, with no question, options, recommendation, or answer; see [Ruling Cards](#ruling-cards).

All types share one file, one lock, one letter sequence, one log identifier, and the same `check` exit codes, and any can be cited as a blocker.

### Ruling Cards

Traces To: R-FLEET-250

A ruling card records an operator ruling that was given outside any card, so the log can cite it and search for it like an answered card's ruling.

- It holds `statement`, `evidence`, an optional `scope`, optional `tags`, and the usual `letter`, `type`, `key`, `created`, and history keys; it holds none of `question`, `options`, `recommendation`, `silent_default`, and `answer`.
- It is created with status `answered` and takes the next ruling number from `meta.last_ruling` in the same write, as [Rulings](#rulings) assigns, and it is cited `<log-id>:<number>` like an answered card's ruling.
- Its evidence is a list of the verbatim quotes, with where and when, that [Evidence](#evidence) requires of a ruling; `add` writes a one-entry list, and each quote is required and non-empty.
- Its one state change is from `answered` to `superseded`, when a later card is added with `--supersedes`; `promote`, `interim`, and `close` refuse it as they refuse any card that is not open, and `answer` refuses it except with `--append`; see [Ruling Card Follow-Ups](#ruling-card-follow-ups).
- `list --ruling N`, `show <log-id>:<number>`, `show --ruling N`, `list --status answered`, and `list --search` find it as they find an answered card.
  The search reads its statement, scope, tags, and every evidence quote.
  For an answered card it also reads every quote in its current answer's evidence list.
- `export --rulings` lists it with the answered cards' rulings.

### Interim Rulings

Traces To: R-FLEET-251

An interim ruling is an agent acting on its own ruling about an open decision or question before the operator answers.
`interim` records it and moves the card to status `interim`, with an `interim` mapping that holds:

- `option`: the ID of the option the agent acts on.
- `reason`: why, in one sentence.
- `applied_by`: who applied it, the agent name that the shared caller resolver of [Fleet Configuration](fleet-config.md#shared-reader) returns, else `HERDR_PANE_ID`, else `outside herdr`.
- `at`: the timestamp it was applied.

An interim card is listed as open by default and still blocks, so `check` exits `0` for it and `archive` refuses it.
`answer` works on it as on an open card and keeps `interim` as audit; the answer holds `interim_result`, `confirmed` when it names the option the interim ruling chose and `overturned` otherwise, a note-only answer included.
A revision made with `--revise` carries no `interim_result` of its own; an appended answer keeps it, recomputed when the option changes.
`close` and `add --supersedes` close an interim card, which keeps its `interim` mapping.
A silent default stays as it is.

### Sessions

A session groups the cards of one grill-me session under a name, in the order they were asked.

- `add --session NAME` puts a card in a session and gives it the next ask label, `Q1`, `Q2`, and so on, one more than the highest number in the session.
- `add --parent LETTER` makes a sub-question of a top-level session card; it joins the parent's session and takes the parent's label with the next lowercase letter, `Q7a`, `Q7b`, and so on, up to 26 sub-questions.
  A sub-question cannot have sub-questions of its own, and a `--session` given with `--parent` must name the parent's session.
- `add --follows LETTER` records that a card follows up an earlier one; inside a session the follow-up still takes the next top-level label.
- A card's ask label never changes.
- A session's ask order sorts by number, then by sub-question letter, so `Q7` comes before `Q7a`, and `Q7a` before `Q8`, whatever section the cards are in.

### Letters

The tool assigns a card's letter; a caller never chooses one.

- Letters run `A` to `Z`, then `AA`, `AB`, and so on, in the order of spreadsheet columns.
- A new card takes the letter after the highest letter in either section, so the first card is `A`.
- A letter is never reused within a file, because cards are never deleted and archived cards keep their letters.
- A letter is unique across both sections; a file with a repeated letter fails validation.

A letter on its own names a card for the life of the file, which is what lets a blocker ledger cite it.

### Rulings

An operator ruling is an answer given by the operator, and its `answer` mapping carries a ruling number so the ruling can be cited.

- Every answer to a decision is an operator ruling.
- An answer to a question is an operator ruling only when `answer --operator` states that the evidence quotes the operator; any other answer to a question, such as one from research or an agent, carries no ruling number.
- `answer` assigns, to each operator ruling, the number `meta.last_ruling + 1` and stores it back in `meta.last_ruling` in the same write.
- Numbers are assigned in the order answers are recorded, are never reused, and never change, including when the card is archived.
- A ruling card takes the next number when it is added, and keeps it when a later card supersedes it.
- Only operator rulings hold a ruling number; withdrawn and superseded cards and answers that are not the operator's do not consume one.
- A revised answer keeps its ruling number in the card's `revisions`, and the revision that replaces it takes a new number when it is an operator ruling, except an [appended](#answer-revisions) revision, which keeps the number of the answer it extends.
- Ruling numbers are unique across the file, except that one card's consecutive appended answers, ending at its current answer, hold the same number, and none exceeds `meta.last_ruling`.

When a project keeps a separate record repository, the ruling is also committed there, and the answer's optional `record` field cites that record, such as a commit or a file path and entry number.

### Evidence

A ruling stands on the operator's own words, and the tool relies on the agent recording it to quote them properly, not on any technical gate.

- `answer` requires `--evidence QUOTE`, the source's words quoted verbatim (the operator's, for a ruling), except with `--append`, whose text is the quote, and records `--evidence-where TEXT`, where they were given, such as a session or a channel, and `--evidence-when TIMESTAMP`, when they were given.
  `--evidence-when` is normalised to the UTC timestamp form, and a `--evidence-when` more than 5 minutes after the current time is refused, since evidence cannot postdate its recording.
  `--evidence-where` and `--evidence-when` are defaulted when omitted, and the accepted timestamp forms are those of [Tolerant CLI](cli-tolerance.md#tool-sections).
- An answer's `evidence` is a list with one entry per operator message, oldest first, and each entry holds its own `quote`, `where`, and `when`; `answer` writes a one-entry list and `--append` adds an entry.
- A ruling card's `evidence` is a list of the same entries, one per operator message, and its `--evidence` is required.
- The agent recording a ruling is responsible for exact quoting and accurate evidence.
- A ruling without a verbatim quote of the operator is not an operator ruling, whatever the card says.

The tool also records who recorded the answer, as audit information only; it gates nothing.
`recorded_by.pane` is `HERDR_PANE_ID` when set, and otherwise `outside herdr`.
`recorded_by.agent` is the agent's name when the current directory is inside an agent home, a standalone or lane peer folder resolved through [folder identity](fleet-config.md#inferring-the-agent-from-the-working-directory) and matched to the `agents` map, and is left out otherwise.

### Options

Each option's `id` is an uppercase letter assigned in order, `A` for the first `--option`, `B` for the second, and so on.
The recommendation names one of the card's option IDs.

### Option References

An option reference is a value that names one option: `answer --option` and `--recommend` of `add` and `promote` take one.
The same rules apply to every such place, and each fix is reported on standard error as a `Note:` line, as [Tolerant CLI](cli-tolerance.md#golden-rule) requires.
A command that takes a card letter, such as `close --superseded-by`, does not name an option, so these rules do not apply to it.

A reference is resolved in this order:

1. Trim it.
   Strip one leading prefix, which is one ASCII letter written as `(b)`, with or without whitespace after it, as `b` followed by `)`, `.`, `:`, or `-` and then whitespace or the end, or as the word `option` and whitespace before it, such as `option b` or `Option B)`.
   `B-tree` has no prefix, and `(b)foo` has the prefix `(b)`.
2. When the value is a single ASCII letter, or the prefix was all of it, the reference is that letter, upper-cased.
   Otherwise it is the text after the prefix.
3. A letter that an option of the card holds names that option.
4. A text is compared with each option's text, ignoring case and surrounding whitespace, and names the option whose text equals it.
   Only an equal text names an option, so `node` does not name `Use node`, `no` does not name `Use node`, and a near miss such as `Postgress 15` or `Postgres 16` against `Postgres 15` names none.
   When it equals several options, the reference is an error that names them.
5. A letter that no option of the card holds is an error on `add`, `promote`, and `answer` alike: a usage error that lists the card's options, such as `options are A (x1), B (y1)`, and whose example uses the first option's letter.
   A letter never adds an option and never skips ahead to the next unused letter.
6. A text that step 4 left unresolved names no option.
   `add` and `promote` refuse it with the same usage error as step 5.
   `answer` adds an option, as below.

`answer` adds an option only in two cases, since the evidence shows the operator chose something new: `--option-text` is given without `--option`, or `--option` is a text, not a letter, that names no option.

- The new option's ID is the next unused letter, the letter after the card's last option ID, or `A` on a card with none.
  A card that already holds 26 options refuses the answer.
- The option's text is `--option-text` when given, otherwise the text after the prefix of the reference.
- The card's option list from before is appended to `option_history`, with the exact `--option` value as `given`, or the `--option-text` value when there is no `--option`, in the same write as the answer.
- The answer's `option` is the resolved or added option ID.

`add` and `promote` strip a letter prefix, in the form of step 1, from each `--option` text with a `Note:` line, whatever letter it names.
They then collapse option texts equal ignoring case and whitespace into the first, with a `Note:` line, before counting options and resolving `--recommend`.

When `--option` resolves to an existing option and `--option-text` is also given, a text equal to that option's text, ignoring case and surrounding whitespace, is accepted without a line.
Any other text is ambiguous between answering the existing option and adding a new one, so it is a usage error that names the option and its text and shows both corrections: `--option` alone, and `--option-text` alone.

Each fix is reported in one of these forms:

- a reference that is not exactly the ID it names: `Note: read <given> as option <ID>`.
- an added option: `Note: added option <ID>: <text>`.
- a stripped prefix on `add` or `promote`: `Note: read option <given> as <text>`.
- a collapsed option text: `Note: collapsed option <given> into <text>`.

### Answers

An `answer` mapping holds:

- `option`: optional; the chosen option ID.
- `note`: optional; free text, such as an answer that picks no listed option or adds a condition.
- `by`: optional; who answered.
- `ruling`: the ruling number, present only on an operator ruling; see [Rulings](#rulings).
- `interim_result`: present only on the answers of a card that was interim, the first answer and any answer that extends it; `confirmed` or `overturned`; see [Interim Rulings](#interim-rulings).
- `record`: optional; a reference to the ruling in an external record repository.
- `evidence`: a non-empty list of mappings, each with `quote`, `where`, and `when`; see [Evidence](#evidence).
- `recorded_by`: a mapping with `pane` and an optional `agent`; see [Evidence](#evidence).
- `at`: the timestamp the answer was recorded.

An answer holds at least one of `option` and `note`, and an `option` must be one of the card's options, which an [added option](#option-references) is.

### Answer Revisions

An answer can be revised without losing what it replaced.

- `answer` on an answered card fails unless it passes `--revise`, and `--revise` on a card that is not answered fails.
- A revision appends the current answer to the end of the card's `revisions` list and records the new answer in its place, with the same evidence rules as any answer.
- Revisions are never edited or removed, so the card holds its full answer history, previous answers and their evidence included.
- `answer ID --append TEXT` is a revision that adds to the answer, for an operator message that gives more context after the answer was recorded.
  It implies `--revise`, which it accepts, and TEXT is the operator's follow-on message, verbatim.
  In one locked write it appends the current answer to `revisions`, adds TEXT to the end of the new answer's `note` on a new line, or sets the `note` when there was none, and adds one `evidence` entry whose `quote` is TEXT.
  The new entry's `where` and `when` default, and a future `when` is refused, as for any answer.
  The new answer keeps the ruling number, `by`, and `record` of the answer it extends, and `--by` and `--record` replace those two; `--option` sets the option, which must be one the card already has, and otherwise the option is kept.
  With an option change on a card whose first answer had an `interim_result`, the result is recomputed against the interim option.
  `--append` with `--evidence`, `--note`, `--option-text`, or `--operator`, each even when empty, is a usage error with exit code `1` that writes nothing, and so is an empty TEXT; `answer` without `--evidence` or `--append` stays a missing-argument error with exit code `2`.
- A ruling card takes only `--append`; see [Ruling Card Follow-Ups](#ruling-card-follow-ups).
- `show` prints the card with its `revisions` and every `evidence` entry in order, and `list --ruling N` and `show --ruling N` find a card by a revised ruling as well as its current one.

Traces To: R-FLEET-258

### Closing a Card

A `closed` mapping holds:

- `reason`: why the card closed without an answer.
- `superseded_by`: present only when `status` is `superseded`; the letter of the card that replaces this one, which must exist in the file.
- `at`: the timestamp the card closed.

`add --supersedes` writes the reason `Superseded by <letter>`.

### Historical Cards

Traces To: R-FLEET-240

`add --at TIMESTAMP` moves a card kept elsewhere into the log at the time it was really opened, matching the work log's [Historical Entries](work-log.md#historical-entries).
It is for backfill only, and the switch's help says so.

- The value, and the refusal of a future time, are those of [Past Times](cli-tolerance.md#past-times).
- `created` is the time given, and the card holds `historical: true` and `recorded_at`, the current time.
- The card takes the next letter and goes at the end of `open`, whatever its date, and no existing card changes.
- A `--deadline` duration still counts from the current time.
- `show` prints `historical` and `recorded_at` as stored, a `list` summary holds both, and `export` prints a `Historical: dated <created>, recorded <recorded_at>` line.
- Its answer needs no other switch: `answer` takes `--evidence-when` for the time the words were given, and its `at` stays the time it was recorded.

### Idempotency Keys

A key lets an automated requester open a card once and close it later without tracking the letter.

- At most one card with status `open` or `interim`, or answered ruling card, may hold a given key.
- `add --key KEY` with an open or interim card already holding that key changes nothing and reports the existing card.
- A key on a resolved card does not block a new card with the same key, so a condition that clears and recurs opens a fresh card.
- An interim card is not resolved: it holds its key as an open card does.
- `close --key KEY` closes every open or interim card holding the key.
- An answered ruling card holds its key until a later card supersedes it: `add --type ruling --key KEY` with an answered ruling card already holding that key changes nothing and reports the existing card.
- `add` without `--key` follows [Retried Commands](cli-tolerance.md#retried-commands), which return an open card that already holds the same request.

The fleet-monitor daemon's `stuck-input` card uses a key naming the fleet and the stuck draft, so it opens one card per stuck draft and closes that card itself once the captain's input box is empty, as the [fleet-monitor daemon](agent-fleet.md#fleet-monitor-daemon) requires.

### Ruling Card Follow-Ups

Traces To: R-FLEET-258

`answer ID --append TEXT` on an answered ruling card records the operator's follow-up message, and it is the only answer a ruling card takes.

- In one locked write it appends `{statement, evidence, ruling}` as the card has them to `revisions`, with the appender as `recorded_by` and the time of the write as `at`, adds TEXT to the end of `statement` on a new line, and adds one `evidence` entry whose `quote` is TEXT.
  The entry's `where` and `when` default, and a future `when` is refused, as for any answer.
- The card keeps its `ruling` number and `meta.last_ruling` does not change.
- `--option`, `--by`, and `--record` are usage errors, since a ruling card holds no option, answerer, or record reference, and so are `--evidence`, `--note`, `--option-text`, `--operator`, and an empty TEXT, as for any `--append`.
- A superseded ruling card is refused with `Card ID is superseded, not answered`.
- `answer ID` without `--append`, `--revise` included, is refused with `Card ID is a ruling; use answer ID --append TEXT to add the operator's follow-up.` and writes nothing.

## Commands

Every command accepts `--file PATH`, `--config PATH`, and `--fleet`, before or after the command name.
The switch synonyms, case-insensitive letters and enumerated values, and derived defaults of every command are those of [Tolerant CLI](cli-tolerance.md#tool-sections).
Wherever a command takes a letter, it also takes a citation `<log-id>:<letter>`; wherever it takes a ruling number, it also takes `<log-id>:<number>`.
A citation naming another log's identifier is an error.
A command that changes the file validates the result before writing it and writes nothing when validation fails.

### `init`

`init [--title TEXT] [--log-id ID]` creates the file and any missing parent directories, with `meta` holding the log identifier and `last_ruling: 0`, an empty `open`, and an empty `answered`.
It fails when the file already exists; it checks that while holding the lock, so two concurrent `init` runs create the file once.

### `add`

`add QUESTION [--type decision|question|ruling] [--option TEXT ...] [--recommend OPTION --reason TEXT] [--default TEXT [--deadline WHEN]]` opens a card; the type defaults to `decision`.

- A decision needs `--option` at least twice, `--recommend`, `--reason`, and `--default`.
- A question needs `--owner NAME` and `--context TEXT`, may take options and a recommendation, and refuses `--default`.
- `--option` is repeated once per choice, and a card with options has between two and 26.
- `--recommend` takes an [option reference](#option-references) to one of the card's options, and `--recommend` and `--reason` go together.
- `--deadline` needs `--default` and takes either a timestamp or a duration from now, a whole number followed by `m`, `h`, or `d`, such as `24h`.
- `--owner NAME` and `--context TEXT` are optional on a decision.
- `--session NAME`, `--parent LETTER`, and `--follows LETTER` place the card; see [Sessions](#sessions).
- `--requester NAME`, `--blocks ID ...`, and `--key KEY` are optional.
- `--at TIMESTAMP` backdates the card; see [Historical Cards](#historical-cards).
- `--supersedes LETTER ...` closes each named open, interim, or answered ruling card as superseded by the new card, in the same write; a named card that is none of these, or unknown, refuses the whole command.

With `--type ruling`, the positional text is the card's `statement`, and the command is `add STATEMENT --type ruling --evidence QUOTE [--evidence-where TEXT] [--evidence-when TIME] [--scope TEXT] [--tag TAG ...] [--supersedes LETTER ...] [--key KEY] [--at TIME]`; see [Ruling Cards](#ruling-cards).

- `--evidence` is required and non-empty; without it the command is a usage error and writes nothing.
  `--evidence-where` and `--evidence-when` default and normalise as on `answer`, and a future `--evidence-when` is refused.
- `--option`, `--recommend`, `--reason`, `--owner`, `--context`, `--default`, and `--deadline` are usage errors.
- `--evidence`, `--evidence-where`, `--evidence-when`, `--scope`, and `--tag` are usage errors on any other type.

The output names the card's letter, its `ask` label when the new card is in a session, and whether it was created, as `created: true`, or already open under the same key or as the same retried request, as `created: false`, in which case it names only the letter.

### `interim`

Traces To: R-FLEET-251

`interim LETTER --option OPTION --reason TEXT` moves an open decision or question that has options to status `interim` and records the `interim` mapping of [Interim Rulings](#interim-rulings); `--option` is an [option reference](#option-references) that must name an option of the card.
It refuses a card that is not open with the error of any refused state change, and a card with no options.
The output names the letter and the status.

### `promote`

`promote LETTER [--option TEXT ...] [--recommend OPTION --reason TEXT] --default TEXT [--deadline WHEN]` turns an open question into a decision.
The card keeps its letter, session, ask label, context, and owner; it keeps its options and recommendation unless the flags replace them, and options given without `--recommend` drop the old recommendation.
The result must hold everything a decision needs, or nothing is written.
`promote` refuses a card that is already a decision or is not open.

### `list`

`list` prints a mapping whose `cards` key holds a summary of each matching card, an empty list when none match: its letter, type, session, ask label, and owner when set, status, section, question (a ruling card's `statement`, `scope` and `tags`), `changed_at`, deadline when set, and `overdue: true` when its deadline has passed while it is open.

- `--status STATUS` filters by status and may be repeated; the default is `open` and `interim`, or every status when `--ruling`, `--session`, or `--key` is given, and `all` matches every status.
- `--overdue` keeps only open cards whose deadline has passed, which is the scan for silent defaults that now apply.
- `--key KEY` keeps only cards holding that key.
- `--search PATTERN` keeps only cards whose question, context, option texts, key, or answer note match the pattern, read as [R-FLEET-244](fleet-search-requirements.md#r-fleet-244-one-rg-style-matcher) and [The Matcher](fleet-search.md#the-matcher) read it, with `-e`, `-F`, `-i`, `-s`, `-S`, `-w`, `-x`, `-v`, and `-U`; a pattern with no capital letter ignores case.
  `list --status answered --search TEXT` is the lookup of recorded rulings to run before asking the operator again.
- `--ruling N` keeps only the card holding ruling number `N`, current or revised, given as a number or a citation.
- `--type TYPE` keeps only decisions, only questions, or only ruling cards.
- `--session NAME` keeps only the session's cards and lists them in ask order.
- `--since WHEN` and `--until WHEN` keep only cards whose `changed_at` falls within the bounds, inclusive; they combine with every other filter and leave the default statuses unchanged (R-FLEET-121 in [Agent Fleet Coordination Requirements](agent-fleet-requirements.md#r-fleet-121-decision-log-change-date-filters)).
  `changed_at` is the current answer's `at` time, a revision's included, for an answered card, the `at` of the latest revision for a ruling card that has been appended to, the closing `at` time for a withdrawn or superseded card, the `interim` time for an interim card, and `created` otherwise, a ruling card never appended to included; archiving does not change it, so archived cards still match.
  WHEN is a timestamp in any form the shared timestamp parser accepts, a UTC date `YYYY-MM-DD` (the start of the day for `--since` and its end for `--until`), or a duration such as `24h`, read as that long ago; an invalid or out-of-range value is a usage error that lists these forms.

An answered card's summary also carries, as `quote`, the quote of the first entry of its answer's evidence, and its `ruling` number when it has one; a ruling card's summary holds `statement`, `scope`, `tags`, `quote`, and `ruling` in place of `question`, its `quote` being that of its first evidence entry.

Without `--session`, cards from `open` come before cards from `answered`, each section in file order.
A sub-question whose parent is also listed appears in the parent's `subquestions` list instead of at the top level.

### `show`

`show CITATION` prints the whole card with its section.
The citation is a letter, `<log-id>:<letter>`, or a ruling citation `<log-id>:<number>`; `show --ruling N` also selects the card holding ruling number `N`.

### `answer`

`answer LETTER --evidence QUOTE [--evidence-where TEXT] [--evidence-when TIMESTAMP] [--option OPTION] [--option-text TEXT] [--note TEXT] [--by NAME] [--record REF] [--operator] [--revise]`, or `answer LETTER --append TEXT [--option OPTION] [--evidence-where TEXT] [--evidence-when TIMESTAMP] [--by NAME] [--record REF]`, records the answer with its evidence and recorder, assigns a ruling number to an operator ruling, and sets the status to `answered`.
`--operator` states that the evidence quotes the operator; it makes a question's answer a ruling, and a decision's answer is a ruling with or without it.
`--revise` replaces the answer of an answered card; `--append` adds the operator's follow-on message to it; see [Answer Revisions](#answer-revisions).
`answer` declares `--option` as its `stray_switch`, so the example of `answer A B` is `answer A --option B`, as [Usage Errors](cli-tolerance.md#usage-errors) orders.
The output names the letter, the status, the ruling number when one was assigned, and, after a revision, the number of `revisions`.
It needs `--option` or `--note`, resolves `--option` as an [option reference](#option-references) and adds the option when none matches, adds an option with the next letter, with a `Note:` line, when `--option-text` comes without `--option`, refuses an answered card without `--revise`, refuses a withdrawn or superseded card, and refuses a ruling card unless `--append` is given.
On an interim card it records `interim_result` as [Interim Rulings](#interim-rulings) states.

### `close`

`close LETTER --reason TEXT` withdraws an open or interim card, setting its status to `withdrawn`.
With `--superseded-by LETTER`, the status is `superseded` instead, and the replacing card must exist and differ from the closed one.
`close --key KEY --reason TEXT` closes every open or interim card holding the key, and closing none is a success, so a requester can repeat it safely.
`close` refuses a card whose status is not `open` or `interim`, a ruling card included, and `--superseded-by` cannot be combined with `--key`.

### `archive`

`archive [LETTER ...]` moves resolved cards from `open` to the end of `answered`.
Without letters it moves every resolved card in `open`; with letters it moves those cards and refuses any that is still open or interim, or already archived.

### `export`

`export --rulings` prints a Markdown section titled `Rulings` that lists, in ruling-number order, every answered card's current ruling and every ruling card, with the ruling citation as each heading; a ruling card shows its statement, scope, tags, and every evidence entry, and a superseded ruling card is left out.
A log with no ruling is an error.
`--rulings` and `--session` are exclusive, and one is required.

`export --session NAME [--format markdown]` prints the session as a Markdown section titled `Resolved Questions`, ready to paste into the document the session refines; `markdown` is the only format and the default.

- An intro sentence follows the title: ``The questions of session `<name>` in decision log `<log id>`, in the order they were asked.``
- Each card gets a heading with its ask label, `###` for a top-level card and `####` for a sub-question, in ask order.
- Under each heading, a list gives the card's citation, type, and status, the card it follows up, the question, context, owner, options with the recommended one marked, the recommendation's reason, the silent default, the decision or answer with its note, ruling citation, who answered, and the quoted evidence, every entry in order, with where and when it was given, then every revision, oldest first, in the same form, and the reason a closed card closed.
- The output uses lists, never tables, and puts each sentence of a text on its own line, so it passes the repository's Markdown lint when written to a `.md` file.
- A session with no cards is an error.

Unlike every other command, `export` prints Markdown, not YAML, and does not start with `file` and `log`.

### `check`

`check LETTER` reports whether the letter names an open card, for a blocker ledger.
It prints the letter, whether it exists, and its status, and exits with:

- `0` when the card exists and its status is `open` or `interim`.
- `3` when the card exists and is resolved, so a blocker citing it is stale.
- `4` when no card holds the letter.

Only exits `3` and `4` mark a blocker stale.
Exit `1` means the check itself failed, such as a missing file, a wrong log, or no work root in strict mode; the caller reports it as an error and never reads it as "no blocker".

### Exit Codes

Every command exits `0` on success.
It exits `1` on an error: a missing or invalid file, no work root in strict mode, a citation for another log, an unknown letter outside `check`, a refused state change, a lock that stayed held past its timeout, or a failed write.
It exits `2` on a usage error from the argument parser, which also prints a corrected example command as [Tolerant CLI](cli-tolerance.md#usage-errors) defines.
An argument error the tool detects itself, such as a citation for another log, also prints that example and keeps exit `1`; the [Tolerant CLI](cli-tolerance.md#tool-sections) section of the tool lists them.
Only `check` uses `3` and `4`.

## Output

Every command except `export` prints YAML on standard output, because the output is read by people as often as by agents.
The output is a mapping that starts with `file`, the resolved path of the log, and `log`, its identifier.
Errors go to standard error as one line starting with `Error:`.
A repair of a hand-edited log is reported on standard error as [Tool-Maintained File Repair](file-repair.md) defines.
A log whose answer or ruling card holds `evidence` as one mapping is read as a one-entry list, reported as a repair, and written back as a list by the next mutating command.

## Concurrency

Every write goes through the shared [locked file writes](yaml-lite.md#locked-file-writes).

- Every command that changes the file, `init` included, holds the exclusive lock on the sidecar of the log's resolved path from before it reads the file until after the rename, so two writers never lose each other's changes and letters and ruling numbers are never reused.
- A second writer waits for the lock, then reads the file the first writer left.
- Where `flock` is unavailable, as on Windows, the lock is an exclusively created sidecar with a stale timeout, so the guarantee holds there too.
- A writer that cannot take the lock within the timeout fails with exit `1` and changes nothing.
- The new content is synced to disk in a temporary file, renamed over the log, and the directory is synced, so a crash leaves the old log or the new one, never a partial one.

Readers take no lock: `list`, `show`, and `check` read whichever whole file the last rename left.

## Validation Schema

`skills/decision-log/assets/decision-log-schema.json` is the JSON Schema for the file, within the [schema subset](yaml-lite.md#schema-subset).
The subset has no `minItems` or `maxItems`, so the schema leaves the option count to the tool's own checks below.
It checks the shape and types of the file and of every card.

The tool checks what the schema subset cannot express:

- Letters are unique across both sections.
- A card holds both `historical` and `recorded_at`, or neither.
- Ruling numbers are unique, except that one card's consecutive appended answers, ending at its current answer, repeat a number, and none exceeds `meta.last_ruling`.
- An answer's evidence list is non-empty, since the schema subset has no `minItems`.
- At most one open or interim card, or answered ruling card, holds each key.
- A card's `answer` appears only when it is answered and not a ruling card, `revisions` only beside an `answer` or on a ruling card, and `closed` only when it is withdrawn or superseded.
- A ruling card holds a statement, a non-empty evidence list of quotes, and a ruling number, has status `answered` or `superseded`, and holds none of `question`, `options`, `recommendation`, and `answer`; no other card holds a ruling-card field.
- A card holds an `interim` mapping, naming one of its options, when its status is `interim` or an answer holds `interim_result`, and otherwise only when it is withdrawn or superseded.
- A decision holds options, a recommendation, a silent default, and a ruling number on every answer; a question holds an owner and context and no silent default; both hold a question.
- A card holds an ask label exactly when it is in a session, a `parent` names a top-level card of the same session, and `follows` names a card in the file.
- Every card in `answered` is resolved.
- A card with options has between 1 and 26.
- The recommendation and every answer, revisions included, name option IDs the card has.
- Each `option_history` entry holds a list of options that is a prefix of the card's current options.

## Traceability

The skill implements these parts of the agent fleet specification and requirements.

- [Operator Decision Queue](agent-fleet.md#operator-decision-queue)
- [Fleet Monitor Daemon](agent-fleet.md#fleet-monitor-daemon)
- [Kickoff Ritual](agent-fleet.md#kickoff-ritual)
- [Fleet Configuration and Agent File Layout](fleet-config.md)
- [R-FLEET-074: Decision Log Follows the Layout](agent-fleet-requirements.md#r-fleet-074-decision-log-follows-the-layout)
- [R-FLEET-075: Agent Identity Follows the Layout](agent-fleet-requirements.md#r-fleet-075-agent-identity-follows-the-layout)
- [Operator Rulings](../../skills/agent-fleet/references/quartermaster-interfaces.md#operator-rulings)
- [Tolerant CLI](cli-tolerance.md)
- [R-FLEET-085: Clear Intent Is Fixed and Reported](agent-fleet-requirements.md#r-fleet-085-clear-intent-is-fixed-and-reported)
- [R-FLEET-086: Answers Resolve and Add Options](agent-fleet-requirements.md#r-fleet-086-answers-resolve-and-add-options)
- [R-FLEET-087: Option Input Is Cleaned](agent-fleet-requirements.md#r-fleet-087-option-input-is-cleaned)
- [R-FLEET-089: Escaped Line Breaks Are Read as Line Breaks](agent-fleet-requirements.md#r-fleet-089-escaped-line-breaks-are-read-as-line-breaks)
- [R-FLEET-091: Retried Adds Return the Existing Item](agent-fleet-requirements.md#r-fleet-091-retried-adds-return-the-existing-item)
- [R-FLEET-094: Hand-Edited Tool Files Are Repaired](agent-fleet-requirements.md#r-fleet-094-hand-edited-tool-files-are-repaired)
- [R-FLEET-240: Backdated Decision Cards](agent-fleet-requirements.md#r-fleet-240-backdated-decision-cards)
- [R-FLEET-250: Decision Log Ruling Cards](decision-log-requirements.md#r-fleet-250-decision-log-ruling-cards)
- [R-FLEET-251: Decision Log Interim Rulings](decision-log-requirements.md#r-fleet-251-decision-log-interim-rulings)
- [R-FLEET-258: Decision Log Answers Take Follow-On Context](decision-log-requirements.md#r-fleet-258-decision-log-answers-take-follow-on-context)
- [R-FLEET-011: Operator Decision Queue](agent-fleet-requirements.md#r-fleet-011-operator-decision-queue)
- [R-FLEET-035: Peer Messages Are Not Approval](agent-fleet-requirements.md#r-fleet-035-peer-messages-are-not-approval)

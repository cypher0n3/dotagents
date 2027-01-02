# YAML Lite and Schema Lite

## Overview

This specification defines the two shared, standard-library-only Python packages under `skills/_lib/`: `yaml_lite`, a round-trip YAML subset library, and `schema_lite`, a validator for a JSON Schema subset.
They replace `ruamel.yaml` and `jsonschema` for the repository's own tools, which stay standard-library only, as the [agent fleet specification](agent-fleet.md#shared-libraries) requires; `ruamel.yaml` is not vendored, and `jsonschema` cannot be, because its `rpds-py` dependency is Rust.

Each rule below is a contract that the tests in `.ci_scripts/` check.
The subset covers what the tools write; anything else is rejected with an error that names the line, never read in a way that differs from a full YAML 1.2 parser.

## Library Location

The packages live in `skills/_lib/`, which is inside the `python_roots` that `just lint-python` checks.

- A folder under `skills/` whose name starts with `_` is not a skill.
  The skill validators skip it, and the installers neither link nor report it.
- A skill reaches the library at runtime through its own resolved file path, `Path(__file__).resolve()`, walking up to `skills/` and adding `skills/_lib` to `sys.path`.
  It then imports the packages with `importlib.import_module`, because the lint configuration's import path does not include `skills/_lib`; `skills/task-management/scripts/todos_lib/__init__.py` shows the pattern.
  The installers link each skill directory into a tool's skill folder, so resolving the link lands in this repository, where `_lib` sits beside the skill.
- A skill copied out of the repository without `_lib` beside it cannot run; the skills that use the library say so in their `SKILL.md`.

## YAML Subset

A document holds one block mapping or one block sequence at column zero.
An empty or comment-only document loads as `None`.
A root written as the flow `{}` or `[]`, the form an empty root is dumped in, loads as an empty mapping or sequence, so the round trip holds.

### Encoding and Line Ends

A document is UTF-8 text; `load` raises `YamlLiteError` for a file that is not.

- A leading byte order mark is dropped on read and never written back, so a file loaded with one is written without it.
- CRLF line ends are read as LF, and the root remembers them in `yaml_newline`, so a file read with CRLF is written with CRLF; any other document is written with LF.
  A file that mixes CRLF and LF is written with CRLF throughout.
- `dump` writes exactly what `dumps` returns, with no newline translation on any platform.

### Structure

The structure is indentation-based and uses spaces only.

- Block mappings with one `key: value` per line, and block sequences with one `- item` per line.
- A sequence under a mapping key may sit at the key's own column or deeper.
- A sequence item may be a scalar or a mapping whose first key sits on the `-` line; a nested sequence directly inside a sequence item is rejected.
- Keys are plain, single-quoted, or double-quoted strings, unique within their mapping.
  Spaces between a plain key and its colon, as in `key : value`, are not part of the key and are kept on write; a quoted key must be followed directly by its colon.
  A plain key that would resolve to a non-string, such as `1`, `true`, or `null`, is rejected.
- A key with nothing after the colon and no deeper block is `null`.
- The empty flow collections `{}` and `[]` are kept as written; written with spaces inside, as `[ ]` or `{ }`, they are repaired and counted in `yaml_repairs`.
- A non-empty flow collection is repaired into block style; see [Flow Collection Repair](#flow-collection-repair).
- An optional `---` line may open the document, before any content.

### Scalars

Scalars resolve with the YAML 1.2 core schema.

- `null`, `Null`, `NULL`, `~`, and an empty value are null.
- `true`, `True`, `TRUE`, `false`, `False`, and `FALSE` are booleans.
- Decimal, `0o` octal, and `0x` hexadecimal integers are integers.
- Decimal and exponent floats, `.inf`, `-.inf`, and `.nan` are floats.
- Every other plain scalar is a string, including dates and timestamps, which stay strings.
- A plain scalar may hold `:` when no space follows it, so a URL such as `https://example.com/a` or the value `x:y` loads as a string; a `:` followed by a space inside it, or a `:` at its end, is rejected.
- Single-quoted strings use `''` for a quote; double-quoted strings use the YAML escapes `\0 \a \b \t \n \v \f \r \e \" \/ \\ \N \_ \L \P \xHH \uHHHH \UHHHHHHHH`, a backslash before a space, and a backslash before a tab, which is a tab.
- A quoted or plain scalar must end on its own line; the error for an unclosed quote points to block scalars for multi-line text.
- Block scalars use `|` (literal) or `>` (folded), each with an optional `-` or `+` chomping indicator; an explicit indentation indicator is rejected.
- A whitespace-only line inside a block scalar may hold at most the block's indentation in spaces, and reads as an empty line; one with more spaces than that, or with a tab, is rejected rather than read in a way a full YAML reader would not.
  Before the first content line, the block's indentation is not yet known, so any whitespace-only line there is rejected.

### Comments and Blank Lines

Comments are kept on load and written back on dump.

- A full-line comment or blank line belongs to the entry on the next content line and is written before that entry, at the same offset from it.
- A trailing `# comment` after a value or key belongs to that entry; a space or a tab before the `#` starts it.
- Comments and blank lines before the first content line, including the `---` line, form the document header, and those after the last content line form the footer.

### Rejected Syntax

These raise `YamlLiteError`, naming the line where the error has one.

- Anchors `&`, aliases `*`, tags `!`, directives `%`, explicit keys `?`, and the reserved indicators `@` and a backtick.
- A second document and the `...` document end marker.
- Tabs in indentation, a whitespace-only line holding a tab outside a block scalar, inconsistent indentation, and a plain scalar continued on the next line.
- A plain scalar containing `:` or ending in `:`, and a quoted scalar with text after its closing quote.

### Flow Collection Repair

Hand-written flow collections are read and written back in block style, rather than rejected.

- A flow sequence `[...]` or flow mapping `{...}` may hold scalars and nested flow collections, after `key:` or as a `- {...}` sequence item.
- The collection must open and close on one line; a multi-line flow collection is rejected.
- Quoted scalars inside may hold commas, colons, brackets, braces, and `#`.
- A plain scalar inside may not hold `:`, `,`, or a bracket or brace; quote it instead.
- A flow mapping entry needs `key: value` with a space after the colon, or `key:` for null; a trailing comma is allowed.
- A sequence directly inside a sequence, a `key: value` pair inside a flow sequence, an empty entry, and a duplicate or non-string key are rejected.
- The loaded root's `yaml_repairs` lists the line number of each repaired collection, outermost only, so a tool can report the repair.
- On dump, a repaired collection is written in block style with the file's indentation convention, and a trailing comment on its line stays on that line.

## Round-Trip Contract

`load` returns `CommentedMap` and `CommentedSeq`, subclasses of `dict` and `list` that carry the comments and layout of what was read.

- Loading then dumping an unchanged document reproduces it byte for byte, apart from whitespace-only lines, which become empty, and a final newline, which is always written.
- A scalar keeps its original spelling, such as quotes or block style, while its value is unchanged; a changed value is written in canonical style.
- Key order is insertion order; a new key goes last, and a deleted key takes its comments with it.
- `del`, `pop`, `popitem`, and `clear` on a `CommentedMap` drop the removed keys' comments and spelling, so a key added again later is written fresh.
- A mapping item keeps its comments when it moves within or between sequences.
- A sequence remembers the source style of every item by position, mapping items included; a scalar keeps its spelling and comments only while its position still holds the same value, so inserting or removing an item never moves a comment or quoting style onto a different item.
- A plain `dict` or `list` dumps in canonical style: two-space mapping indent, and the first key of a sequence item on the `-` line.
- A new sequence takes the indentation of the nearest enclosing loaded sequence relative to its key, so an addition matches the file's style; with no loaded sequence above it, it sits two spaces under its key.

### Canonical Scalars

`dump` writes a scalar so that `load` reads back the same value and type.

- A string is plain when that is unambiguous: not empty, no leading or trailing space, no leading indicator, no `:` or `#` and no trailing `:`, and not a word or number that resolves to another type, a YAML 1.1 boolean such as `yes`, a YAML 1.1 number such as `1_000`, `0b101`, or the base-60 `1:30`, or a date or timestamp.
- Any other single-line string is single-quoted, or double-quoted when it has control characters.
- A multi-line string is a literal block scalar, `|-` with no trailing newline or `|` with one, or double-quoted when a line has leading or trailing whitespace that a block would lose.
- A string ending in two or more newlines is double-quoted, because a `|+` block would absorb the blank lines that follow it; it reads back exactly.

## Schema Subset

`schema_lite.validate(instance, schema)` raises `SchemaValidationError` for the first failure, with the JSON path of the failing value.
`schema_lite.iter_errors` returns every failure.
`schema_lite.resolve(schema, root)` follows local `$ref` pointers until the schema names no other, for a caller that walks a schema itself.
A subschema that uses a keyword outside this list raises `SchemaError` when validation reaches it, so an unsupported rule is never skipped silently for a value it applies to; a subschema validation never reaches, such as one under `$defs` that no `$ref` uses or under a property the instance lacks, is not inspected.

- Annotations, which never fail: `$schema`, `$id`, `$comment`, `title`, `description`, `default`, `examples`, and `format`.
  `format` is an annotation, as in JSON Schema 2020-12 without the format-assertion vocabulary.
- `$defs`, and `$ref` to a JSON pointer inside the same schema, such as `#/$defs/task`.
- `type`, as one name or a list, over `object`, `array`, `string`, `integer`, `number`, `boolean`, and `null`; a boolean is never a number, and a float with no fraction counts as an integer.
- `enum` and `const`.
- `properties`, `required`, and `additionalProperties` as a boolean or schema.
- `items` as one schema, and `uniqueItems`.
- `minLength`, `maxLength`, and `pattern`, using Python `re.search`.
- `minimum` and `maximum`.
- `oneOf`.

## Locked File Writes

`locked_file`, the third package in `skills/_lib/`, is the read-modify-write discipline every tool that edits a shared YAML file uses, so concurrent agents never lose each other's updates.

- `locked(path)` holds an exclusive lock from before the caller reads the file until after it writes it, and yields the resolved path.
- The lock is a sidecar, the resolved path with `.lock` appended, so two names for one file through a symbolic link share one lock.
- With POSIX `flock`, the system releases the lock when its holder dies.
- Without `flock`, as on Windows, the lock is the sidecar created exclusively, holding a token unique to its writer; a sidecar older than the stale timeout, 60 seconds by default, is taken as left by a dead writer and removed.
- A writer removes the sidecar on release only while it still holds the writer's own token, so it never removes a lock another writer took over.
- A waiter removes a stale sidecar only while it holds a `.lock.break` file it created exclusively, and checks staleness again once it holds it, so two waiters never both break one lock and a fresh lock is never removed; a breaker older than the stale timeout is taken as left by a dead waiter and removed.
- The fallback does not refresh the sidecar while the lock is held, so a holder must finish within the stale timeout; one that runs longer can lose the lock to a waiter, and the two then overlap until it releases.
- A writer waits for the lock up to a timeout, 30 seconds by default, then fails with `LockTimeout` and changes nothing.
- Once the lock is held, temporary files a dead writer left beside the target are removed.
- `write_text_atomic(path, text, mode=None)` writes a temporary file beside the target, syncs it to disk, gives it `mode` when given and otherwise the target's permissions, renames it over the target, then syncs the directory, so a crash leaves either the old file or the new one.
- Readers take no lock; they read whichever whole file the last rename left.

`todos.py` holds the lock for every command except `list` and `show`, including the existence check in `init`.

## Tool Header

Traces To: R-FLEET-257

`yaml_lite.Tool(skill, script)` names the skill and script an agent uses to change a file.
Its comment is `# AI Agents: DO NOT edit this file directly unless explicitly directed. Use <skill> skill's <script>.`

- `dumps_stamped(data, tool)`, `stamp(text, tool)`, `dump(data, path, tool)`, and `dump_checked(data, path, tool)` put the comment on the first line of the text they write; `dump_checked` also puts it in the last good copy.
- Text whose leading comments, before the first content line, already hold a line that starts with the fixed part of the comment, `# AI Agents: DO NOT edit this file directly unless explicitly directed.`, is left as it is, even when that line names another tool, so a file never carries two copies.
- The comment goes before any `---` line and takes the file's line end, LF or CRLF.
- Every other comment, blank line, key, and value of the text is kept.
- Every tool builds the text of a YAML file it writes with `stamp`, `dumps_stamped`, `dump`, or `dump_checked`, passing the tool named for that file kind; the tool named is the one an agent should use to change the file, which for a board the fleet tools update is the task board tool.
- The output an agent reads on standard output carries no comment; only files do.
- A YAML file that people write by hand as configuration and no tool rewrites is not stamped.

- **File:** Task board (`todos.yaml`), including the fleet's evidence and lane entries
  - tool named: `todos.py` of `task-management`
- **File:** The task tool's configuration file
  - tool named: `todos.py` of `task-management`
- **File:** The fleet event log (`event_log.yaml`)
  - tool named: `event_log.py` of `agent-fleet`
- **File:** Decision log
  - tool named: `decision_log.py` of `decision-log`
- **File:** Work log day files and the root time zone file
  - tool named: `work_log.py` of `work-log`
- **File:** The time zone code table
  - tool named: `refresh_timezone_codes.py` of `work-log`
- **File:** `fleet-config.yaml`, temporary agent seats, and the rename record
  - tool named: `fleet_agents.py` of `agent-fleet`
- **File:** Backend registry and backend seat record
  - tool named: `fleet_backends.py` of `agent-fleet`
- **File:** Budget records, budget watch state, and `pace.yaml`
  - tool named: `fleet_budget.py` of `agent-fleet`
- **File:** Policy and the hang watch list
  - tool named: `fleet_monitor_policy.py` of `agent-fleet`
- **File:** `state.yaml` and the wake log
  - tool named: `fleet_monitor.py` of `agent-fleet`
- **File:** The `--result` file of the repository hygiene check
  - tool named: `repo_hygiene.py` of `agent-fleet`

## Traceability

The packages implement this part of the agent fleet specification and requirement.

- [Shared Libraries](agent-fleet.md#shared-libraries)
- [R-FLEET-023: Implementation Quality Standards](agent-fleet-requirements.md#r-fleet-023-implementation-quality-standards)
- [R-FLEET-257: Tool-Written YAML Files Warn Agents off Hand Edits](yaml-lite-requirements.md#r-fleet-257-tool-written-yaml-files-warn-agents-off-hand-edits)

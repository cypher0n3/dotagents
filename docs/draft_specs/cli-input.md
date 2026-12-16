# Command Input From YAML

## Overview

This draft lets every tool in [Tolerant Agent CLIs](../specs/cli-tolerance.md) take its subcommands and options from a YAML or JSON document, given as a file or piped on standard input, so an agent can pass many options, or several operations, without one long command line.
Nothing in it is implemented.
It is built once in the shared helper `skills/_lib/cli_tolerance/`, so every tool in that specification's scope gets it, and a tool adds no input logic of its own.

## Giving Input

- `--input FILE` reads the document from a file.
- `--input -` reads it from standard input and waits for it.
- With no `--input`, a document piped on standard input is read as if `--input -` were given, under [Reading Standard Input](#reading-standard-input).

JSON is accepted as YAML, so a `.json` file needs no other option.
`--input` is a root option of every tool in scope, and no tool uses it for anything else.

## Document Shape

The document is a mapping whose keys are subcommands, each holding that subcommand's options:

```yaml
add:
  title: Fix the build
  assignee-kind: agent
  tags: [ci, urgent]
answer:
  id: D-12
  choice: b
```

- An option key is the option's long name without the leading dashes, and an underscore is read as a hyphen.
- A positional argument is given by its name in the tool's usage text.
- A list value becomes the option repeated once per item, and `true` on a switch that takes no value sets it.
- A nested subcommand nests: `entry: {set: {...}}` runs `fleet_agents.py entry set`.
- The same subcommand more than once is written as a list of one-key mappings, such as `- add: {...}` followed by `- add: {...}`, because a mapping cannot repeat a key.
- A subcommand given on the command line takes a document of that subcommand's options alone, such as `todos.py add --input task.yaml`.
- A tool with no subcommands takes a document of options alone.

Options given on the command line override the same key in every operation of the document, following the order flag, then environment, then document.

## Running a Batch

Every operation is parsed and validated before any runs.
When any operation is invalid, nothing runs, and the tool reports every problem it found, not only the first, each naming the operation by its position and subcommand, the key, and what is wrong.
Problems include an unknown subcommand or key, a value of the wrong type, a missing required option, a document that does not parse, and a top-level value that is neither a mapping nor a list of mappings.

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

## Reading Standard Input

Standard input is read without `--input` only when it is a pipe or a redirected file, never a terminal.
When no data arrives within the wait, the tool goes on with its command-line options alone and writes `Note: no input arrived on stdin in <n>s; using the command line only`.
The wait defaults to 2 seconds.
It is set by `stdin_wait_seconds` in the optional file `${XDG_CONFIG_HOME:-~/.config}/dotagents/cli.yaml`, laid out by [One Configuration Folder](config-paths.md), which the environment variable `DOTAGENTS_CLI_STDIN_WAIT_SECONDS` overrides.
`--input -` waits for the whole stream with no limit.

A tool that already reads a message from standard input, which today is `herdr_send.py`, keeps doing so:
piped input is read as a document only when it is a mapping whose keys are all known for the command and include `msg`.
Anything else, such as plain text, a list, text that does not parse, or a mapping without `msg`, is the message, and the tool writes `Note: read stdin as the message`.
Every other tool reports piped input that is not a valid document as a usage error.

## Out of Scope

- Undoing finished operations when a later one fails: these tools send messages and start agents, which cannot be undone safely.
- Continuing after a failure; a later `continue_on_error` key can add it.
- Tools outside the scope of [Tolerant Agent CLIs](../specs/cli-tolerance.md).

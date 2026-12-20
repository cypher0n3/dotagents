# Command Input Requirements

## Overview

These requirements let every tool in the scope of the [Tolerant CLI Requirements](agent-fleet-requirements.md#tolerant-cli-requirements) take its subcommands and options from a YAML or JSON document, so an agent can pass many options, or several operations, without one long command line.
The [Command Input](cli-tolerance.md#command-input) section of the Tolerant CLI specification describes how each requirement is met.

## Requirements

Each requirement below carries the next free `R-FLEET` number, continuing the [Agent Fleet Coordination Requirements](agent-fleet-requirements.md).

### R-FLEET-151: Input From a Document

A tool SHALL read a document of subcommands and options from the file that `--input FILE` names, from standard input for `--input -`, and from piped standard input without `--input` as R-FLEET-156 limits.
A tool with subcommands, or with no positional arguments, SHALL also read the document from a file named as its first positional argument when that argument is not a subcommand name and names an existing file, and a first positional that names a missing file SHALL get the tool's normal error.
A tool with no subcommands whose first positional is data SHALL keep it as data.
Standard input SHALL hold the document as YAML or JSON, or, as exactly one line naming an existing file, the path of the document.
A tool SHALL accept JSON wherever it accepts a YAML document.
`--input` SHALL be a root option of every tool in scope, listed in its `--help`, and no tool SHALL use it for anything else.
Command input SHALL be built once in the shared helper of [R-FLEET-084](agent-fleet-requirements.md#r-fleet-084-one-shared-helper), and no tool SHALL add input logic of its own.
A tool that already reads a message from standard input SHALL keep doing so through the helper, and piped input with no message switch given SHALL be read as a document only when it is a mapping whose keys are all known for the command and one of them names the message, by any spelling the tool accepts; anything else SHALL be the message, with a `Note:` line.

Rationale: A long command line is where an agent's slips happen, and one shared reader keeps every tool's input identical.

### R-FLEET-152: Document Shape

The document SHALL be a mapping whose keys are subcommands, each holding that subcommand's options, or a list of such mappings so that a subcommand can repeat.
An option key SHALL be any long spelling the tool accepts for the option, a synonym included, without the leading dashes and with an underscore read as a hyphen, and a positional argument SHALL be given by its name in the tool's usage text.
A list value SHALL become the option repeated once per item, `true` on a switch that takes no value SHALL set it, and a nested subcommand SHALL nest.
An option that its tool declares as taking a mapping SHALL take a mapping, or a list of them, and pass each to the tool unchanged.
A subcommand given on the command line SHALL take a document of that subcommand's options alone, and a tool with no subcommands SHALL take a document of options alone.
Options given on the command line SHALL override the same key in every operation of the document.
The most specific source SHALL win, in the fixed order runtime flag, then the document given for this call, then environment variable, then configuration file, then built-in default.

### R-FLEET-153: The Whole Batch is Validated First

Every operation SHALL be parsed and validated before any runs.
When any operation is invalid, nothing SHALL run, and the tool SHALL report every problem it found, not only the first, each naming the operation by its position and subcommand, the key, and what is wrong.
Problems SHALL include an unknown subcommand or key, a value of the wrong type, a missing required option, a document that does not parse, and a top-level value that is neither a mapping nor a list of mappings.

Rationale: A batch that stops on a typo after half its operations ran leaves the agent to work out what happened.

### R-FLEET-154: A Batch Runs in Order and Stops at the First Failure

The operations SHALL run in document order, and when one fails the rest SHALL be skipped.
A finished operation SHALL NOT be undone when a later one fails.

Rationale: These tools send messages and start agents, which cannot be undone safely.

### R-FLEET-155: One Result per Batch

The tool SHALL print one YAML result for the batch, with one entry per operation in order and a `status` of `done`, `failed`, or `skipped`.
A failed operation SHALL carry `reason`, taken from the tool's own error, or `unknown` with the exit code when the tool cannot determine it.
Each operation's own output SHALL be kept under its entry as `output`.
The exit code SHALL be `0` when every operation is done, and otherwise the code of the failed operation.

### R-FLEET-156: Piped Input is Read Only From a Pipe or a File

Standard input SHALL be read without `--input` only when the command line names no subcommand, no positional argument, and no document path, as decided from the command line before standard input is touched.
When an operation is named, standard input SHALL be read only for `--input -`.
Standard input SHALL be read without `--input` only when it is a pipe or a redirected file, never a terminal.
When no data arrives within the wait, the tool SHALL go on with its command-line options alone and SHALL NOT write a note about it.
A pipe that ends with nothing written SHALL be no input at once, without the wait.
The wait SHALL default to 2 seconds, SHALL be set by `stdin_wait_seconds` in the optional file `${XDG_CONFIG_HOME:-~/.config}/dotagents/cli.yaml`, and SHALL be overridden by the environment variable `DOTAGENTS_CLI_STDIN_WAIT_SECONDS`.
`--input -` SHALL wait for the whole stream with no limit.
A tool SHALL report piped input that is not a valid document as a usage error.

Rationale: A tool that waited on a terminal, or forever on a pipe that never writes, would hang an agent, and a tool that read standard input inside a shell loop would eat the loop's input.

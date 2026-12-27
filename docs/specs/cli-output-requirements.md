# Agent-Friendly Output Requirements

## Overview

These requirements keep a tool's output short enough that an agent reads all of it, instead of piping it through `head` or `tail` and losing part of it.
They apply to each tool that [Agent-Friendly Output](cli-tolerance.md#agent-friendly-output) lists as adopting the shared output helper, which lives in the shared helper of [R-FLEET-084](agent-fleet-requirements.md#r-fleet-084-one-shared-helper).

## Requirements

Each requirement below carries the next free `R-FLEET` number, continuing the [Agent Fleet Coordination Requirements](agent-fleet-requirements.md).

### R-FLEET-178: Lists Are Short by Default

A tool SHALL show at most 20 items of a list by default, and SHALL end a list it cut with a line that gives the number of items left out and says to rerun with `--all`.

### R-FLEET-179: Everything on Request

A tool SHALL accept `--all` and its synonym `--full`, and with either SHALL show every item of every list.

### R-FLEET-180: Problems First and Fine Items Counted

A tool that reports problems SHALL list every problem, before any other item, and SHALL NOT cut a problem from its output.
By default it SHALL replace the items that are fine with a count per status, and with `--all` it SHALL list them after the problems.

Rationale: An agent acts on the problems; the fine items matter only as a number until it asks for them.

### R-FLEET-181: Summary Line Last

A tool SHALL end its standard output with one line that starts `Summary:` and states the result.

Rationale: The last line is the one an agent sees even when it reads only the end of the output.

### R-FLEET-182: Large Output is Saved to a File

When a tool's output is longer than 200 lines, the tool SHALL save the whole output to a new file in a private per-user folder under the system temp directory, and SHALL print only the file's path, the number of lines saved, and the summary line.
The per-user folder SHALL have mode `0700`, and a tool SHALL NOT use a folder that is a symlink, that is not a folder, or that another user owns, and SHALL print the whole output with a note on standard error instead.
Each save SHALL delete the files the tool saved there more than 30 days ago, or `AGENT_TOOL_OUTPUT_DAYS` days ago, and a failure to delete SHALL be a note on standard error and SHALL NOT fail the tool or lose its output.

Rationale: A shared temp directory is writable by every user, and saved files would otherwise pile up.

### R-FLEET-183: Notes on Standard Error and No Terminal Decoration

A tool SHALL write each note on standard error, and SHALL NOT write a banner, colour codes, or progress output to a stream that is not a terminal.

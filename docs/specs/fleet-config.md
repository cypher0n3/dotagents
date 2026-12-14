# Fleet Configuration and Agent File Layout

## Overview

This specification defines the fleet configuration file `fleet-config.yaml` and the configurable file layout it holds, shared by the `agent-fleet` and `decision-log` skills and the fleet-monitor tooling.
It moved out of [Agent Fleet Coordination](agent-fleet.md#fleet-configuration-and-agent-file-layout) to keep that document within the line limit.
The requirements stay in [Agent Fleet Coordination Requirements](agent-fleet-requirements.md).

Traces To: R-FLEET-003, R-FLEET-004, R-FLEET-006, R-FLEET-067 through R-FLEET-076

## Purpose

`fleet-config.yaml` holds every setting that places files and defines kinds.
It replaces the former `agent_files/agent-kinds.yaml` override.
The built-in agent kinds stay in `skills/agent-fleet/references/agent-kinds.yaml`.

## Configuration Schema

The file is a YAML mapping.
Every key is optional, and the block shows each default, which reproduces the layout from before the file existed:

```yaml
root: agent_files
layout:
  agents_file: "{root}/{Name}/AGENTS.md"
  inbox: "{root}/_inbox/{name}/"
kinds: {}
```

- `root`: the agent root directory, relative to the work root.
- `layout.agents_file`: the path template of an agent's `AGENTS.md`, relative to the work root.
- `layout.inbox`: the path template of an agent's inbox directory, relative to the work root.
- `kinds`: the agent-kinds map, in the form the former override's `agent_kinds` section had, merged key by key over the built-in kinds.

An unknown top-level key or an unknown `layout` key is a configuration error.
The schema `skills/agent-fleet/references/agent-kinds.schema.json` keeps validating the merged `kinds` map.

For example, `agents/{Name}/AGENTS.md` with the default inbox `agent_files/_inbox/{name}/` moves agent homes to `agents/` and keeps inboxes under `agent_files/`.

## Placeholders

A template accepts a closed set of placeholders:

- `{Name}`: the agent name exactly as written in the configuration, case-sensitive, such as `FleetLead`.
- `{name}`: the lowercase form of the name.
- `{root}`: the value of `root`.

Validation errors:

- Any other braced token is a configuration error that names the template and the token.
- An absolute path, or a path with a `..` component that escapes the work root, in `root` or in a template is a configuration error that names the key (`root`, `layout.agents_file`, or `layout.inbox`).
- `layout.agents_file` must hold exactly one name placeholder, filling a whole path component of the directory part, so the agent home identifies the agent.

The final component of `layout.agents_file` is the file name, normally `AGENTS.md`.
The inbox keeps a fixed `read/` subfolder of the resolved inbox directory, which the template cannot change.

## Resolving Paths

To resolve a path for an agent name:

1. Expand the placeholders of the template, substituting `{root}` first.
2. Join the result to the work root.
3. Walk the joined path one component at a time, matching each component case-insensitively against the existing directory entries and using the entry as found.
4. When no entry matches a component, keep that component and the rest as expanded, because the path may not exist yet.
5. When more than one entry matches a component, because two folders differ only in case, stop with a hard error that names both.

The home directory is the directory part of the resolved agents file path.

## Inferring the Agent From the Working Directory

Kickoff infers the agent as an ordered decision:

1. When `--as <name>` is given, use it, in any case, and resolve the home and inbox for that name by Resolving Paths.
2. Otherwise split the directory part of `layout.agents_file` into components.
3. Match those components in reverse, case-insensitively, against the path of cwd relative to the work root, trying cwd and then each ancestor up to the work root.
4. At the first match, the directory at the name placeholder is the agent name, as found on disk.
5. When nothing matches, fail with `Error: cannot infer agent name from cwd; pass --as <name>`.

A match at an ancestor, such as a subdirectory of an agent home, identifies the same agent.
The match is anchored at the work root, so the template components must make up the whole relative path of the directory tried, and a name that starts with an underscore is no agent.
A cwd under `repos/<name>/` matches no agent home, so a caller there passes `--as`.

## Agent Discovery

The audit replaces the name placeholder in the directory part of `layout.agents_file` with a single-component wildcard and globs the result under the work root, case-insensitively.
Each matched directory is an agent, named by the component at the placeholder as found.
Names that start with an underscore are skipped.
Two matches that differ only in case are the hard error of Resolving Paths.

## Discovery and Precedence

The project configuration is found by this ordered walk from cwd:

1. In each directory from cwd upward, look for `<dir>/fleet-config.yaml`, then `<dir>/agent_files/fleet-config.yaml`, then the legacy file at the same two places.
2. The first directory with any of these becomes the work root, and the file found there is the project configuration.
3. When no directory has one, the work root is the nearest directory holding the root directory, `agent_files` unless the user-wide file sets another.

The walk does not treat a directory named `agent_files` as a candidate work root, so running from inside `agent_files/` finds the parent.

`AGENT_WORK_ROOT`, when set, names the work root, and the project configuration is looked up in it by the same two places.
The `--config <path>` flag and then the `AGENT_FLEET_CONFIG` environment variable name the project configuration file directly and skip the walk for it.
When either is set and `AGENT_WORK_ROOT` is not, the work root is still found by the walk, and only when the walk finds none is the work root taken from the named file by the same two places: a file at `<W>/fleet-config.yaml` or `<W>/<root>/fleet-config.yaml` gives the work root `W`, never the root directory itself.

The user-wide file is `${XDG_CONFIG_HOME:-~/.config}/agent-fleet/fleet-config.yaml`.
It is a base layer, and the project configuration merges over it key by key: `root`, `layout.agents_file`, `layout.inbox`, and each entry of `kinds` by its kind name.
A key the project file leaves out takes the user-wide value, and a key neither sets takes the built-in default.
The precedence, highest first, is the flag, the environment variable, the project file, the user-wide file, and the built-in defaults.
The user-wide file alone activates a layout in a work root that has no project file.
A named file that does not exist, or a configuration that fails validation, is an `Error:` line and a nonzero exit.

## Legacy Kinds File

A work root with no `fleet-config.yaml` may hold the legacy `agent-kinds.yaml`, in the same two places.
Its `agent_kinds` map is read as `kinds`, with `root` and `layout` at their other layers' values.
Kickoff prints a visible deprecation warning for each use, as a `warnings` top-level key of its YAML.
A work root that holds both files is a hard error that names both.
A later, separate change removes the fallback.

## Unchanged Paths

- The board path stays the fleet policy's `work.todos`, which wins when set, and the layout has no board key.
  When unset, it defaults to `{root}/_todos/todos.yaml` under the work root, which is `agent_files/_todos/todos.yaml` with the default `root`.
- An explicit lead inbox in a fleet-monitor policy stays an absolute path, and the layout does not change it.

## Shared Reader

The reader lives in a shared library under `skills/_lib/`, as `fleet_config`, so the `agent-fleet` and `decision-log` skills resolve the layout the same way and neither imports the other.
It takes the flag value, the environment, cwd, and the work root, and returns the work root, the effective `root`, `layout.agents_file`, `layout.inbox`, and `kinds`, plus any deprecation warnings.
`decision-log` reads only `root` and the layout, and ignores `kinds` and the legacy kinds file, which carries neither.

## Consumers

These paths follow the configured layout:

- The decision log's default file is `{root}/lead/decisions.yaml` under the work root, found by Discovery and Precedence including the user-wide file.
  `--file` and `DECISION_LOG_FILE` still win, and `AGENT_WORK_ROOT` must hold the configured root directory.
  See [Decision Log](decision-log.md#storage).
- The decision log's `recorded_by.agent` is the agent whose home, by the agents file template, holds the current directory, excluding names that start with an underscore.
- A new lead's derived default inbox in the fleet-monitor policy is the `layout.inbox` template resolved for the lead's name and `work_area`, which is a work root, so the layout is read from it.
  Renaming the lead moves an inbox still at the derived default to the newly resolved path.
- The raw-herdr audit, kickoff identity, the inbox section, and the report path use the resolution above.

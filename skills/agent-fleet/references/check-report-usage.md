# Check Report Usage

## Overview

Use the `check_report` library so a lint, check, or test script runs every check, keeps going after a failure, and prints every error at the end with one summary line.
The library is `skills/_lib/check_report/`, standard library only.
The rule it follows is Reporting Every Error in [Meta Repositories](../../../docs/draft_specs/meta-repos.md#reporting-every-error).

## Summary Line

The last line of output is always:

```text
Summary: <errors> errors in <checks> checks; <lines> error lines above
```

- `<errors>` is the number of errors collected.
- `<checks>` is the number of distinct checks that reported an error.
- `<lines>` is the number of lines printed for errors, directly above the summary.
- The words are always plural, and a clean run prints `Summary: 0 errors in 0 checks; 0 error lines above`.

## Exit Status

- `0`: no error.
- `1`: at least one error.
- `2`: the command-line form was called wrongly.

## Reading the Tail

Run `tail -n <lines + 1>` on the output, taking `<lines>` from the summary line, to see every error and the summary and nothing else.
Warnings print before the errors and are not in the count.
An error starts with `error: [<check>] <first line>`, and each further line of the same error is indented by two spaces.
A check run on a child worktree has its path and branch in its name, for example `[lint app_worktrees/builder2-u12 (feat/u12)]`.

## Library

```python
check_report = importlib.import_module("check_report")
collector = check_report.Collector()
collector.error("docs/a.md:3: bad heading", check="lint-md")
collector.warning("slow host")
raise SystemExit(collector.finish())
```

- `error(message, check="")`: record one error; every non-empty line of a multi-line message counts as an error line.
- `warning(message)`: record a warning.
- `error_lines`: the count of error lines so far.
- `finish(out=None)`: print the warnings, each error once, and the summary, and return the exit status.
- `run_command(collector, name, command, cwd=None, timeout=600)`: run one command without a shell, with no input and a time limit, and record a failure with its output lines.
  A command that runs past its limit is recorded as `<cmd> timed out after Ns` with its partial output, and the run goes on.
- `run_check(collector, name, function, *args)`: call a Python check and return its error messages; any exception it raises is recorded as `check raised <Type>: <message> (<file>:<line>)` and the run goes on; only an interrupt or an exit request stops the run.

Skills reach the library by putting `skills/_lib` on the import path, as the other shared libraries do.

## Command Line

```text
python3 -m check_report run -- "just lint-md" "just test"
python3 -m check_report run --file checks.yaml
```

Run it from `skills/_lib`, or with that folder on `PYTHONPATH`.
The file is a YAML list read with `yaml_lite`, or a JSON list, of entries with a `name`, a `command`, and an optional `timeout` in seconds.
`--timeout SECONDS` sets the limit for every command without its own `timeout`, and the default is 600.
The command line is read with `cli_tolerance`, so `--file=checks.yaml` and the other forgiving forms work.
Use this form for a third-party tool that cannot use the library; its output becomes the error lines of its check.

## Template Script

`skills/agent-fleet/scripts/meta_check_template.py` is a check script for a meta repository.
Copy it into the meta repository, for example as `scripts/check.py`, and fill it in:

- Set `LAYOUT` to the repository's `meta.worktree_layout`, `child-worktrees-in-meta` or `siblings`.
- Add Python checks to `CHECKS`, each a function that takes a root folder and returns its error messages; the template runs each through `run_check`, so one that raises does not end the run.
  The example `no_conflict_markers` shows the form.
- Add command checks to `COMMANDS`, each run with the root as its working directory.

The script runs each check on the meta checkout, on each child's main checkout, and on each of that child's worktrees in the folder the layout allows.
It reads the children from `.gitmodules`.
The `files()` helper skips `.git`, `*_worktrees/` folders, and nested checkouts, so a worktree is never checked as part of another root.
A worktree in any other place is not checked; the hygiene check flags it.
The library path is `~/.agents/skills/_lib`, or the folder named by `DOTAGENTS_SKILLS_LIB`.

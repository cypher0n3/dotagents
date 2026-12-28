---
name: just-ci
description: "Runs relevant tests and quick lint checks while working, and the full gate, such as `just ci`, before merge. Use this skill when changing code in any repository."
user-invocable: true
---
# Just CI

## While Working

Run the tests for the code you touched and any failing test, plus the linters and formatters for the files you changed.
Use the linter's autofix where it follows the repo's config (e.g. `markdownlint-cli2 --fix <path>`) before fixing findings by hand.
Prefer the project's own recipes, then the commands its CI runs.
Leave full suites, slow end-to-end or integration runs, and the full gate for merge unless the task asks for them.
Report which checks you ran and their results.

## Before Merge

Review and fix the change first; the full gate is the last check before merge, and one passing run covers a batch landing together.
Run the full gate where the repository's agent rules or the user say: hosted CI on the pull request, or locally before the push.
With neither stated, use hosted CI when the repository has it, watching its checks until they finish; otherwise run it locally.
The full gate is the first the repository has of `just ci`, its `make` equivalent, or the checks its CI configuration or contributing guide runs; say which you used.
With none, run the full test suite and configured linters, and report that there is no single gate rather than inventing one.
Run it as its own shell call and read its exit status; do not pipe it into `tail`, `head`, or `grep`, or chain it into a commit.
Fix every issue it reports, whatever caused it.

## Not Allowed

- Do NOT suppress linters.
- Do NOT modify configs, justfiles, or their `make` and CI equivalents.
- Do NOT revert uncommitted changes.

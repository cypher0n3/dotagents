---
name: python-developer
description: Applies modern Python practice, with separate rules for automation and agent tooling and for user applications. Use this skill when writing or changing Python code.
---

# Python Developer

## Choose the Kind First

- Automation and agent tooling: CI scripts, skill and agent scripts, and repository helpers, judged by purpose; an application an agent runs or installs is still a user application.
- User applications: programs people install and run as products, such as services, CLIs, and desktop or web apps.
- When a file serves both, apply the automation rules.

## Shared Rules

- Target the oldest Python the repository supports (3.11 or later), and use its features: `match`, `tomllib`, `pathlib`, `dataclasses`, and full type hints on every function.
- Run subprocesses with argument lists, never `shell=True`: use `subprocess.run(args, check=True, timeout=...)` for a one-shot command, and with `Popen`, check the return code and enforce a deadline yourself.
- Read and write text with an explicit `encoding="utf-8"`.
- Raise specific exceptions, never a bare `except:`; catch only what you handle.
- Keep secrets out of arguments, logs, and exceptions.

## Automation and Agent Tooling

- Standard library only, with no install step; the script works from any working directory and finds its own files relative to `Path(__file__).resolve().parent`.
- Small files with one job each, a `main()` that returns an exit code, and `argparse` for switches.
- Offline unit tests beside each script, with full line and branch coverage.
- Lint with the repository's own tools, and never add a suppression.

## User Applications

- Build a production user application in a language better suited to it (see the languages in `engineering-principles`); use Python only for portability, scripting, tooling, demos, and prototypes.
- Manage the project with `uv` and `pyproject.toml`, in a `src/` layout, and keep dependencies current with each update.
- Lint and format with `ruff`, and type-check strictly with `mypy` or `pyright`.
- Test with `pytest`, and follow `python-test-automation` for functional and end-to-end tests.
- Keep configuration, data, and state in XDG paths, and log with the `logging` module, not `print`.

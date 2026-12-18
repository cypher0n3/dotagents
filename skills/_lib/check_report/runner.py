"""Run commands without stopping at the first failure, and the check_report command line.

    python3 -m check_report run -- "just lint-md" "just test"
    python3 -m check_report run --file checks.yaml --timeout 300

The file is a YAML list read with yaml_lite, or a JSON list, of mappings with `name` and `command` values and an
optional `timeout` in seconds.
Each command has a time limit, 600 seconds by default, set by `--timeout` or per check, and no input.
The command line is read with cli_tolerance, so `--file=x` and the other forgiving forms work.
"""

from __future__ import annotations

import argparse
import importlib
import json
import shlex
import subprocess
import sys
import traceback
from collections.abc import Callable
from typing import Any

from .collector import Collector

# Sibling top-level packages in skills/_lib, which every caller puts on sys.path.
yaml_lite = importlib.import_module("yaml_lite")
cli_tolerance = importlib.import_module("cli_tolerance")


DEFAULT_TIMEOUT = 600.0


def _text(value: str | bytes | None) -> str:
    """Return output as text; a timeout can hand back bytes."""
    return value.decode("utf-8", errors="replace") if isinstance(value, bytes) else value or ""


def run_command(collector: Collector, name: str, command: str, cwd: str | None = None,
                timeout: float = DEFAULT_TIMEOUT) -> None:
    """Run one command without a shell, in cwd, with no input and a time limit; record a failure and keep going."""
    try:
        argv = shlex.split(command)
    except ValueError as exc:
        collector.error(f"cannot parse `{command}`: {exc}", check=name)
        return
    try:
        done = subprocess.run(argv, capture_output=True, text=True, encoding="utf-8", errors="replace", check=False,
                              cwd=cwd, stdin=subprocess.DEVNULL, timeout=timeout)
    except subprocess.TimeoutExpired as exc:
        output = (_text(exc.stdout) + _text(exc.stderr)).splitlines()
        collector.error("\n".join([f"`{command}` timed out after {timeout:g}s", *output]), check=name)
        return
    except OSError as exc:
        collector.error(f"cannot run `{command}`: {exc}", check=name)
        return
    if done.returncode:
        output = (done.stdout + done.stderr).splitlines()
        collector.error("\n".join([f"`{command}` exited {done.returncode}", *output]), check=name)


def run_check(collector: Collector, name: str, function: Callable[..., list[str]], *args: Any) -> list[str]:
    """Call a Python check, which may be a generator, and return its error messages.

    An exception it raises is recorded and the run goes on.
    """
    try:
        return list(function(*args))
    # A check is user code and may raise anything; catching every Exception keeps the run going so every error
    # is reported. KeyboardInterrupt and SystemExit are not Exceptions and still stop the run.
    except Exception as exc:  # pylint: disable=broad-exception-caught  # owner-approved 2026-12-17
        where = traceback.extract_tb(exc.__traceback__)[-1]
        collector.error(f"check raised {type(exc).__name__}: {exc} ({where.filename}:{where.lineno})", check=name)
        return []


def _timeout(value: object) -> float | None:
    """Return a per-check time limit in seconds, or None when the entry sets none."""
    if value is None:
        return None
    if isinstance(value, bool) or not isinstance(value, (int, float)) or value <= 0:
        raise ValueError("`timeout` must be a number of seconds above 0")
    return float(value)


def parse_checks(text: str) -> list[tuple[str, str, float | None]]:
    """Read a list of `name`/`command`/`timeout` mappings, as YAML through yaml_lite or, from `[`, as JSON."""
    try:
        data = json.loads(text) if text.lstrip().startswith("[") else yaml_lite.loads(text)
    except (json.JSONDecodeError, yaml_lite.YamlLiteError) as exc:
        raise ValueError(f"cannot read the checks file: {exc}") from exc
    if not isinstance(data, list):
        raise ValueError("the checks file must be a list")
    result = []
    for item in data:
        if not isinstance(item, dict) or "command" not in item:
            raise ValueError("each check needs a `command`")
        result.append((str(item.get("name", item["command"])), str(item["command"]), _timeout(item.get("timeout"))))
    return result


def _positive(text: str) -> float:
    value = float(text)
    if value <= 0:
        raise argparse.ArgumentTypeError("must be above 0")
    return value


def build_parser() -> Any:
    """Build the tolerant command line."""
    parser = cli_tolerance.TolerantParser(prog="check_report")
    run = parser.add_subparsers(dest="command", required=True).add_parser("run")
    run.add_argument("--file", help="a YAML or JSON list of checks")
    run.add_argument("--timeout", type=_positive, default=DEFAULT_TIMEOUT, help="seconds a command may run")
    run.add_argument("commands", nargs="*", help="command lines, after --")
    return parser


def main(argv: list[str]) -> int:
    """The command line; returns the exit status (0 or 1 as finish() says, 2 for a usage error)."""
    parser = build_parser()
    try:
        args = cli_tolerance.parse(parser, argv)
    except SystemExit as exc:
        return exc.code if isinstance(exc.code, int) else 2
    try:
        if bool(args.file) == bool(args.commands):
            raise ValueError("give --file FILE, or -- followed by commands, not both")
        if args.file:
            with open(args.file, encoding="utf-8") as handle:
                checks = parse_checks(handle.read())
        else:
            checks = [(command, command, None) for command in args.commands]
    except (OSError, ValueError) as exc:
        print(f"usage error: {exc}", file=sys.stderr)
        return 2
    collector = Collector()
    for name, command, limit in checks:
        run_command(collector, name, command, timeout=limit or args.timeout)
    return collector.finish()

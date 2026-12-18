#!/usr/bin/env python3
"""Meta repository tools: inventory, hygiene, wt-add, evidence, landing, pin, and check (docs/specs/meta-repos.md)."""

from __future__ import annotations

import importlib
import os
import sys
from datetime import datetime, timezone
from pathlib import Path

# The library sits beside this script, which Python puts first on sys.path.
herdr = importlib.import_module("agent_fleet_lib.herdr")
meta_cli = importlib.import_module("agent_fleet_lib.meta_cli")
meta_repo = importlib.import_module("agent_fleet_lib.meta_repo")


def main(argv: list[str]) -> int:
    """Run one subcommand with process dependencies."""
    return meta_cli.main(argv, meta_cli.Io(
        env=os.environ, cwd=Path.cwd(), git_run=meta_repo.default_run, herdr_run=herdr.subprocess_runner,
        now=lambda: datetime.now(timezone.utc), out=sys.stdout, err=sys.stderr))


if __name__ == "__main__":
    sys.exit(meta_cli.cli_tolerance.run_with_input(main, sys.argv[1:]))

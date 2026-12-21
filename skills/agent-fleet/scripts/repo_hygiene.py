#!/usr/bin/env python3
"""Print branch and worktree counts per declared repository against caps, read-only."""

from __future__ import annotations

import importlib
import os
import sys
from pathlib import Path

# The library sits beside this script, which Python puts first on sys.path.
cli_tolerance = importlib.import_module("agent_fleet_lib").cli_tolerance
hygiene = importlib.import_module("agent_fleet_lib.hygiene")
repo_hygiene = importlib.import_module("agent_fleet_lib.repo_hygiene")

if __name__ == "__main__":
    sys.exit(cli_tolerance.run_with_input(lambda argv: repo_hygiene.main(
        argv, env=os.environ, cwd=Path.cwd(), git=hygiene.git_runner, out=sys.stdout, err=sys.stderr), sys.argv[1:]))

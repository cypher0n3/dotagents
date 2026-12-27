#!/usr/bin/env python3
"""Search the decision logs, work logs, task boards, and inboxes of a fleet together."""

from __future__ import annotations

import importlib
import os
import sys
from pathlib import Path

# The library sits beside this script, which Python puts first on sys.path.
cli_tolerance = importlib.import_module("agent_fleet_lib").cli_tolerance
search_cli = importlib.import_module("agent_fleet_lib.search_cli")

if __name__ == "__main__":
    sys.exit(cli_tolerance.run_with_input(lambda argv: search_cli.main(argv, search_cli.Io(
        env=os.environ, cwd=Path.cwd(), out=sys.stdout, err=sys.stderr)), sys.argv[1:]))

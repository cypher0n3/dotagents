#!/usr/bin/env python3
"""Print live fleet state as YAML at the start of every task and after compaction."""

from __future__ import annotations

import importlib
import os
import sys
from datetime import datetime
from pathlib import Path

# The library sits beside this script, which Python puts first on sys.path.
cli_tolerance = importlib.import_module("agent_fleet_lib").cli_tolerance
herdr = importlib.import_module("agent_fleet_lib.herdr")
hygiene = importlib.import_module("agent_fleet_lib.hygiene")
kickoff = importlib.import_module("agent_fleet_lib.kickoff")
skills_sync = importlib.import_module("agent_fleet_lib.skills_sync")

if __name__ == "__main__":
    sys.exit(cli_tolerance.run_with_input(lambda argv: kickoff.main(argv, kickoff.Io(
        env=os.environ, cwd=Path.cwd(), herdr=herdr.Herdr(herdr.subprocess_runner), git=hygiene.git_runner,
        now=datetime.now, out=sys.stdout, err=sys.stderr, skills_checkout=skills_sync.default_checkout(),
        skills_installer=lambda checkout: skills_sync.run_install(checkout, sys.stderr))),
        sys.argv[1:]))

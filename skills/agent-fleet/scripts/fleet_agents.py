#!/usr/bin/env python3
"""Create, read, update, and delete agents entries, and launch, relaunch, and stop agents."""

from __future__ import annotations

import importlib
import os
import sys
import time
from pathlib import Path

# The library sits beside this script, which Python puts first on sys.path.
cli_tolerance = importlib.import_module("agent_fleet_lib").cli_tolerance
fleet_agents_cli = importlib.import_module("agent_fleet_lib.fleet_agents")

if __name__ == "__main__":
    sys.exit(cli_tolerance.run_with_input(lambda argv: fleet_agents_cli.main(argv, fleet_agents_cli.Io(
        env=os.environ, cwd=Path.cwd(), home=Path.home(), now=time.time,
        out=sys.stdout, err=sys.stderr)), sys.argv[1:]))

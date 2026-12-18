#!/usr/bin/env python3
"""Create, read, update, and delete backend registry entries and limits, and inspect capacity."""

from __future__ import annotations

import importlib
import os
import sys
from datetime import datetime, timezone
from pathlib import Path

# The library sits beside this script, which Python puts first on sys.path.
cli_tolerance = importlib.import_module("agent_fleet_lib").cli_tolerance
fleet_backends_cli = importlib.import_module("agent_fleet_lib.fleet_backends")

if __name__ == "__main__":
    sys.exit(cli_tolerance.run_with_input(lambda argv: fleet_backends_cli.main(argv, fleet_backends_cli.Io(
        env=os.environ, home=Path.home(), now=lambda: datetime.now(timezone.utc),
        out=sys.stdout, err=sys.stderr, cwd=Path.cwd())), sys.argv[1:]))

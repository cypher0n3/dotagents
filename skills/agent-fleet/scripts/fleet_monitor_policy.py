#!/usr/bin/env python3
"""Read and change one fleet's fleet-monitor policy and hang watch list, validating every write."""

from __future__ import annotations

import importlib
import os
import sys
from datetime import datetime, timezone
from pathlib import Path

# The library sits beside this script, which Python puts first on sys.path.
cli_tolerance = importlib.import_module("agent_fleet_lib").cli_tolerance
policy_cli = importlib.import_module("agent_fleet_lib.policy_cli")

if __name__ == "__main__":
    sys.exit(cli_tolerance.run_with_input(lambda argv: policy_cli.main(argv, policy_cli.Io(
        env=os.environ, home=Path.home(), now=lambda: datetime.now(timezone.utc), out=sys.stdout, err=sys.stderr)),
        sys.argv[1:]))

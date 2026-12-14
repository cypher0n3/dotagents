#!/usr/bin/env python3
"""Read and change one fleet's fleet-monitor policy and hang watch list, validating every write."""

from __future__ import annotations

import importlib
import os
import sys
from datetime import datetime, timezone
from pathlib import Path

# The library sits beside this script, which Python puts first on sys.path.
policy_cli = importlib.import_module("agent_fleet_lib.policy_cli")

if __name__ == "__main__":
    sys.exit(policy_cli.main(sys.argv[1:], policy_cli.Io(
        env=os.environ, home=Path.home(), now=lambda: datetime.now(timezone.utc), out=sys.stdout, err=sys.stderr)))

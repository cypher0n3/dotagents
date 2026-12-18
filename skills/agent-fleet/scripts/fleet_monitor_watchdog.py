#!/usr/bin/env python3
"""Check one fleet's fleet-monitor daemon from the platform scheduler; exit 3 when it is stale."""

from __future__ import annotations

import importlib
import os
import platform
import sys
import time
from pathlib import Path

# The library sits beside this script, which Python puts first on sys.path.
cli_tolerance = importlib.import_module("agent_fleet_lib").cli_tolerance
notify = importlib.import_module("agent_fleet_lib.notify")
sender = importlib.import_module("agent_fleet_lib.sender")
units = importlib.import_module("agent_fleet_lib.units")
watchdog = importlib.import_module("agent_fleet_lib.watchdog")

if __name__ == "__main__":
    sys.exit(cli_tolerance.run_with_input(lambda argv: watchdog.main(argv, watchdog.Io(
        env=os.environ, home=Path.home(), now=time.time, system=platform.system(), units=units.real_runner,
        proc=sender.proc_runner, notify_host=notify.real_host(os.environ), out=sys.stdout, err=sys.stderr)),
        sys.argv[1:]))

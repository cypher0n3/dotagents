#!/usr/bin/env python3
"""Run one fleet's fleet-monitor daemon; exit status 78 is a configuration-fatal stop."""

from __future__ import annotations

import importlib
import os
import sys
import time
from pathlib import Path

# The library sits beside this script, which Python puts first on sys.path.
daemon = importlib.import_module("agent_fleet_lib.daemon")
herdr = importlib.import_module("agent_fleet_lib.herdr")
fleet_monitor = importlib.import_module("agent_fleet_lib.fleet_monitor")
sender = importlib.import_module("agent_fleet_lib.sender")

if __name__ == "__main__":
    STOP = daemon.StopFlag()
    sys.exit(fleet_monitor.main(sys.argv[1:], fleet_monitor.Io(
        env=os.environ, home=Path.home(), herdr_run=herdr.subprocess_runner, proc=sender.proc_runner,
        now=time.time, sleep=STOP.wait, err=sys.stderr, stop=STOP)))

#!/usr/bin/env python3
"""Follow herdr seat changes for a bounded lease and keep the fleet's hang watch list in step."""

from __future__ import annotations

import importlib
import os
import sys
import time
from pathlib import Path

# The library sits beside this script, which Python puts first on sys.path.
herdr = importlib.import_module("agent_fleet_lib.herdr")
seat_watch = importlib.import_module("agent_fleet_lib.seat_watch")
herdr_events = importlib.import_module("agent_fleet_lib").herdr_events

if __name__ == "__main__":
    SOCKET = herdr_events.socket_path(os.environ, Path.home())
    sys.exit(seat_watch.main(sys.argv[1:], seat_watch.Io(
        env=os.environ, home=Path.home(), herdr_run=herdr.subprocess_runner, now=time.time, sleep=time.sleep,
        out=sys.stdout, err=sys.stderr, subscribe=lambda: herdr_events.subscribe(SOCKET))))

#!/usr/bin/env python3
"""Append one event to a fleet's quartermaster event log; the log's only writer."""

from __future__ import annotations

import importlib
import os
import sys
import time
from pathlib import Path

# The library sits beside this script, which Python puts first on sys.path.
cli_tolerance = importlib.import_module("agent_fleet_lib").cli_tolerance
event_log_cli = importlib.import_module("agent_fleet_lib.event_log_cli")

if __name__ == "__main__":
    sys.exit(cli_tolerance.run_with_input(lambda argv: event_log_cli.main(argv, event_log_cli.Io(
        env=os.environ, home=Path.home(), now=time.time, out=sys.stdout, err=sys.stderr)), sys.argv[1:]))

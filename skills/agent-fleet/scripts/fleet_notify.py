#!/usr/bin/env python3
"""Send the operator a desktop note through the fleet notifier, recorded first as a decision-log card."""

from __future__ import annotations

import importlib
import os
import sys
import time
from pathlib import Path

# The library sits beside this script, which Python puts first on sys.path.
cli_tolerance = importlib.import_module("agent_fleet_lib").cli_tolerance
herdr = importlib.import_module("agent_fleet_lib.herdr")
note_cli = importlib.import_module("agent_fleet_lib.note_cli")
sender = importlib.import_module("agent_fleet_lib.sender")

if __name__ == "__main__":
    sys.exit(cli_tolerance.run_with_input(lambda argv: note_cli.main(argv, note_cli.Io(
        env=os.environ, home=Path.home(), now=time.time, out=sys.stdout, err=sys.stderr,
        herdr_run=herdr.subprocess_runner, proc=sender.proc_runner)), sys.argv[1:], message=note_cli.MESSAGE))

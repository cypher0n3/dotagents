#!/usr/bin/env python3
"""Send, list, read, and delete the message files in agent inboxes."""

from __future__ import annotations

import importlib
import os
import sys
import time
from pathlib import Path

# The library sits beside this script, which Python puts first on sys.path.
cli_tolerance = importlib.import_module("agent_fleet_lib").cli_tolerance
herdr = importlib.import_module("agent_fleet_lib.herdr")
mail_cli = importlib.import_module("agent_fleet_lib.mail_cli")

if __name__ == "__main__":
    sys.exit(cli_tolerance.run_with_input(lambda argv: mail_cli.main(argv, mail_cli.Io(
        env=os.environ, cwd=Path.cwd(), now=time.time, out=sys.stdout, err=sys.stderr,
        herdr_run=herdr.subprocess_runner)), sys.argv[1:]))

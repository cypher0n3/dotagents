#!/usr/bin/env python3
"""Report, as YAML, what is present, missing, or wrong in the fleet setup; read-only except missing inboxes."""

from __future__ import annotations

import importlib
import os
import platform
import shutil
import sys
from pathlib import Path

# The library sits beside this script, which Python puts first on sys.path.
cli_tolerance = importlib.import_module("cli_tolerance")
herdr = importlib.import_module("agent_fleet_lib.herdr")
setup_check = importlib.import_module("agent_fleet_lib.setup_check")
units = importlib.import_module("agent_fleet_lib.units")

if __name__ == "__main__":
    sys.exit(cli_tolerance.run_with_input(lambda argv: setup_check.main(argv, setup_check.Io(
        env=os.environ, cwd=Path.cwd(), herdr_run=herdr.subprocess_runner, which=shutil.which,
        unit_run=units.real_runner, system=platform.system(), out=sys.stdout, err=sys.stderr)), sys.argv[1:]))

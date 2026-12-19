#!/usr/bin/env python3
"""Report fleet setup as YAML, register detected agents, and complete known homes and inboxes."""

from __future__ import annotations

import importlib
import os
import platform
import shutil
import sys
from pathlib import Path

# The library sits beside this script, which Python puts first on sys.path.
herdr = importlib.import_module("agent_fleet_lib.herdr")
setup_check = importlib.import_module("agent_fleet_lib.setup_check")
skills_sync = importlib.import_module("agent_fleet_lib.skills_sync")
units = importlib.import_module("agent_fleet_lib.units")


def main(argv: list[str]) -> int:
    """Run the setup check with process dependencies."""
    return setup_check.main(argv, setup_check.Io(
        env=os.environ, cwd=Path.cwd(), herdr_run=herdr.subprocess_runner, which=shutil.which,
        unit_run=units.real_runner, system=platform.system(), out=sys.stdout, err=sys.stderr,
        skills_checkout=skills_sync.default_checkout()))


if __name__ == "__main__":
    sys.exit(setup_check.cli_tolerance.run_with_input(main, sys.argv[1:]))

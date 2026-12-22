#!/usr/bin/env python3
"""Keep the skills checkout current by fast-forward only, now or on a daily schedule."""

from __future__ import annotations

import importlib
import os
import platform
import sys
import time

# The library sits beside this script, which Python puts first on sys.path.
cli = importlib.import_module("agent_fleet_lib.skills_sync_cli")
hygiene = importlib.import_module("agent_fleet_lib.hygiene")
skills_sync = importlib.import_module("agent_fleet_lib.skills_sync")
units = importlib.import_module("agent_fleet_lib.units")

if __name__ == "__main__":
    sys.exit(cli.cli_tolerance.run_with_input(lambda argv: cli.main(argv, cli.Io(
        env=os.environ, checkout=skills_sync.default_checkout(), git=hygiene.git_runner,
        scheduler_run=units.real_runner, system=platform.system(), python=sys.executable,
        uid=getattr(os, "getuid", lambda: 0)(), out=sys.stdout, err=sys.stderr,
        installer=skills_sync.run_install, now=time.time)), sys.argv[1:]))

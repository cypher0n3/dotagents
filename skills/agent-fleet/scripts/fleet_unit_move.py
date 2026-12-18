#!/usr/bin/env python3
"""Load a fleet's launchd job again from its moved plist once the process that moved the folder is gone.

A fleet tool started by launchd starts this helper, detached, when the job it runs in is one of the jobs its folder
move must unload and load again (docs/specs/config-paths.md, Installed Units). The one argument is the move's record.
"""

from __future__ import annotations

import importlib
import os
import sys
from pathlib import Path

# The library sits beside this script, which Python puts first on sys.path.
unit_move = importlib.import_module("agent_fleet_lib.unit_move")
units = importlib.import_module("agent_fleet_lib.units")

if __name__ == "__main__":
    sys.exit(unit_move.run_helper(Path(sys.argv[1]), units.real_runner, os.getuid()))

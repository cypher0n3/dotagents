#!/usr/bin/env python3
"""Print branch and worktree counts per declared repository against caps, read-only."""

from __future__ import annotations

import importlib
import os
import sys
from pathlib import Path

# The library sits beside this script, which Python puts first on sys.path.
hygiene = importlib.import_module("agent_fleet_lib.hygiene")
repo_hygiene = importlib.import_module("agent_fleet_lib.repo_hygiene")

if __name__ == "__main__":
    sys.exit(repo_hygiene.main(sys.argv[1:], env=os.environ, cwd=Path.cwd(), git=hygiene.git_runner,
                               out=sys.stdout, err=sys.stderr))

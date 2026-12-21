#!/usr/bin/env python3
"""Fleet Budget: Tool and Files; thin entry for the host budget command."""

from __future__ import annotations

import importlib
import os
import sys
from datetime import datetime
from pathlib import Path

budget_cli = importlib.import_module("agent_fleet_lib.budget_cli")

if __name__ == "__main__":
    sys.exit(budget_cli.entry(sys.argv[1:], budget_cli.Io(
        env=os.environ, home=Path.home(), now=lambda: datetime.now().astimezone(),
        out=sys.stdout, err=sys.stderr)))

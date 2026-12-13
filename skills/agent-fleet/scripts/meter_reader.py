#!/usr/bin/env python3
"""Read one budget pool's meter, record a METER line when the reading changed, and print it."""

from __future__ import annotations

import importlib
import os
import sys
from datetime import datetime, timezone
from pathlib import Path

# The library sits beside this script, which Python puts first on sys.path.
meter_cli = importlib.import_module("agent_fleet_lib.meter_cli")

if __name__ == "__main__":
    sys.exit(meter_cli.meter_main(sys.argv[1:], meter_cli.Io(
        env=os.environ, home=Path.home(), cwd=Path.cwd(), now=lambda: datetime.now(timezone.utc),
        out=sys.stdout, err=sys.stderr)))

#!/usr/bin/env python3
"""Command-line entry point for a YAML decision log of lettered operator cards."""

from __future__ import annotations

import importlib
import sys
from pathlib import Path

# Run as a script, this directory is not on the import path, so add it for decision_log_lib.
if not __package__:
    sys.path.insert(0, str(Path(__file__).parent))

main = importlib.import_module("decision_log_lib.cli").main
cli_tolerance = importlib.import_module("decision_log_lib").cli_tolerance

if __name__ == "__main__":
    sys.exit(cli_tolerance.run_with_input(main, sys.argv[1:]))

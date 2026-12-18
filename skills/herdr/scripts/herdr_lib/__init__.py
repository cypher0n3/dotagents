"""Herdr safe-send library."""

import importlib
import sys
from pathlib import Path

# The shared cli_tolerance package lives in skills/_lib. Resolving this file follows an installed skill link
# back into the repository, where _lib sits beside the skill.
_LIB = Path(__file__).resolve().parents[3] / "_lib"
if str(_LIB) not in sys.path:
    sys.path.insert(0, str(_LIB))

cli_tolerance = importlib.import_module("cli_tolerance")

fleet_config = importlib.import_module("fleet_config")

fleet_terms = importlib.import_module("fleet_terms")

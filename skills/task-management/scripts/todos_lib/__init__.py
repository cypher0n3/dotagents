"""Library behind todos.py: loading, validating, editing, and printing a todos file."""

import importlib
import sys
from pathlib import Path

# The shared yaml_lite and schema_lite packages live in skills/_lib. Resolving
# this file follows an installed skill link back into the repository, where
# _lib sits beside the skill.
_LIB = Path(__file__).resolve().parents[3] / "_lib"
if str(_LIB) not in sys.path:
    sys.path.insert(0, str(_LIB))

yaml_lite = importlib.import_module("yaml_lite")
schema_lite = importlib.import_module("schema_lite")
locked_file = importlib.import_module("locked_file")
cli_tolerance = importlib.import_module("cli_tolerance")
file_repair = importlib.import_module("file_repair")
config_paths = importlib.import_module("config_paths")
text_search = importlib.import_module("text_search")

fleet_config = importlib.import_module("fleet_config")

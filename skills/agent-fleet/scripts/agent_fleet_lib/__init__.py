"""Library behind the agent-fleet tools: kickoff, fleet-monitor, its policy CLI, and the quartermaster tools."""

import importlib
import sys
from pathlib import Path

# The shared yaml_lite and schema_lite packages live in skills/_lib. Resolving
# this file follows an installed skill link back into the repository, where
# _lib sits beside the skill.
_LIB = Path(__file__).resolve().parents[3] / "_lib"
# The herdr event-stream client and the safe-send screen checks live in the herdr skill's herdr_lib,
# found beside the real _lib, because beside a private copy of this skill _lib is a link and herdr is missing.
_HERDR_SCRIPTS = _LIB.resolve().parent / "herdr" / "scripts"
for _path in (_LIB, _HERDR_SCRIPTS):
    if str(_path) not in sys.path:
        sys.path.insert(0, str(_path))

yaml_lite = importlib.import_module("yaml_lite")
schema_lite = importlib.import_module("schema_lite")
locked_file = importlib.import_module("locked_file")
fleet_config = importlib.import_module("fleet_config")
cli_tolerance = importlib.import_module("cli_tolerance")
config_paths = importlib.import_module("config_paths")
file_repair = importlib.import_module("file_repair")
text_search = importlib.import_module("text_search")
herdr_events = importlib.import_module("herdr_lib.events")
herdr_checks = importlib.import_module("herdr_lib.checks")
herdr_errors = importlib.import_module("herdr_lib.errors")
herdr_commands = importlib.import_module("herdr_lib.commands")
herdr_cli_parser = importlib.import_module("herdr_lib.cli_parser")
herdr_runner = importlib.import_module("herdr_lib.runner")

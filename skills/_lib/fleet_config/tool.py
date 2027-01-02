"""The tool named in the do-not-edit comment of the fleet configuration file."""

from __future__ import annotations

import importlib

yaml_lite = importlib.import_module("yaml_lite")

CONFIG_TOOL = yaml_lite.Tool("agent-fleet", "fleet_agents.py")
# Every tool that changes a board file keeps the task board tool named, so one file never names two tools.
BOARD_TOOL = yaml_lite.Tool("task-management", "todos.py")

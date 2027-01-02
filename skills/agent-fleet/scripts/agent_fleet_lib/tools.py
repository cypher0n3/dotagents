"""The tool named in the do-not-edit comment of each YAML file the agent-fleet tools write (spec: yaml-lite.md)."""

from __future__ import annotations

from . import fleet_config, yaml_lite

FLEET_AGENTS = fleet_config.CONFIG_TOOL
BOARD = fleet_config.BOARD_TOOL
FLEET_BACKENDS = yaml_lite.Tool("agent-fleet", "fleet_backends.py")
FLEET_BUDGET = yaml_lite.Tool("agent-fleet", "fleet_budget.py")
EVENT_LOG = yaml_lite.Tool("agent-fleet", "event_log.py")
FLEET_MONITOR = yaml_lite.Tool("agent-fleet", "fleet_monitor.py")
FLEET_MONITOR_POLICY = yaml_lite.Tool("agent-fleet", "fleet_monitor_policy.py")
REPO_HYGIENE = yaml_lite.Tool("agent-fleet", "repo_hygiene.py")

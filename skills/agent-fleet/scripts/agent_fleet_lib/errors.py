"""Errors the fleet tools report as one `Error:` line instead of a traceback."""

from __future__ import annotations

from . import cli_tolerance

EXIT_ERROR = 1
EXIT_USAGE = 2
# A configuration-fatal stop; the systemd unit lists it in RestartPreventExitStatus.
EXIT_CONFIG_FATAL = 78
# Another instance already holds the fleet's instance lock; this one did nothing and stopped.
EXIT_INSTANCE_HELD = 3


class FleetError(cli_tolerance.ToolError):
    """A failure the user can fix; printed as `Error: <message>`."""

    exit_code = EXIT_ERROR


class ConfigFatal(FleetError):
    """A configuration error the daemon cannot recover from; it stops with exit status 78."""

    exit_code = EXIT_CONFIG_FATAL


class InstanceHeld(FleetError):
    """Another instance of the same tool already holds the fleet's instance lock; exit status 3."""

    exit_code = EXIT_INSTANCE_HELD

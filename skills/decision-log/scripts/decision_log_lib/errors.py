"""The error every decision log failure raises."""

from . import cli_tolerance


class DecisionLogError(cli_tolerance.ToolError):
    """A failure the command line reports on standard error and exits 1 for."""


class ArgumentError(DecisionLogError, cli_tolerance.UsageError):
    """An argument the command line reports as a usage error with a corrected example; it also exits 1."""

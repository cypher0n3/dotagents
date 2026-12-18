"""The error every decision log failure raises."""

from . import cli_tolerance


class DecisionLogError(cli_tolerance.ToolError):
    """A failure the command line reports on standard error and exits 1 for."""


class ArgumentError(DecisionLogError):
    """An argument the command line reports as a usage error with a corrected example; it also exits 1.

    fix, when given, is a switch and the value the corrected example puts in place of the one given.
    """

    def __init__(self, message: str, fix: tuple[str, str] | None = None) -> None:
        super().__init__(message)
        self.fix = fix

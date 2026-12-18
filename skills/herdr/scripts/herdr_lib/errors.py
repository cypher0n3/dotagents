"""Base errors for herdr_send."""

from __future__ import annotations

from .exit_codes import (
    EXIT_BLOCKED,
    EXIT_BUSY,
    EXIT_HERDR_ERROR,
    EXIT_INVALID_INPUT,
    EXIT_NOT_IN_HERDR,
    EXIT_TARGET_ERROR,
    EXIT_WORKING_REFUSED,
)
from . import cli_tolerance

_DEFAULT_REASONS = {
    EXIT_BUSY: "busy",
    EXIT_BLOCKED: "blocked",
    EXIT_WORKING_REFUSED: "not_ready",
    EXIT_TARGET_ERROR: "target_error",
    EXIT_NOT_IN_HERDR: "not_in_herdr",
    EXIT_HERDR_ERROR: "herdr_error",
    EXIT_INVALID_INPUT: "invalid_input",
}


class SendError(cli_tolerance.ToolError):
    """Base error with exit code and a short machine-readable reason."""

    def __init__(self, exit_code: int, message: str, reason: str | None = None):
        super().__init__(message)
        self.exit_code = exit_code
        self.message = message
        self.reason = reason or _DEFAULT_REASONS.get(exit_code, "error")

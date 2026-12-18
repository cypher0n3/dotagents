"""The base of every tool's own errors, so a batch records an operation's failure instead of losing its result."""

from __future__ import annotations


class ToolError(Exception):
    """A failure a tool raises; each tool's own error classes derive from this one (docs/specs/cli-tolerance.md)."""

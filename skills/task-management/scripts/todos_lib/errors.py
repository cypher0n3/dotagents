"""The errors todos.py reports, each printed once by main (spec: docs/specs/task-management.md)."""

from . import cli_tolerance


class TodosError(cli_tolerance.ToolError):
    """A failure the command line reports as `Error: MESSAGE` and exits 1 for."""


class LoadError(TodosError):
    """A file that cannot be read, or whose tasks are not mappings in lists."""

    label = "Error loading YAML"


class WriteError(TodosError):
    """A write that failed, leaving the file as it was."""

    label = "Error writing file"

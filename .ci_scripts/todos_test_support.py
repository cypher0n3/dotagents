"""Shared fixtures for the task-management tests: the scripts on sys.path, a minimal and a full board, and a todos
file in a temporary directory."""

from __future__ import annotations

import contextlib
import importlib
import io
import sys
import unittest
from pathlib import Path
from unittest import mock

import scratch_env
from scratch_env import make_temp_dir

scratch_env.isolate()

SCRIPTS = Path(__file__).resolve().parent.parent / "skills" / "task-management" / "scripts"
if str(SCRIPTS) not in sys.path:
    sys.path.insert(0, str(SCRIPTS))

todos = importlib.import_module("todos")
io_ops = importlib.import_module("todos_lib.io_ops")
cli_tolerance = importlib.import_module("cli_tolerance")
repair = importlib.import_module("todos_lib.repair")

MINIMAL = """---
todos:
  - id: task-1
    title: Test task
    status: pending
    assignee:
      kind: human
"""
MINIMAL_VALID = """---
todos:
  - id: task-1
    title: First task
    status: pending
    assignee:
      kind: human
"""

FIXTURE = """\
meta:
  title: Fixture
todos:
  - id: parent
    title: Parent
    status: pending
    priority: high
    description: Parent task
    tags: [a]
    due: 2026-12-01
    acceptance_criteria: [Works]
    assignee: {kind: agent, agent_type: coder}
    files:
      - {path: src/a.py, op: update, renamed_to: src/b.py, reason: Rename}
      - {path: src/c.py, op: read}
    subtasks:
      - id: child
        title: Child
        status: blocked
        blocked_reason: Waiting
        depends_on: [other, keep]
      - id: done-child
        title: Done child
        status: done
  - id: other
    title: Other
    status: done
    created: 2026-11-01T00:00:00Z
    completed: 2026-11-02T00:00:00Z
  - id: keep
    title: Keep
    depends_on: [parent]
  - title: No id task
    status: done
"""


class TodosCase(unittest.TestCase):
    """A temporary directory as root with path, its todos.yaml, and captured output; holds no tests of its own."""

    def setUp(self) -> None:
        self.root = make_temp_dir(self)
        self.path = self.root / "todos.yaml"

    def write(self, text: str) -> None:
        self.path.write_text(text, encoding="utf-8")

    def run_command(self, command, *args, **kwargs) -> tuple[int, str, str]:
        """Run a handler; return its exit code, standard output, and standard error."""
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            try:
                code = command(self.path, *args, **kwargs)
            except cli_tolerance.ToolError as error:
                code = cli_tolerance.report_tool_error(None, error)
        return code, out.getvalue(), err.getvalue()


class CliTestCase(TodosCase):
    """Base class: a fixture file and a helper that runs the CLI entry point."""

    def setUp(self) -> None:
        super().setUp()
        self.path.write_text(FIXTURE, encoding="utf-8")
        # The fixture's inline lists are drift every command repairs, so tests start from the repaired file.
        with contextlib.redirect_stderr(io.StringIO()):
            io_ops.file_repair.load_repaired(self.path, repair.KIND, "todos", sys.stderr)
        self.original = self.path.read_text(encoding="utf-8")

    def cli(self, *argv: str, file: bool = True) -> tuple[int, str, str]:
        """Run todos.main with argv; return (exit code, stdout, stderr)."""
        args = ["todos.py", *argv] + (["--file", str(self.path)] if file else [])
        out, err = io.StringIO(), io.StringIO()
        with mock.patch.object(sys, "argv", args), contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = todos.main()
        return code, out.getvalue(), err.getvalue()

    def data(self) -> dict:
        """Load the fixture file."""
        return io_ops.load_yaml(self.path)

    def assert_unchanged(self, code: int) -> None:
        """Assert a failed command left the file as it was."""
        self.assertEqual(code, 1)
        self.assertEqual(self.path.read_text(encoding="utf-8"), self.original)

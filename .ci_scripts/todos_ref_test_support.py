"""Shared fixture for the ref tests: a board with nested refs, the user's settings file in a temporary
XDG_CONFIG_HOME, and helpers that run the CLI (spec: docs/specs/task-management.md, Refs)."""

from __future__ import annotations

import contextlib
import importlib
import io
import os
import re
import sys
from pathlib import Path
from unittest import mock

from todos_test_support import TodosCase, io_ops, todos

models = importlib.import_module("todos_lib.models")
yaml_lite = importlib.import_module("yaml_lite")
# The first line of a listed task: marker, [priority], status, then the ID.
TASK_LINE = re.compile(r"^\S \[.{8}\] \S+\s+(\S+)")

BOARD = """\
meta:
  title: Refs
config:
  trackers:
    jira-acme:
      type: jira
      url: https://acme.atlassian.net/browse/{id}
todos:
  - id: book
    title: Write the book
    refs:
      - kind: book
        id: novel
    subtasks:
      - id: ch3
        title: Draft chapter three
        refs:
          - kind: chapter
            id: "3"
        subtasks:
          - id: scene1
            title: Opening scene
            status: done
          - id: scene2
            title: Closing scene
  - id: fix
    title: Fix login bug
    description: Users see a blank page
    refs:
      - kind: issue
        tracker: github
        id: cypher0n3/dotagents#80
      - kind: issue
        tracker: jira-acme
        id: CORE-1234
  - id: other
    title: Unrelated
"""


class RefCase(TodosCase):
    """The ref board in a temporary directory, with XDG_CONFIG_HOME pointed at a temporary folder."""

    def setUp(self) -> None:
        super().setUp()
        self.config_home = self.root / "config"
        patcher = mock.patch.dict(os.environ, {"XDG_CONFIG_HOME": str(self.config_home)})
        patcher.start()
        self.addCleanup(patcher.stop)
        self.write(BOARD)
        self.original = self.path.read_text(encoding="utf-8")

    @property
    def user_file(self) -> Path:
        return self.config_home / "dotagents" / "todos-config.yaml"

    def write_user(self, text: str) -> None:
        self.user_file.parent.mkdir(parents=True, exist_ok=True)
        self.user_file.write_text(text, encoding="utf-8")

    def cli(self, *argv: str) -> tuple[int, str, str]:
        """Run todos.main on argv with --file; return (exit code, stdout, stderr)."""
        args = ["todos.py", *argv, "--file", str(self.path)]
        out, err = io.StringIO(), io.StringIO()
        with mock.patch.object(sys, "argv", args), contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            try:
                code = todos.main()
            except SystemExit as stop:
                code = int(stop.code or 0)
        return code, out.getvalue(), err.getvalue()

    def data(self) -> dict:
        return io_ops.load_yaml(self.path)

    def task(self, task_id: str) -> dict:
        found = models.find_task_by_id(self.data()["todos"], task_id)
        if found is None:
            self.fail(f"task {task_id} not found")
        return found[0]

    def assert_unchanged(self, code: int) -> None:
        self.assertEqual(code, 1)
        self.assertEqual(self.path.read_text(encoding="utf-8"), self.original)

    def listed(self, *argv: str) -> list[str]:
        """Run list with argv; return the IDs it printed, in order."""
        code, out, err = self.cli("list", *argv)
        self.assertEqual(code, 0, err)
        return [match.group(1) for line in out.splitlines() if (match := TASK_LINE.match(line))]

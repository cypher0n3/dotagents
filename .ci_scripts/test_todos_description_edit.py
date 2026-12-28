#!/usr/bin/env python3
"""Tests for update --append-description and --prepend-description (R-TODOS-113)."""

from __future__ import annotations

import contextlib
import io
import unittest

from todos_test_support import CliTestCase, todos
from todos_lib.models import require_task

TASK = "keep"
APPEND_NAMES = ("--append-description", "--description-append")
PREPEND_NAMES = ("--prepend-description", "--description-prepend")


class DescriptionEditCase(CliTestCase):
    """Helpers over the fixture board; holds no tests of its own."""

    def description(self) -> str | None:
        """Return the stored description of the task, or None."""
        return require_task(self.data(), TASK)[0].get("description")

    def set_description(self, text: str) -> None:
        """Give the task a description."""
        code, _, err = self.cli("update", TASK, "--description", text)
        self.assertEqual(code, 0, err)

    def clear_description(self) -> None:
        """Remove the task's description."""
        code, _, err = self.cli("update", TASK, "--description", "")
        self.assertEqual(code, 0, err)


class AppendDescriptionTest(DescriptionEditCase):
    """Test --append-description and its alias."""

    def test_append_joins_with_a_blank_line(self) -> None:
        for name in APPEND_NAMES:
            with self.subTest(name=name):
                self.set_description("First")
                code, out, err = self.cli("update", TASK, name, "Second")
                self.assertEqual(code, 0, err)
                self.assertIn("description", out)
                self.assertEqual(self.description(), "First\n\nSecond")

    def test_append_sets_a_missing_description(self) -> None:
        for name in APPEND_NAMES:
            with self.subTest(name=name):
                self.clear_description()
                code, _, err = self.cli("update", TASK, name, "Only")
                self.assertEqual(code, 0, err)
                self.assertEqual(self.description(), "Only")

    def test_append_reads_an_escaped_line_break(self) -> None:
        self.set_description("First")
        code, _, err = self.cli("update", TASK, "--append-description", r"a\nb")
        self.assertEqual(code, 0, err)
        self.assertEqual(self.description(), "First\n\na\nb")


class PrependDescriptionTest(DescriptionEditCase):
    """Test --prepend-description and its alias."""

    def test_prepend_joins_with_a_blank_line(self) -> None:
        for name in PREPEND_NAMES:
            with self.subTest(name=name):
                self.set_description("First")
                code, out, err = self.cli("update", TASK, name, "Zeroth")
                self.assertEqual(code, 0, err)
                self.assertIn("description", out)
                self.assertEqual(self.description(), "Zeroth\n\nFirst")

    def test_prepend_sets_a_missing_description(self) -> None:
        for name in PREPEND_NAMES:
            with self.subTest(name=name):
                self.clear_description()
                code, _, err = self.cli("update", TASK, name, "Only")
                self.assertEqual(code, 0, err)
                self.assertEqual(self.description(), "Only")

    def test_prepend_and_append_together_wrap_the_description(self) -> None:
        self.set_description("Middle")
        code, _, err = self.cli("update", TASK, "--prepend-description", "Top", "--append-description", "Bottom")
        self.assertEqual(code, 0, err)
        self.assertEqual(self.description(), "Top\n\nMiddle\n\nBottom")

    def test_dry_run_writes_nothing(self) -> None:
        self.set_description("First")
        before = self.path.read_bytes()
        code, _, err = self.cli("update", TASK, "--prepend-description", "Zeroth", "--dry-run")
        self.assertEqual(code, 0, err)
        self.assertEqual(self.path.read_bytes(), before)


class DescriptionConflictTest(DescriptionEditCase):
    """Test that --description refuses the append and prepend switches."""

    def test_combining_with_description_is_a_usage_error(self) -> None:
        for name in (*APPEND_NAMES, *PREPEND_NAMES):
            with self.subTest(name=name):
                self.set_description("First")
                before = self.path.read_bytes()
                err = io.StringIO()
                with contextlib.redirect_stderr(err), self.assertRaises(SystemExit) as stop:
                    todos.main(["update", TASK, "--description", "New", name, "More", "--file", str(self.path)])
                self.assertEqual(stop.exception.code, 1)
                self.assertIn("cannot be combined with --description", err.getvalue())
                self.assertEqual(self.path.read_bytes(), before)


if __name__ == "__main__":
    unittest.main()

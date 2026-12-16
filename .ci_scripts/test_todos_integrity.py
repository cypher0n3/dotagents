#!/usr/bin/env python3
"""Tests for the task-management integrity fixes: load checks, clean reporting, status, dry runs, renames."""

import argparse
import contextlib
import io
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import scratch_env

scratch_env.isolate()

sys.path.insert(0, str(Path(__file__).parent.parent / "skills" / "task-management" / "scripts"))

import todos  # noqa: E402
from todos_lib import advanced_commands, basic_commands, io_ops, list_show, update_command  # noqa: E402


def _add_args(title: str, **fields: object) -> argparse.Namespace:
    """Return add arguments for title with every optional flag unset except fields."""
    values: dict[str, object] = {"id": None, "parent": None}
    values.update(fields)
    return argparse.Namespace(title=title, **values)


class _FileCase(unittest.TestCase):
    """A test with one todos file in a temporary directory, and captured output."""

    def setUp(self) -> None:
        self._tempdir = tempfile.TemporaryDirectory()
        self.addCleanup(self._tempdir.cleanup)
        self.path = Path(self._tempdir.name) / "todos.yaml"

    def write(self, text: str) -> None:
        self.path.write_text(text, encoding="utf-8")

    def run_command(self, command, *args, **kwargs) -> tuple[int, str, str]:
        """Run a handler; return its exit code, standard output, and standard error."""
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = command(self.path, *args, **kwargs)
        return code, out.getvalue(), err.getvalue()


class ShowWithoutTitleTest(_FileCase):
    """Defect 1: show on a task with no title fails with a clear error, not a KeyError."""

    def test_show_task_without_title_fails_cleanly(self) -> None:
        self.write("todos:\n  - id: a\n    status: pending\n")
        code, out, err = self.run_command(list_show.show_todo, "a")
        self.assertEqual(code, 1)
        self.assertEqual(out, "")
        self.assertIn("Error: Validation failed", err)
        self.assertIn("'title' is a required property", err)


class CleanWithoutIdTest(_FileCase):
    """Defect 2: clean counts and reports a done task with no id like any other."""

    def test_clean_removes_and_reports_done_task_without_id(self) -> None:
        self.write("todos:\n  - title: Nameless\n    status: done\n  - id: open\n    title: Open\n")
        code, out, _ = self.run_command(advanced_commands.clean_todos, False)
        self.assertEqual(code, 0)
        self.assertIn("Found 1 completed todo(s) to remove:", out)
        self.assertIn("(no id) Nameless", out)
        self.assertIn("Removed 1 completed todo(s), 1 remaining.", out)
        self.assertNotIn("Nameless", self.path.read_text(encoding="utf-8"))

    def test_clean_counts_done_task_without_id_beside_named_one(self) -> None:
        self.write("todos:\n  - id: done-one\n    title: Done\n    status: done\n"
                   "  - title: Nameless\n    status: done\n")
        code, out, _ = self.run_command(advanced_commands.clean_todos, False)
        self.assertEqual(code, 0)
        self.assertIn("Found 2 completed todo(s) to remove:", out)
        self.assertIn("  - done-one\n  - (no id) Nameless\n", out)
        self.assertIn("Removed 2 completed todo(s), 0 remaining.", out)

    def test_clean_dry_run_lists_done_task_without_id(self) -> None:
        text = "todos:\n  - title: Nameless\n    status: done\n"
        self.write(text)
        code, out, _ = self.run_command(advanced_commands.clean_todos, True)
        self.assertEqual(code, 0)
        self.assertIn("(no id) Nameless", out)
        self.assertIn("Dry run: would remove 1 todo(s)", out)
        self.assertEqual(self.path.read_text(encoding="utf-8"), text)


class BlockedReasonClearedTest(_FileCase):
    """Defect 3: leaving the blocked status clears blocked_reason."""

    BLOCKED = "todos:\n  - id: a\n    title: A\n    status: blocked\n    blocked_reason: Waiting\n"

    def test_status_change_away_from_blocked_clears_reason(self) -> None:
        for status in ("done", "pending", "in_progress", "cancelled"):
            with self.subTest(status=status):
                self.write(self.BLOCKED)
                code, out, _ = self.run_command(update_command.update_todo, "a",
                                                argparse.Namespace(status=status))
                self.assertEqual(code, 0)
                self.assertIn("blocked_reason removed", out)
                task = io_ops.load_yaml(self.path)["todos"][0]
                self.assertNotIn("blocked_reason", task)

    def test_list_no_longer_shows_blocked_after_done(self) -> None:
        self.write(self.BLOCKED)
        self.run_command(update_command.update_todo, "a", argparse.Namespace(status="pending"))
        _, out, _ = self.run_command(list_show.list_todos, "all")
        self.assertNotIn("BLOCKED", out)

    def test_status_blocked_keeps_reason(self) -> None:
        self.write(self.BLOCKED)
        self.run_command(update_command.update_todo, "a", argparse.Namespace(status="blocked"))
        self.assertEqual(io_ops.load_yaml(self.path)["todos"][0]["blocked_reason"], "Waiting")


class DryRunSchemaCheckTest(_FileCase):
    """Defect 4: a dry run runs the write's schema check on the would-be result, and writes nothing."""

    # An empty acceptance criterion breaks the schema's minLength, which no field check catches.
    BAD = argparse.Namespace(add_acceptance_criteria=[""])

    def setUp(self) -> None:
        super().setUp()
        self.text = "todos:\n  - id: a\n    title: A\n"
        self.write(self.text)

    def test_update_dry_run_fails_like_real_run(self) -> None:
        real_code, _, real_err = self.run_command(update_command.update_todo, "a", self.BAD, False)
        dry_code, dry_out, dry_err = self.run_command(update_command.update_todo, "a", self.BAD, True)
        self.assertEqual(real_code, 1)
        self.assertEqual(dry_code, 1)
        self.assertIn("Validation failed", dry_err)
        self.assertEqual(dry_err, real_err)
        self.assertNotIn("Dry run:", dry_out)
        self.assertEqual(self.path.read_text(encoding="utf-8"), self.text)

    def test_add_dry_run_fails_like_real_run(self) -> None:
        args = _add_args("B", add_acceptance_criteria=[""])
        code, out, err = self.run_command(basic_commands.add_todo, args, True)
        self.assertEqual(code, 1)
        self.assertIn("Validation failed", err)
        self.assertNotIn("Dry run:", out)
        self.assertEqual(self.path.read_text(encoding="utf-8"), self.text)

    def test_valid_dry_run_still_succeeds(self) -> None:
        code, out, _ = self.run_command(update_command.update_todo, "a", argparse.Namespace(priority="high"), True)
        self.assertEqual(code, 0)
        self.assertIn("Dry run: would update task 'a'", out)
        self.assertEqual(self.path.read_text(encoding="utf-8"), self.text)


class RenameTest(_FileCase):
    """Defect 5: a rename checks added dependencies against the renamed IDs, and refuses an empty ID."""

    def setUp(self) -> None:
        super().setUp()
        self.write("todos:\n  - id: a\n    title: A\n  - id: b\n    title: B\n")

    def test_dependency_on_old_id_refused_after_rename(self) -> None:
        args = argparse.Namespace(new_id="c", add_depends_on=["a"])
        code, _, err = self.run_command(update_command.update_todo, "a", args)
        self.assertEqual(code, 1)
        self.assertIn("Dependency 'a' not found", err)

    def test_dependency_on_new_id_is_self_dependency(self) -> None:
        args = argparse.Namespace(new_id="c", add_depends_on=["c"])
        code, _, err = self.run_command(update_command.update_todo, "a", args)
        self.assertEqual(code, 1)
        self.assertIn("Task 'c' cannot depend on itself", err)

    def test_empty_new_id_is_an_error(self) -> None:
        text = self.path.read_text(encoding="utf-8")
        code, out, err = self.run_command(update_command.update_todo, "a", argparse.Namespace(new_id=""))
        self.assertEqual(code, 1)
        self.assertEqual(out, "")
        self.assertIn("Error: --new-id must not be empty", err)
        self.assertEqual(self.path.read_text(encoding="utf-8"), text)


class LoadSchemaCheckTest(_FileCase):
    """Defect 6: loading runs the schema check a write runs."""

    def test_list_refuses_file_that_breaks_schema(self) -> None:
        self.write("todos:\n  - id: a\n    title: A\n    priority: urgent\n")
        code, out, err = self.run_command(list_show.list_todos, "all")
        self.assertEqual(code, 1)
        self.assertEqual(out, "")
        self.assertIn("Error: Validation failed: Schema validation failed:", err)

    def test_show_refuses_file_that_breaks_schema(self) -> None:
        self.write("todos:\n  - id: a\n    title: A\n    lands_together: maybe\n")
        code, _, err = self.run_command(list_show.show_todo, "a")
        self.assertEqual(code, 1)
        self.assertIn("Error: Validation failed:", err)

    def test_checks_the_repaired_data(self) -> None:
        text = "todos:\n  - id: a\n    title: A\n    status: Pending\n"
        self.write(text)
        code, out, _ = self.run_command(update_command.update_todo, "a", argparse.Namespace(priority="high"), True)
        self.assertEqual(code, 0)
        self.assertIn("Dry run: would update task 'a'", out)
        self.assertEqual(self.path.read_text(encoding="utf-8"), text)
        code, out, _ = self.run_command(list_show.list_todos, "all")
        self.assertEqual(code, 0)
        self.assertIn("pending", out)

    def test_valid_file_still_loads(self) -> None:
        self.write("todos:\n  - id: a\n    title: A\n    priority: high\n")
        code, out, _ = self.run_command(list_show.list_todos, "all")
        self.assertEqual(code, 0)
        self.assertIn("a", out)


class DependencyIntegrityTest(_FileCase):
    """Defect 7: dangling dependencies and loops are refused on load, and add and update cannot make a loop."""

    def test_load_refuses_self_dependency(self) -> None:
        self.write("todos:\n  - id: a\n    title: A\n    depends_on: [a]\n")
        code, _, err = self.run_command(list_show.show_todo, "a")
        self.assertEqual(code, 1)
        self.assertIn("Task 'a' cannot depend on itself", err)

    def test_load_refuses_loop_at_any_depth(self) -> None:
        self.write("todos:\n  - id: a\n    title: A\n    depends_on: [c]\n    subtasks:\n"
                   "      - id: b\n        title: B\n        depends_on: [a]\n"
                   "  - id: c\n    title: C\n    depends_on: [b]\n")
        code, _, err = self.run_command(list_show.list_todos, "all")
        self.assertEqual(code, 1)
        self.assertIn("Dependency loop: a -> c -> b -> a", err)

    def test_update_refuses_to_create_loop(self) -> None:
        text = "todos:\n  - id: a\n    title: A\n    depends_on: [b]\n  - id: b\n    title: B\n"
        self.write(text)
        for dry_run in (False, True):
            with self.subTest(dry_run=dry_run):
                code, out, err = self.run_command(update_command.update_todo, "b",
                                                  argparse.Namespace(add_depends_on=["a"]), dry_run)
                self.assertEqual(code, 1)
                self.assertEqual(out, "")
                self.assertEqual(err, "Error: Dependency loop: a -> b -> a\n")
                self.assertEqual(self.path.read_text(encoding="utf-8"), text)

    def test_acyclic_dependencies_still_accepted(self) -> None:
        self.write("todos:\n  - id: a\n    title: A\n    depends_on: [b, c]\n"
                   "  - id: b\n    title: B\n    depends_on: [c]\n  - id: c\n    title: C\n")
        code, _, _ = self.run_command(update_command.update_todo, "c", argparse.Namespace(priority="high"))
        self.assertEqual(code, 0)


class DanglingDependencyTest(_FileCase):
    """A dependency on a task that no longer exists is dropped on load with a note, and written back on a write."""

    BOARD = ("todos:\n  - id: a\n    title: A\n    depends_on:\n      - gone\n      - b\n"
             "  - id: b\n    title: B\n    status: done\n")
    NOTE = "Note: task 'a' depends on gone, which names no task; dropped it\n"

    def cli(self, *argv: str) -> tuple[int, str, str]:
        """Run todos.main with argv on the file; return (exit code, stdout, stderr)."""
        out, err = io.StringIO(), io.StringIO()
        with mock.patch.object(sys, "argv", ["todos.py", *argv, "--file", str(self.path)]), \
                contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = todos.main()
        return code, out.getvalue(), err.getvalue()

    def test_read_commands_succeed_with_a_note_and_leave_the_file(self) -> None:
        self.write(self.BOARD)
        for argv in (["list"], ["show", "a"]):
            with self.subTest(argv=argv):
                code, out, err = self.cli(*argv)
                self.assertEqual(code, 0, err)
                self.assertIn("a", out)
                self.assertEqual(err, self.NOTE)
                self.assertEqual(self.path.read_text(encoding="utf-8"), self.BOARD)

    def test_update_writes_the_fix_back(self) -> None:
        self.write(self.BOARD)
        code, _, err = self.cli("update", "a", "--remove-depends-on", "b")
        self.assertEqual(code, 0, err)
        self.assertEqual(err, self.NOTE)
        self.assertNotIn("depends_on", self.path.read_text(encoding="utf-8"))
        self.assertEqual(self.cli("list")[2], "")

    def test_a_dependency_on_an_existing_task_survives_load_and_write(self) -> None:
        self.write(self.BOARD)
        code, _, err = self.cli("update", "a", "--priority", "high")
        self.assertEqual(code, 0, err)
        self.assertEqual(err, self.NOTE)
        self.assertIn("    depends_on:\n      - b\n", self.path.read_text(encoding="utf-8"))
        code, out, err = self.cli("show", "a")
        self.assertEqual((code, err), (0, ""))
        self.assertIn("b", out)

    def test_clean_succeeds_and_prunes_both(self) -> None:
        self.write(self.BOARD)
        code, out, err = self.cli("clean")
        self.assertEqual(code, 0, err)
        self.assertEqual(err, self.NOTE)
        self.assertIn("Removed 1 completed todo(s), 1 remaining.", out)
        self.assertNotIn("depends_on", self.path.read_text(encoding="utf-8"))

    def test_subtask_dependency_is_dropped_too(self) -> None:
        self.write("todos:\n  - id: p\n    title: P\n    subtasks:\n      - id: c\n        title: C\n"
                   "        depends_on:\n          - x\n          - y\n")
        code, _, err = self.cli("list")
        self.assertEqual(code, 0, err)
        self.assertEqual(err, "Note: task 'c' depends on x, y, which name no task; dropped them\n")

    def test_dangling_with_other_drift_is_repaired_not_refused(self) -> None:
        self.write("todos:\n  - id: a\n    title: A\n    depends_on: [gone]\n")
        code, _, err = self.cli("list")
        self.assertEqual(code, 0, err)
        self.assertIn(self.NOTE, err)

    def test_a_loop_is_still_refused_at_its_line(self) -> None:
        text = "todos:\n  - id: a\n    title: A\n    depends_on: [b]\n  - id: b\n    title: B\n    depends_on: [a]\n"
        self.write(text)
        code, _, err = self.cli("list")
        self.assertEqual(code, 1)
        self.assertIn(":2: Dependency loop: a -> b -> a", err)
        self.assertEqual(self.path.read_text(encoding="utf-8"), text)


if __name__ == "__main__":
    unittest.main()

#!/usr/bin/env python3
"""Tests for task-management CLI paths not covered elsewhere: show output, errors, and failures."""

import argparse
import contextlib
import importlib
import io
import os
import runpy
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from todos_test_support import FIXTURE, SCRIPTS, CliTestCase

import todos
from todos_lib import basic_commands, errors, io_ops, list_show, models, mutations


class EntryPointTest(CliTestCase):
    """Test the entry point and its shortcuts."""

    def test_done_and_start(self) -> None:
        self.assertEqual(self.cli("start", "keep")[0], 0)
        self.assertEqual(models.find_task_by_id(self.data()["todos"], "keep")[0]["status"], "in_progress")
        self.assertEqual(self.cli("done", "keep", "--dry-run")[0], 0)
        self.assertEqual(self.cli("done", "keep")[0], 0)
        task = models.find_task_by_id(self.data()["todos"], "keep")[0]
        self.assertEqual(task["status"], "done")
        self.assertIn("completed", task)

    def test_default_path_from_environment(self) -> None:
        with mock.patch.dict(os.environ, {"TODOS_FILE": str(self.path)}):
            code, out, _ = self.cli("show", "keep", file=False)
        self.assertEqual(code, 0)
        self.assertIn("Keep", out)

    def test_default_path_without_environment(self) -> None:
        with mock.patch.dict(os.environ, {}, clear=True):
            self.assertEqual(io_ops.get_default_path(), Path("todos.yaml"))

    def test_run_as_script(self) -> None:
        argv = ["todos.py", "show", "keep", "--file", str(self.path)]
        with mock.patch.object(sys, "argv", argv), contextlib.redirect_stdout(io.StringIO()):
            with self.assertRaises(SystemExit) as raised:
                runpy.run_path(str(SCRIPTS / "todos.py"), run_name="__main__")
        self.assertEqual(raised.exception.code, 0)

    def test_import_as_package_module(self) -> None:
        with mock.patch.object(sys, "path", [str(SCRIPTS.parent), *sys.path]):
            module = importlib.import_module("scripts.todos")
        self.addCleanup(sys.modules.pop, "scripts.todos", None)
        self.addCleanup(sys.modules.pop, "scripts", None)
        self.assertEqual(module.__package__, "scripts")

    def test_each_failure_prints_its_spec_line(self) -> None:
        with mock.patch.object(io_ops.locked_file, "locked", side_effect=OSError("busy")):
            self.assertEqual(self.cli("clean")[::2], (1, f"Error: cannot lock {self.path}: busy\n"))
        with mock.patch.object(Path, "read_bytes", side_effect=PermissionError("denied")):
            self.assertEqual(self.cli("list")[::2], (1, "Error loading YAML: denied\n"))
        self.assertEqual(self.cli("init")[::2], (1, f"Error: {self.path} already exists\n"))

    def test_a_repairing_command_takes_the_lock_once(self) -> None:
        for argv in (["remove", "other"], ["update", "keep", "--title", "K"], ["done", "keep"]):
            with self.subTest(argv=argv):
                self.path.write_text(FIXTURE, encoding="utf-8")
                taken = []
                locked = io_ops.locked_file.locked
                with mock.patch.object(io_ops.locked_file, "locked",
                                       side_effect=lambda target, *a, **k: taken.append(target) or locked(target)):
                    code, _, err = self.cli(*argv)
                self.assertEqual(code, 0, err)
                self.assertIn("repaired", err)
                self.assertEqual(taken, [self.path])

    def test_missing_file_for_every_command(self) -> None:
        self.path.unlink()
        for argv in (["list"], ["show", "x"], ["add", "T"], ["update", "x", "--title", "T"], ["remove", "x"],
                     ["move", "x", "--root"], ["clean"], ["meta", "--show"]):
            code, _, err = self.cli(*argv)
            self.assertEqual(code, 1, argv)
            self.assertIn("File not found", err)


class ShowTest(CliTestCase):
    """Test that show prints every set field."""

    def test_show_prints_all_fields(self) -> None:
        code, out, _ = self.cli("show", "parent")
        self.assertEqual(code, 0)
        for text in ("Description: Parent task", "Tags: a", "Due: 2026-12-01", "Acceptance criteria:",
                     "- Works", "src/a.py (update) -> src/b.py: Rename", "src/c.py (read)",
                     "BLOCKED: Waiting", "Depends on: other, keep", "agent:coder"):
            self.assertIn(text, out)

    def test_show_prints_timestamps(self) -> None:
        _, out, _ = self.cli("show", "other")
        self.assertIn("Created: 2026-11-01T00:00:00+00:00", out)
        self.assertIn("Completed: 2026-11-02T00:00:00+00:00", out)

    def test_show_prints_timestamps_the_tool_wrote(self) -> None:
        self.cli("add", "Fresh", "--id", "fresh")
        self.cli("done", "fresh")
        _, out, _ = self.cli("show", "fresh")
        self.assertRegex(out, r"Created: \d{4}-\d\d-\d\dT\d\d:\d\d:\d\d\+00:00")
        self.assertRegex(out, r"Completed: \d{4}-\d\d-\d\dT\d\d:\d\d:\d\d\+00:00")

    def test_show_review_flag_and_unparseable_completed(self) -> None:
        self.cli("update", "parent", "--requires-human-review")
        data = self.data()
        data["todos"][0]["completed"] = "someday"
        io_ops.dump_yaml(data, self.path)
        _, out, _ = self.cli("show", "parent")
        self.assertIn("Requires human review: Yes", out)
        self.assertNotIn("Completed:", out)

    def test_show_unknown_task(self) -> None:
        code, _, err = self.cli("show", "ghost")
        self.assertEqual(code, 1)
        self.assertIn("Error: Task 'ghost' not found", err)


class ListTest(CliTestCase):
    """Test list filters and edge cases."""

    def test_status_filter_finds_done_subtasks(self) -> None:
        _, out, _ = self.cli("list", "--status", "done")
        self.assertIn("done-child", out)
        self.assertIn("other", out)
        self.assertNotIn("keep", out)

    def test_no_matches(self) -> None:
        _, out, _ = self.cli("list", "human", "--priority", "low", "--tag", "zzz", "--status", "pending")
        self.assertIn("No todos found (assignee=human, status=pending, priority=low, tag=zzz)", out)

    def test_summary_line_ends_the_output(self) -> None:
        _, out, _ = self.cli("list", "--status", "done")
        self.assertRegex(out.splitlines()[-1], r"^Summary: \d+ tasks listed$")
        _, out, _ = self.cli("list", "human", "--tag", "zzz")
        self.assertEqual(out.splitlines()[-1], "Summary: no tasks match")

    def test_long_list_is_capped_unless_all(self) -> None:
        self.path.write_text("todos:\n" + "".join(f"  - id: t{n:02}\n    title: T{n}\n" for n in range(23)),
                             encoding="utf-8")
        _, out, _ = self.cli("list")
        self.assertIn("t19", out)
        self.assertNotIn("t20", out)
        self.assertIn(f"... 3 more; rerun with --all or read {self.path}", out)
        _, out, _ = self.cli("list", "--all")
        self.assertIn("t22", out)
        self.assertEqual(out.splitlines()[-1], "Summary: 23 tasks listed")

    def test_very_long_list_is_saved_to_a_file(self) -> None:
        self.path.write_text("todos:\n" + "".join(f"  - id: t{n:02}\n    title: T{n}\n" for n in range(70)),
                             encoding="utf-8")
        with mock.patch.dict(os.environ, {"XDG_STATE_HOME": str(self.path.parent / "state")}):
            _, out, _ = self.cli("list", "--full")
        first, last = out.splitlines()
        self.assertRegex(first, r"^Output: \d+ lines saved to .*todos\.py-.*\.txt$")
        self.assertEqual(last, "Summary: 70 tasks listed")

    def test_refuses_a_hand_edited_repos_string(self) -> None:
        self.path.write_text("todos:\n  - id: a\n    title: A\n    repos: my-repo-x\n", encoding="utf-8")
        code, out, err = self.cli("list", "--repo", "repo")
        self.assertEqual(code, 1)
        self.assertEqual(out, "")
        self.assertIn("Error: Validation failed:", err)

    def test_refuses_task_without_title(self) -> None:
        self.path.write_text("todos:\n  - id: untitled\n  - id: ok\n    title: OK\n", encoding="utf-8")
        code, out, err = self.cli("list")
        self.assertEqual(code, 1)
        self.assertEqual(out, "")
        self.assertIn("'title' is a required property", err)


class MoveTest(CliTestCase):
    """Test move paths."""

    def test_argument_errors(self) -> None:
        for argv, message in ((("move", "keep"), "Must specify --parent or --root"),
                              (("move", "keep", "--root", "--parent", "parent"), "Cannot specify both")):
            err = io.StringIO()
            with mock.patch.object(sys, "argv", ["todos.py", *argv, "--file", str(self.path)]), \
                    contextlib.redirect_stderr(err), self.assertRaises(SystemExit) as caught:
                todos.main()
            self.assert_unchanged(caught.exception.code)
            self.assertIn(message, err.getvalue())
            self.assertIn("\nExample: todos.py move keep", err.getvalue())
        self.assert_unchanged(self.cli("move", "ghost", "--root")[0])
        self.assert_unchanged(self.cli("move", "keep", "--parent", "ghost")[0])

    def test_no_ops_and_dry_runs(self) -> None:
        for argv in (["move", "keep", "--root"], ["move", "child", "--parent", "parent"],
                     ["move", "child", "--root", "--dry-run"], ["move", "keep", "--parent", "parent", "--dry-run"]):
            self.assertEqual(self.cli(*argv)[0], 0, argv)
        self.assertEqual(self.path.read_text(encoding="utf-8"), self.original)

    def test_move_under_itself_or_its_subtask_is_refused(self) -> None:
        for parent in ("parent", "child"):
            with self.subTest(parent=parent):
                code, _, err = self.cli("move", "parent", "--parent", parent)
                self.assert_unchanged(code)
                self.assertIn("under itself or its subtask", err)

    def test_move_into_parent_with_subtasks_and_back(self) -> None:
        self.assertEqual(self.cli("move", "keep", "--parent", "parent")[0], 0)
        self.assertEqual(models.find_task_by_id(self.data()["todos"], "keep")[1],
                         self.data()["todos"][0]["subtasks"])
        self.assertEqual(self.cli("move", "done-child", "--root")[0], 0)
        self.assertEqual(self.cli("move", "child", "--parent", "other")[0], 0)
        self.assertEqual(self.cli("move", "keep", "--root")[0], 0)
        self.assertNotIn("subtasks", self.data()["todos"][0])


class CleanTest(CliTestCase):
    """Test clean with subtasks and dependency pruning."""

    def test_clean_prunes_done_tasks_and_dependencies(self) -> None:
        code, out, _ = self.cli("clean")
        self.assertEqual(code, 0)
        self.assertIn("child: removed other", out)
        todos_list = self.data()["todos"]
        self.assertEqual([t.get("id") for t in todos_list], ["parent", "keep"])
        self.assertEqual([t["id"] for t in todos_list[0]["subtasks"]], ["child"])
        self.assertEqual(todos_list[0]["subtasks"][0]["depends_on"], ["keep"])

    def test_clean_drops_emptied_dependency_list(self) -> None:
        self.assertEqual(self.cli("update", "child", "--remove-depends-on", "keep")[0], 0)
        self.assertEqual(self.cli("clean")[0], 0)
        self.assertNotIn("depends_on", models.find_task_by_id(self.data()["todos"], "child")[0])

    def test_clean_removes_emptied_subtasks(self) -> None:
        self.path.write_text(
            "todos:\n  - id: p\n    title: P\n    subtasks:\n      - id: c\n        title: C\n        status: done\n"
            "  - id: d\n    title: D\n    status: done\n    subtasks:\n      - id: e\n        title: E\n",
            encoding="utf-8",
        )
        self.assertEqual(self.cli("clean")[0], 0)
        todos_list = self.data()["todos"]
        self.assertNotIn("subtasks", todos_list[0])
        self.assertEqual(todos_list[1]["subtasks"][0]["id"], "e")


class MetaTest(CliTestCase):
    """Test the meta command."""

    def test_show(self) -> None:
        _, out, _ = self.cli("meta", "--show")
        self.assertIn("title: Fixture", out)
        self.path.write_text("todos: []\n", encoding="utf-8")
        _, out, _ = self.cli("meta", "--show")
        self.assertIn("No meta section", out)

    def test_set_and_clear(self) -> None:
        self.assertEqual(self.cli("meta", "--created", "2026-01-01T00:00:00Z")[0], 0)
        self.assertEqual(self.cli("meta", "--title", "")[0], 0)
        self.assertNotIn("title", self.data()["meta"])
        _, out, _ = self.cli("meta", "--title", "")
        self.assertIn("No action specified", out)
        self.path.write_text("todos: []\n", encoding="utf-8")
        self.assertEqual(self.cli("meta", "--title", "New")[0], 0)
        self.assertEqual(self.data()["meta"]["title"], "New")

    def test_no_action(self) -> None:
        _, out, _ = self.cli("meta")
        self.assertIn("No action specified", out)


class AddRemoveTest(CliTestCase):
    """Test add and remove paths."""

    def test_add_to_unknown_parent(self) -> None:
        self.assert_unchanged(self.cli("add", "T", "--parent", "ghost")[0])

    def test_add_to_parent_with_subtasks(self) -> None:
        self.assertEqual(self.cli("add", "Sub", "--parent", "parent")[0], 0)
        self.assertEqual(self.data()["todos"][0]["subtasks"][-1]["id"], "sub")

    def test_generated_id_avoids_collision(self) -> None:
        self.assertEqual(self.cli("add", "Keep!")[0], 0)
        self.assertEqual(self.data()["todos"][-1]["id"], "keep-1")
        self.assertEqual(models.generate_id("!!!", set()), "task")

    def test_remove_paths(self) -> None:
        self.assert_unchanged(self.cli("remove", "ghost")[0])
        _, out, _ = self.cli("remove", "parent", "--recursive", "--dry-run")
        self.assertIn("and 2 subtask(s)", out)
        self.assertEqual(self.path.read_text(encoding="utf-8"), self.original)
        code, out, _ = self.cli("remove", "parent", "--recursive")
        self.assertEqual(code, 0)
        self.assertIn("and 2 subtask(s)", out)
        self.assertNotIn("depends_on", models.find_task_by_id(self.data()["todos"], "keep")[0])

    def test_recursive_remove_prunes_dependencies_on_removed_subtasks(self) -> None:
        self.assertEqual(self.cli("update", "keep", "--add-depends-on", "done-child")[0], 0)
        self.assertEqual(self.cli("remove", "parent", "--recursive")[0], 0)
        self.assertNotIn("depends_on", models.find_task_by_id(self.data()["todos"], "keep")[0])

    def test_remove_prunes_nested_dependencies(self) -> None:
        self.assertEqual(self.cli("remove", "other")[0], 0)
        self.assertEqual(models.find_task_by_id(self.data()["todos"], "child")[0]["depends_on"], ["keep"])


class UpdateTest(CliTestCase):
    """Test update paths and rejections not covered elsewhere."""

    def task(self, task_id: str = "parent") -> dict:
        """Return a task from the fixture file."""
        return models.find_task_by_id(self.data()["todos"], task_id)[0]

    def test_no_updates(self) -> None:
        _, out, _ = self.cli("update", "keep")
        self.assertIn("No updates specified", out)
        self.assertEqual(self.cli("update", "ghost", "--title", "T")[0], 1)

    def test_remove_and_clear_files(self) -> None:
        self.assertEqual(self.cli("update", "parent", "--remove-file", "src/c.py")[0], 0)
        self.assertEqual([f["path"] for f in self.task()["files"]], ["src/a.py"])
        self.assertEqual(self.cli("update", "parent", "--clear-files", "--add-file", "x.py:create")[0], 0)
        self.assertEqual(self.task()["files"], [{"path": "x.py", "op": "create"}])
        self.assertEqual(self.cli("update", "parent", "--remove-file", "x.py")[0], 0)
        self.assertNotIn("files", self.task())

    def test_edit_second_file_entry_and_no_op_clear(self) -> None:
        self.assertEqual(self.cli("update", "parent", "--file-reason", "src/c.py=Read it")[0], 0)
        self.assertEqual(self.task()["files"][1]["reason"], "Read it")
        _, out, _ = self.cli("update", "parent", "--file-renamed-to", "src/c.py=")
        self.assertIn("No updates specified", out)

    def test_add_existing_list_item_is_kept_once(self) -> None:
        self.assertEqual(self.cli("update", "parent", "--add-tags", "a", "b")[0], 0)
        self.assertEqual(self.task()["tags"], ["a", "b"])

    def test_file_rejections(self) -> None:
        for argv in (["--add-file", "no-op"], ["--add-file", "a.py:move"], ["--add-file", "src/a.py:read"],
                     ["--file-reason", "no-equals"], ["--file-op", "src/a.py=move"]):
            self.assert_unchanged(self.cli("update", "parent", *argv)[0])

    def test_assignee_rejections(self) -> None:
        agent_with_name = ["--assignee-kind", "agent", "--agent-type", "x", "--assignee-name", "Bob"]
        for argv in (["--assignee-kind", "agent"], agent_with_name):
            self.assert_unchanged(self.cli("update", "keep", *argv)[0])
        self.assert_unchanged(self.cli("update", "keep", "--assignee-name", "Bob", "--agent-type", "x")[0])

    def test_assignee_edits(self) -> None:
        self.assertEqual(self.cli("update", "keep", "--assignee-kind", "human", "--assignee-name", "Ann")[0], 0)
        self.assertEqual(self.cli("update", "keep", "--assignee-name", "")[0], 0)
        self.assertEqual(self.task("keep")["assignee"], {"kind": "human"})
        self.assertEqual(self.cli("update", "keep", "--clear-assignee")[0], 0)
        self.assertNotIn("assignee", self.task("keep"))
        _, out, _ = self.cli("update", "keep", "--clear-assignee")
        self.assertIn("No updates specified", out)

    def test_clear_missing_field_is_no_op(self) -> None:
        _, out, _ = self.cli("update", "keep", "--description", "")
        self.assertIn("No updates specified", out)

    def test_list_field_remove_all_and_clear(self) -> None:
        self.assertEqual(self.cli("update", "parent", "--remove-tags", "a")[0], 0)
        self.assertNotIn("tags", self.task())
        self.assertEqual(self.cli("update", "parent", "--clear-acceptance-criteria")[0], 0)
        self.assertNotIn("acceptance_criteria", self.task())

    def test_rename_rewrites_nested_dependencies(self) -> None:
        self.assertEqual(self.cli("update", "other", "--new-id", "renamed")[0], 0)
        self.assertEqual(self.task("child")["depends_on"], ["renamed", "keep"])

    def test_rename_rejects_existing_id(self) -> None:
        self.assert_unchanged(self.cli("update", "keep", "--new-id", "parent")[0])


class WriteFailureTest(CliTestCase):
    """Test that commands report a failed write and print no success message."""

    def test_commands_return_write_failure(self) -> None:
        for argv in (["add", "T"], ["remove", "keep"], ["update", "keep", "--title", "T"], ["move", "child", "--root"],
                     ["clean"], ["meta", "--title", "T"]):
            with mock.patch.object(io_ops, "dump_yaml", side_effect=OSError("disk full")):
                code, out, err = self.cli(*argv)
            self.assertEqual(code, 1, argv)
            self.assertIn("Error writing file: disk full", err, argv)
            self.assertNotRegex(out, r"^(Added|Removed|Updated|Moved)", argv)

    def test_init_write_failure(self) -> None:
        new = self.path.with_name("new.yaml")
        with mock.patch.object(io_ops, "dump_yaml", side_effect=OSError("disk full")):
            with self.assertRaises(errors.WriteError):
                basic_commands.init_file(new, None)

    def test_atomic_write_failure_keeps_original(self) -> None:
        with mock.patch("os.replace", side_effect=OSError("disk full")):
            with self.assertRaisesRegex(errors.WriteError, "disk full"):
                io_ops.write_data(self.data(), self.path)
        self.assertEqual(self.path.read_text(encoding="utf-8"), self.original)
        self.assertEqual(sorted(p.name for p in self.path.parent.iterdir()), ["todos.yaml", "todos.yaml.lock"])


class StandardLibraryOnlyTest(unittest.TestCase):
    """The CLI runs with third-party YAML and schema packages unavailable."""

    def test_cli_runs_without_third_party_packages(self) -> None:
        blocker = "import sys; sys.modules.update({'ruamel': None, 'ruamel.yaml': None, 'jsonschema': None}); "
        script = str(SCRIPTS / "todos.py")
        runner = f"import runpy; sys.argv = ['todos.py', '--help']; runpy.run_path({script!r}, run_name='__main__')"
        result = subprocess.run([sys.executable, "-I", "-c", blocker + runner],
                                capture_output=True, text=True, check=False)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("init", result.stdout)


class HelperTest(unittest.TestCase):
    """Test small helpers directly."""

    def test_parse_datetime_rejects_other_values(self) -> None:
        self.assertIsNone(models.parse_datetime(42))
        self.assertIsNone(models.parse_datetime("not a date"))

    def test_collect_ids_skips_tasks_without_id(self) -> None:
        tasks = [{"title": "x", "subtasks": [{"id": "a", "title": "a"}]}]
        self.assertEqual(models.collect_all_ids(tasks), {"a"})

    def test_set_or_clear_missing_key(self) -> None:
        target: dict = {}
        self.assertIsNone(mutations.set_or_clear(target, "k", ""))

    def test_build_assignee_without_flags(self) -> None:
        self.assertIsNone(mutations.build_assignee(argparse.Namespace(), {"kind": "human"}))

    def test_list_without_status_skips_closed_parents(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "todos.yaml"
            path.write_text("todos:\n  - id: p\n    title: P\n    status: done\n    subtasks:\n"
                            "      - id: c\n        title: C\n", encoding="utf-8")
            out = io.StringIO()
            with contextlib.redirect_stdout(out):
                list_show.list_todos(path, "all")
            self.assertIn("No open todos found", out.getvalue())


class CheckedWriteTest(CliTestCase):
    """Every board write goes through the checked writer: parse back, rename, keep the last good copy (R-FLEET-066)."""

    def good(self) -> Path:
        return io_ops.yaml_lite.checked.good_path(self.path)

    def test_a_write_keeps_the_board_just_written_as_the_last_good_copy(self) -> None:
        self.assertEqual(self.cli("update", "parent", "--status", "in_progress")[0], 0)
        self.assertIn("in_progress", self.path.read_text(encoding="utf-8"))
        self.assertEqual(self.good().read_text(encoding="utf-8"), self.path.read_text(encoding="utf-8"))

    def test_a_write_that_does_not_parse_back_leaves_the_board_unchanged(self) -> None:
        before = self.path.read_text(encoding="utf-8")
        with mock.patch.object(io_ops.yaml_lite.checked, "loads", return_value={}):
            code, _, err = self.cli("update", "parent", "--status", "in_progress")
        self.assertEqual(code, 1)
        self.assertIn("Error writing file", err)
        self.assertEqual(self.path.read_text(encoding="utf-8"), before)

    def test_dump_yaml_uses_the_checked_writer(self) -> None:
        io_ops.dump_yaml(self.data(), self.path)
        self.assertEqual(self.good().read_text(encoding="utf-8"), self.path.read_text(encoding="utf-8"))


if __name__ == "__main__":
    unittest.main()

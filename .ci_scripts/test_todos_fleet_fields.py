#!/usr/bin/env python3
"""Tests for the fleet task fields: the pool tag, repos, and the lands-together marker."""

from __future__ import annotations

import contextlib
import io
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import scratch_env

scratch_env.isolate()

SCRIPTS = Path(__file__).parent.parent / "skills" / "task-management" / "scripts"
sys.path.insert(0, str(SCRIPTS))

import todos  # noqa: E402

from todos_lib import io_ops  # noqa: E402

EXAMPLE = SCRIPTS.parent / "assets" / "todos-example.yaml"

# A todos file as ruamel.yaml wrote it, with a comment and indentless sequences.
RUAMEL_FILE = """meta:
  title: Fleet
  created: '2026-12-01T00:00:00+00:00'
  updated: '2026-12-01T00:00:00+00:00'
todos:
# pool work
- id: docs
  title: Tidy docs
  tags:
  - pool
  created: '2026-12-01T00:00:00+00:00'
- id: busy
  title: Assigned pool unit
  assignee:
    kind: agent
    agent_type: coder
  tags:
  - pool
"""


class FleetFieldsTest(unittest.TestCase):
    def setUp(self) -> None:
        self._tempdir = tempfile.TemporaryDirectory()
        self.addCleanup(self._tempdir.cleanup)
        self.path = Path(self._tempdir.name) / "todos.yaml"
        self.path.write_text(RUAMEL_FILE, encoding="utf-8")

    def cli(self, *argv: str) -> tuple[int, str]:
        out, err = io.StringIO(), io.StringIO()
        args = ["todos.py", *argv, "--file", str(self.path)]
        with mock.patch.object(sys, "argv", args), contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = todos.main()
        return code, out.getvalue() + err.getvalue()

    def task(self, task_id: str) -> dict:
        return next(t for t in io_ops.load_yaml(self.path)["todos"] if t["id"] == task_id)

    def test_add_with_repos_pool_tag_and_lands_together(self) -> None:
        code, out = self.cli("add", "Cross repo", "--id", "x", "--repo", "api", "web", "--tag", "pool",
                             "--lands-together")
        self.assertEqual(code, 0, out)
        self.assertEqual(self.task("x")["repos"], ["api", "web"])
        self.assertEqual(self.task("x")["tags"], ["pool"])
        self.assertIs(self.task("x")["lands_together"], True)
        text = self.path.read_text(encoding="utf-8")
        self.assertIn("  tags:\n  - pool\n  repos:\n  - api\n  - web\n  lands_together: true\n", text)
        self.assertIn("todos:\n# pool work\n- id: docs\n", text)

    def test_update_repos_and_lands_together(self) -> None:
        self.assertEqual(self.cli("update", "docs", "--add-repo", "api", "web", "--lands-together")[0], 0)
        self.assertEqual(self.cli("update", "docs", "--remove-repos", "web")[0], 0)
        self.assertEqual(self.task("docs")["repos"], ["api"])
        code, out = self.cli("update", "docs", "--no-lands-together", "--clear-repos")
        self.assertEqual(code, 0)
        self.assertIn("lands_together removed", out)
        self.assertNotIn("repos", self.task("docs"))
        self.assertNotIn("lands_together", self.task("docs"))
        self.assertEqual(self.cli("update", "docs", "--no-lands-together")[1], "No updates specified\n")

    def test_lands_together_is_not_set_twice(self) -> None:
        self.cli("update", "docs", "--lands-together")
        self.assertEqual(self.cli("update", "docs", "--lands-together")[1], "No updates specified\n")

    def test_unstarted_pool_units_are_open_unassigned_pool_tasks(self) -> None:
        self.cli("add", "Done pool unit", "--id", "old", "--tag", "pool", "--status", "done")
        code, out = self.cli("list", "unassigned", "--tag", "pool")
        self.assertEqual(code, 0)
        self.assertIn(" docs ", out)
        self.assertNotIn("busy", out)
        self.assertNotIn(" old ", out)
        self.assertIn("tag=pool", out)

    def test_list_and_show_by_repo(self) -> None:
        self.cli("update", "busy", "--add-repo", "api", "--lands-together")
        code, out = self.cli("list", "--repo", "api")
        self.assertEqual(code, 0)
        self.assertIn("busy", out)
        self.assertNotIn("docs", out)
        self.assertIn("repo=api", out)
        out = self.cli("show", "busy")[1]
        self.assertIn("Repos: api", out)
        self.assertIn("Lands together: Yes", out)

    def test_schema_rejects_bad_field_values(self) -> None:
        data = io_ops.load_yaml(self.path)
        for field, value in (("lands_together", "yes"), ("repos", ["a", "a"]), ("repos", [""])):
            with self.subTest(field=field, value=value):
                data["todos"][0][field] = value
                with self.assertRaises(ValueError):
                    io_ops.validate_schema(data, io_ops.SCHEMA_PATH)
                del data["todos"][0][field]


class ExistingFilesTest(unittest.TestCase):
    def test_existing_files_load_and_write_back_unchanged(self) -> None:
        for source in (EXAMPLE.read_text(encoding="utf-8"), RUAMEL_FILE):
            with tempfile.TemporaryDirectory() as temp, self.subTest(source=source[:30]):
                path = Path(temp) / "todos.yaml"
                path.write_text(source, encoding="utf-8")
                self.assertEqual(io_ops.write_data(io_ops.load_yaml(path), path), 0)
                self.assertEqual(path.read_text(encoding="utf-8"), source)

    def test_non_mapping_file_is_an_error(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp) / "todos.yaml"
            path.write_text("- a\n", encoding="utf-8")
            with contextlib.redirect_stderr(io.StringIO()) as err:
                self.assertEqual(todos.list_todos(path, "all"), 1)
            self.assertIn("must hold a YAML mapping", err.getvalue())


# A hand-edited todos file with inline lists and mappings.
FLOW_FILE = """todos:
  - id: a
    title: A
    assignee: {kind: human, name: Ann}
    tags: [pool, 'x, y']
"""


class FlowRepairTest(unittest.TestCase):
    def setUp(self) -> None:
        self._tempdir = tempfile.TemporaryDirectory()
        self.addCleanup(self._tempdir.cleanup)
        self.path = Path(self._tempdir.name) / "todos.yaml"
        self.path.write_text(FLOW_FILE, encoding="utf-8")

    def cli(self, *argv: str) -> tuple[int, str, str]:
        out, err = io.StringIO(), io.StringIO()
        args = ["todos.py", *argv, "--file", str(self.path)]
        with mock.patch.object(sys, "argv", args), contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = todos.main()
        return code, out.getvalue(), err.getvalue()

    def test_an_explicit_update_repairs_the_file_and_reports_each_repair(self) -> None:
        code, out, err = self.cli("update", "a", "--priority", "high")
        self.assertEqual(code, 0)
        self.assertIn("a", out)
        lines = err.splitlines()
        self.assertEqual(len(lines), 3, err)
        self.assertTrue(all(line.startswith(f"Note: repaired {self.path}: rewrote the inline collection at line ")
                            for line in lines[:2]))
        self.assertTrue(lines[2].startswith("Note: saved the original as "))
        text = self.path.read_text(encoding="utf-8")
        self.assertIn("    tags:\n      - pool\n      - x, y\n", text)
        self.assertIn("    assignee:\n      kind: human\n      name: Ann\n", text)
        self.assertEqual(self.cli("show", "a")[2], "")

    def test_dry_run_reports_what_it_would_repair_and_writes_nothing(self) -> None:
        err = self.cli("update", "a", "--priority", "high", "--dry-run")[2]
        self.assertIn(f"Note: would repair {self.path}: rewrote the inline collection", err)
        self.assertNotIn("saved the original", err)
        self.assertEqual(self.path.read_text(encoding="utf-8"), FLOW_FILE)


if __name__ == "__main__":
    unittest.main()

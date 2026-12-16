#!/usr/bin/env python3
"""Offline tests for python_quality_gate.py."""

from __future__ import annotations

import contextlib
import io
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import python_quality_gate
from python_quality_gate import uncovered_python_paths

ROOTS = [".ci_scripts", "scripts", "skills"]


class PythonQualityGateTest(unittest.TestCase):
    def test_owned_roots_cover_helpers_tests_and_installer_scripts(self) -> None:
        paths = [
            ".ci_scripts/generate_agents.py",
            ".ci_scripts/test_generate_agents.py",
            "scripts/install_settings.py",
        ]
        self.assertEqual(uncovered_python_paths(paths, ROOTS), [])

    def test_python_outside_the_owned_roots_is_rejected(self) -> None:
        paths = ["tools/new_gate.py", "setup.py", "scripts_extra/x.py"]
        self.assertEqual(uncovered_python_paths(paths, ROOTS), ["scripts_extra/x.py", "setup.py", "tools/new_gate.py"])

    def test_an_extra_root_covers_its_files(self) -> None:
        paths = ["extra/tool/x.py", "extra/other.py"]
        self.assertEqual(uncovered_python_paths(paths, [*ROOTS, "extra/tool"]), ["extra/other.py"])


class PythonQualityGateMainTest(unittest.TestCase):
    def setUp(self) -> None:
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.base = Path(temp.name)
        (self.base / ".ci_scripts").mkdir()
        (self.base / "extra").mkdir()
        (self.base / "justfile").write_text('python_roots := ".ci_scripts"\n', encoding="utf-8")
        script = self.base / ".ci_scripts" / "python_quality_gate.py"
        patcher = mock.patch.object(python_quality_gate, "__file__", str(script))
        patcher.start()
        self.addCleanup(patcher.stop)

    def run_main(self, tracked: list[str]) -> tuple[int, str, str]:
        out, err = io.StringIO(), io.StringIO()
        with mock.patch.object(python_quality_gate, "tracked_python_paths", return_value=tracked), \
                contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = python_quality_gate.main()
        return code, out.getvalue(), err.getvalue()

    def test_roots_come_from_the_justfile_and_the_extras_file(self) -> None:
        (self.base / ".ci_scripts/extra_python_roots").write_text("extra\n", encoding="utf-8")
        code, out, _ = self.run_main([".ci_scripts/a.py", "extra/b.py"])
        self.assertEqual(code, 0)
        self.assertIn("Python quality roots: .ci_scripts, extra ", out)

    def test_a_file_outside_the_roots_fails(self) -> None:
        code, _, err = self.run_main(["extra/b.py"])
        self.assertEqual(code, 1)
        self.assertIn("  extra/b.py", err)

    def test_missing_git_fails_with_a_message(self) -> None:
        err = io.StringIO()
        with mock.patch.object(python_quality_gate.subprocess, "run", side_effect=FileNotFoundError("git")), \
                contextlib.redirect_stderr(err):
            self.assertEqual(python_quality_gate.main(), 1)
        self.assertIn("cannot run git", err.getvalue())

    def test_a_missing_extra_root_fails_naming_it(self) -> None:
        (self.base / ".ci_scripts/extra_python_roots").write_text("gone\n", encoding="utf-8")
        code, _, err = self.run_main([])
        self.assertEqual(code, 1)
        self.assertIn("gone", err)


if __name__ == "__main__":
    unittest.main()

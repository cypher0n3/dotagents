#!/usr/bin/env python3
"""Offline tests for python_quality_gate.py."""

from __future__ import annotations

import contextlib
import io
import subprocess
import unittest
from unittest import mock

import python_quality_gate
from python_quality_gate import scripts_without_exec_bit, uncovered_python_paths
from scratch_env import make_temp_dir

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


class ExecBitTest(unittest.TestCase):
    STARTS = {"run.sh": b"#!", "lib.py": b"\"\"", "tool.py": b"#!", "empty": b""}

    def test_only_plain_files_that_start_with_a_shebang_are_reported(self) -> None:
        entries = [("100644", "tool.py"), ("100644", "run.sh"), ("100644", "lib.py"), ("100644", "empty"),
                   ("100755", "tool.py"), ("120000", "run.sh")]
        self.assertEqual(scripts_without_exec_bit(entries, self.STARTS.__getitem__), ["run.sh", "tool.py"])

    def test_executable_scripts_pass(self) -> None:
        self.assertEqual(scripts_without_exec_bit([("100755", "run.sh")], self.STARTS.__getitem__), [])


class ExecBitRepositoryTest(unittest.TestCase):
    """Runs the check against a real throwaway Git repository."""

    def setUp(self) -> None:
        self.base = make_temp_dir(self)
        subprocess.run(["git", "init", "-q"], cwd=self.base, check=True)
        (self.base / "run.sh").write_text("#!/bin/sh\necho hi\n", encoding="utf-8")
        (self.base / "notes.md").write_text("# notes\n", encoding="utf-8")
        subprocess.run(["git", "add", "run.sh", "notes.md"], cwd=self.base, check=True)
        subprocess.run(["git", "update-index", "--chmod=-x", "run.sh"], cwd=self.base, check=True)

    def check(self) -> tuple[int, str, str]:
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = python_quality_gate.check_exec_bits(self.base)
        return code, out.getvalue(), err.getvalue()

    def test_a_script_without_the_bit_fails_naming_it_and_the_fix(self) -> None:
        code, _, err = self.check()
        self.assertEqual(code, 1)
        self.assertIn("  run.sh\n", err)
        self.assertNotIn("notes.md", err)
        self.assertIn("git update-index --chmod=+x", err)

    def test_setting_the_bit_passes(self) -> None:
        subprocess.run(["git", "update-index", "--chmod=+x", "run.sh"], cwd=self.base, check=True)
        code, out, _ = self.check()
        self.assertEqual(code, 0)
        self.assertIn("mode 100755", out)

    def test_a_tracked_file_missing_from_the_work_tree_is_skipped(self) -> None:
        (self.base / "run.sh").unlink()
        self.assertEqual(self.check()[0], 0)

    def test_without_git_it_fails_with_a_message(self) -> None:
        with mock.patch.object(python_quality_gate.subprocess, "run", side_effect=FileNotFoundError("git")):
            code, _, err = self.check()
        self.assertEqual(code, 1)
        self.assertIn("cannot list tracked files", err)


class PythonQualityGateMainTest(unittest.TestCase):
    def setUp(self) -> None:
        self.base = make_temp_dir(self)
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
                mock.patch.object(python_quality_gate, "tracked_modes", return_value=[]), \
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

    def test_a_script_without_the_bit_fails_main_even_when_the_roots_pass(self) -> None:
        (self.base / ".ci_scripts/a.py").write_text("#!/usr/bin/env python3\n", encoding="utf-8")
        out, err = io.StringIO(), io.StringIO()
        plain = [("100644", ".ci_scripts/a.py")]
        with mock.patch.object(python_quality_gate, "tracked_python_paths", return_value=[".ci_scripts/a.py"]), \
                mock.patch.object(python_quality_gate, "tracked_modes", return_value=plain), \
                contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = python_quality_gate.main()
        self.assertEqual(code, 1)
        self.assertIn("all tracked Python files covered", out.getvalue())
        self.assertIn("  .ci_scripts/a.py", err.getvalue())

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

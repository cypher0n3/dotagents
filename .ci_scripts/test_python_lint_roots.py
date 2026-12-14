#!/usr/bin/env python3
"""Tests for python_lint_roots.py, which keeps skills/synced and untracked skills out and adds extra roots."""

from __future__ import annotations

import contextlib
import io
import os
import re
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from git_test_support import scrubbed_os_environ
import python_lint_roots


class LintRootsTests(unittest.TestCase):
    def setUp(self) -> None:
        patcher = scrubbed_os_environ()
        patcher.start()
        self.addCleanup(patcher.stop)
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.base = Path(temp.name).resolve()
        for path in ("scripts", "skills/alpha/scripts", "skills/_lib", "skills/synced/vendor", "outside"):
            (self.base / path).mkdir(parents=True)
        (self.base / "skills/README.md").write_text("# Skills\n", encoding="utf-8")
        (self.base / "skills/alpha/scripts/ok.py").write_text("VALUE = 1\n", encoding="utf-8")
        (self.base / "skills/synced/vendor/broken.py").write_text("def broken(:\n", encoding="utf-8")
        (self.base / "skills/_lib/__init__.py").write_text("", encoding="utf-8")
        subprocess.run(["git", "init", "-q", str(self.base)], check=True)
        subprocess.run(["git", "-C", str(self.base), "add", "skills/README.md", "skills/alpha", "skills/_lib"],
                       check=True)
        (self.base / "skills/omarchy-tool").symlink_to(self.base / "outside", target_is_directory=True)
        (self.base / "skills/copied").mkdir()

    def test_skills_root_expands_to_tracked_entries_without_synced(self) -> None:
        self.assertEqual(python_lint_roots.lint_paths(["scripts", "skills"], self.base),
                         ["scripts", "skills/_lib", "skills/alpha"])

    def test_main_prints_one_path_per_line(self) -> None:
        out = io.StringIO()
        cwd = Path.cwd()
        os.chdir(self.base)
        self.addCleanup(os.chdir, cwd)
        with contextlib.redirect_stdout(out):
            self.assertEqual(python_lint_roots.main(["skills"]), 0)
        self.assertEqual(out.getvalue(), "skills/_lib\nskills/alpha\n")

    def test_compiling_the_printed_paths_ignores_a_broken_synced_file(self) -> None:
        paths = python_lint_roots.lint_paths(["skills"], self.base)
        ok = subprocess.run([sys.executable, "-m", "compileall", "-q", *paths], cwd=self.base,
                            capture_output=True, check=False)
        self.assertEqual(ok.returncode, 0, ok.stdout)
        broken = subprocess.run([sys.executable, "-m", "compileall", "-q", "skills"], cwd=self.base,
                                capture_output=True, check=False)
        self.assertNotEqual(broken.returncode, 0, "the synced file must break a check that walks all of skills/")


class ExtraRootsTests(unittest.TestCase):
    def setUp(self) -> None:
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.base = Path(temp.name).resolve()
        for path in (".ci_scripts", "scripts", "extra/tool"):
            (self.base / path).mkdir(parents=True)
        (self.base / "justfile").write_text('root := "."\npython_roots := ".ci_scripts scripts"\n', encoding="utf-8")

    def write_extras(self, text: str) -> None:
        (self.base / python_lint_roots.EXTRA_ROOTS_FILE).write_text(text, encoding="utf-8")

    def test_missing_file_means_no_extras(self) -> None:
        self.assertEqual(python_lint_roots.extra_roots(self.base), [])
        self.assertEqual(python_lint_roots.owned_roots(self.base), [".ci_scripts", "scripts"])

    def test_comments_and_blank_lines_are_ignored(self) -> None:
        self.write_extras("# private roots\n\nextra/tool  # inbox scripts\n   \n")
        self.assertEqual(python_lint_roots.extra_roots(self.base), ["extra/tool"])
        self.assertEqual(python_lint_roots.owned_roots(self.base), [".ci_scripts", "scripts", "extra/tool"])

    def test_a_listed_root_that_does_not_exist_is_an_error_naming_it(self) -> None:
        self.write_extras("extra/tool\nextra/gone\n")
        with self.assertRaisesRegex(ValueError, "extra/gone"):
            python_lint_roots.extra_roots(self.base)

    def test_a_trailing_slash_is_dropped(self) -> None:
        self.write_extras("extra/tool/\n")
        self.assertEqual(python_lint_roots.extra_roots(self.base), ["extra/tool"])

    def test_entries_outside_the_repository_are_errors_naming_them(self) -> None:
        (self.base / "extra/out").symlink_to(self.base.parent, target_is_directory=True)
        for entry in ("/etc", "../", "extra/../..", "extra/out"):
            with self.subTest(entry=entry):
                self.write_extras(entry + "\n")
                with self.assertRaisesRegex(ValueError, f"lists {re.escape(entry)}, which is outside"):
                    python_lint_roots.extra_roots(self.base)

    def test_justfile_without_python_roots_is_an_error(self) -> None:
        (self.base / "justfile").write_text("default:\n", encoding="utf-8")
        with self.assertRaisesRegex(ValueError, "python_roots"):
            python_lint_roots.owned_roots(self.base)

    def run_main(self, argv: list[str]) -> tuple[int, str, str]:
        out, err = io.StringIO(), io.StringIO()
        cwd = Path.cwd()
        os.chdir(self.base)
        self.addCleanup(os.chdir, cwd)
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = python_lint_roots.main(argv)
        return code, out.getvalue(), err.getvalue()

    def test_main_appends_the_extra_roots(self) -> None:
        self.write_extras("extra/tool\n")
        self.assertEqual(self.run_main(["scripts"]), (0, "scripts\nextra/tool\n", ""))

    def test_main_fails_on_a_missing_extra_root(self) -> None:
        self.write_extras("extra/gone\n")
        code, out, err = self.run_main(["scripts"])
        self.assertEqual((code, out), (1, ""))
        self.assertIn("extra/gone", err)

    def test_the_repository_roots_match_the_justfile(self) -> None:
        repo = Path(__file__).resolve().parents[1]
        self.assertEqual(python_lint_roots.owned_roots(repo)[:3], [".ci_scripts", "scripts", "skills"])


if __name__ == "__main__":
    unittest.main()

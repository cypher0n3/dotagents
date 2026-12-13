#!/usr/bin/env python3
"""Tests for python_lint_roots.py, which keeps skills/synced out of the Python checks."""

from __future__ import annotations

import contextlib
import io
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

import python_lint_roots


class LintRootsTests(unittest.TestCase):
    def setUp(self) -> None:
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.base = Path(temp.name).resolve()
        for path in ("scripts", "skills/alpha/scripts", "skills/_lib", "skills/synced/vendor", "outside"):
            (self.base / path).mkdir(parents=True)
        (self.base / "skills/README.md").write_text("# Skills\n", encoding="utf-8")
        (self.base / "skills/alpha/scripts/ok.py").write_text("VALUE = 1\n", encoding="utf-8")
        (self.base / "skills/synced/vendor/broken.py").write_text("def broken(:\n", encoding="utf-8")
        (self.base / "skills/omarchy-tool").symlink_to(self.base / "outside", target_is_directory=True)

    def test_skills_root_expands_without_synced_or_links(self) -> None:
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


if __name__ == "__main__":
    unittest.main()

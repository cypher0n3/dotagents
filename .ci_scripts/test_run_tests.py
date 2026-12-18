#!/usr/bin/env python3
"""Tests for run_tests.py, the parallel test runner and its split of modules between the two CI jobs."""

from __future__ import annotations

import contextlib
import io
import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import run_tests

PASSING = "import unittest\nclass T(unittest.TestCase):\n    def test_one(self):\n        pass\n"
FAILING = ("import unittest\nclass T(unittest.TestCase):\n    def test_one(self):\n"
           "        print('failure detail')\n        self.fail('boom')\n    def test_two(self):\n        pass\n")
SKIPPING = ("import unittest\nclass T(unittest.TestCase):\n    def test_one(self):\n"
            "        self.skipTest('no tool')\n    def test_two(self):\n        pass\n")
SUBSET = ("import os, unittest\nclass T(unittest.TestCase):\n    def test_subset(self):\n"
          f"        self.assertEqual(os.environ['{run_tests.SUBSET_ENV}'], 'main')\n")


class PartitionTests(unittest.TestCase):
    def test_every_module_here_runs_in_exactly_one_ci_job(self) -> None:
        modules = run_tests.discover(run_tests.HERE)
        subsets = run_tests.partition(modules, run_tests.REAL_HERDR_MODULES)
        self.assertIn("test_run_tests", subsets[run_tests.MAIN])
        for module in modules:
            with self.subTest(module=module):
                jobs = [name for name in (run_tests.MAIN, run_tests.REAL_HERDR) if module in subsets[name]]
                self.assertEqual(len(jobs), 1)
        self.assertEqual(sorted(subsets[run_tests.MAIN] + subsets[run_tests.REAL_HERDR]), subsets["all"])
        self.assertEqual(set(subsets[run_tests.REAL_HERDR]), run_tests.REAL_HERDR_MODULES)

    def test_a_listed_module_that_does_not_exist_is_an_error(self) -> None:
        with self.assertRaisesRegex(ValueError, "do not exist: test_gone"):
            run_tests.partition(["test_a"], frozenset({"test_a", "test_gone"}))

    def test_discover_leaves_out_the_powershell_installer_tests(self) -> None:
        with tempfile.TemporaryDirectory() as name:
            folder = Path(name)
            for stem in ("test_b", "test_a", "test_install_powershell_links", "helper"):
                (folder / (stem + ".py")).write_text("", encoding="utf-8")
            self.assertEqual(run_tests.discover(folder), ["test_a", "test_b"])

    def test_schedule_starts_real_herdr_modules_then_the_largest_files(self) -> None:
        with tempfile.TemporaryDirectory() as name:
            folder = Path(name)
            for stem, size in (("test_small", 1), ("test_large", 9), ("test_herdr", 1), ("test_same", 1)):
                (folder / (stem + ".py")).write_text("#" * size, encoding="utf-8")
            order = run_tests.schedule(["test_small", "test_same", "test_large", "test_herdr"], folder,
                                       frozenset({"test_herdr"}))
            self.assertEqual(order, ["test_herdr", "test_large", "test_same", "test_small"])


class JobCountTests(unittest.TestCase):
    def test_default_is_the_usable_cpu_count(self) -> None:
        with mock.patch.object(run_tests, "usable_cpus", return_value=7):
            self.assertEqual(run_tests.job_count({}), 7)
            self.assertEqual(run_tests.job_count({run_tests.JOBS_ENV: " "}), 7)

    def test_usable_cpus_prefers_the_process_count_and_falls_back(self) -> None:
        with mock.patch.object(os, "process_cpu_count", create=True, return_value=3):
            self.assertEqual(run_tests.usable_cpus(), 3)
        with mock.patch.object(os, "process_cpu_count", create=True, return_value=None):
            self.assertEqual(run_tests.usable_cpus(), 1)
        with mock.patch.object(os, "process_cpu_count", None, create=True), \
                mock.patch.object(os, "sched_getaffinity", create=True, return_value={0, 1}):
            self.assertEqual(run_tests.usable_cpus(), 2)
        with mock.patch.object(os, "process_cpu_count", None, create=True), \
                mock.patch.object(os, "sched_getaffinity", None, create=True), \
                mock.patch.object(os, "cpu_count", return_value=None):
            self.assertEqual(run_tests.usable_cpus(), 1)

    def test_a_positive_integer_is_used(self) -> None:
        self.assertEqual(run_tests.job_count({run_tests.JOBS_ENV: " 3 "}), 3)

    def test_anything_else_is_an_error(self) -> None:
        for value in ("0", "-2", "two", "1.5"):
            with self.subTest(value=value):
                with self.assertRaisesRegex(ValueError, "must be a positive integer"):
                    run_tests.job_count({run_tests.JOBS_ENV: value})


class OutcomeTests(unittest.TestCase):
    def test_counts_come_from_the_closing_lines(self) -> None:
        output = "s.\n---\nRan 12 tests in 0.1s\n\nFAILED (failures=1, skipped=3)\n"
        outcome = run_tests.Outcome("test_a", 1, output, 0.1)
        self.assertEqual((outcome.tests, outcome.skipped), (12, 3))
        later = run_tests.Outcome("test_a", 0, output + "\nRan 1 test in 0.0s\n\nOK\nwarning at exit\n", 0.1)
        self.assertEqual((later.tests, later.skipped), (1, 0))

    def test_output_without_a_summary_counts_nothing(self) -> None:
        outcome = run_tests.Outcome("test_a", 1, "ImportError: no module\n", 0.1)
        self.assertEqual((outcome.tests, outcome.skipped), (0, 0))


class RunTests(unittest.TestCase):
    def setUp(self) -> None:
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.folder = Path(temporary.name)

    def write(self, **modules: str) -> None:
        for stem, source in modules.items():
            (self.folder / (stem + ".py")).write_text(source, encoding="utf-8")

    def run_modules(self, modules: list[str], env: dict[str, str] | None = None) -> tuple[int, str]:
        out = io.StringIO()
        code = run_tests.run(modules, self.folder, env or dict(os.environ), 2, out)
        return code, out.getvalue()

    def test_passing_modules_print_one_line_each_and_exit_zero(self) -> None:
        self.write(test_a=PASSING, test_b=PASSING)
        code, out = self.run_modules(["test_a", "test_b"])
        self.assertEqual(code, 0)
        self.assertRegex(out, r"(?m)^ok +\d+\.\ds  test_a \(1 tests\)$")
        self.assertRegex(out, r"(?m)^ok +\d+\.\ds  test_b \(1 tests\)$")
        self.assertNotIn("Ran 1 test in", out)
        self.assertRegex(out, r"Ran 2 tests in 2 modules in \d+\.\ds; 0 skipped, 0 modules failed\.\n$")

    def test_a_failing_module_prints_its_whole_output_and_exits_one(self) -> None:
        self.write(test_bad=FAILING, test_good=PASSING)
        code, out = self.run_modules(["test_bad", "test_good"])
        self.assertEqual(code, 1)
        self.assertRegex(out, r"(?m)^FAILED \(exit 1\) +\d+\.\ds  test_bad \(2 tests\)$")
        self.assertIn("failure detail", out)
        self.assertIn("AssertionError: boom", out)
        self.assertIn("0 skipped, 1 modules failed.\nFAILED: test_bad\n", out)

    def test_a_module_that_cannot_import_is_a_failure(self) -> None:
        code, out = self.run_modules(["test_missing"])
        self.assertEqual(code, 1)
        self.assertIn("ModuleNotFoundError: No module named 'test_missing'", out)
        self.assertIn("FAILED: test_missing", out)

    def test_skips_are_shown_with_their_output(self) -> None:
        self.write(test_skip=SKIPPING)
        code, out = self.run_modules(["test_skip"])
        self.assertEqual(code, 0)
        self.assertRegex(out, r"(?m)^ok +\d+\.\ds  test_skip \(2 tests, 1 skipped\)$")
        self.assertIn("OK (skipped=1)", out)
        self.assertIn("; 1 skipped, 0 modules failed.", out)

    def test_main_runs_the_subset_and_tells_each_module_which_it_is(self) -> None:
        self.write(test_plain=SUBSET, test_herdr=FAILING)
        out = io.StringIO()
        with mock.patch.object(run_tests, "REAL_HERDR_MODULES", frozenset({"test_herdr"})), \
                mock.patch.dict(os.environ, {run_tests.JOBS_ENV: "2"}), contextlib.redirect_stdout(out):
            code = run_tests.main(["--subset", "main"], self.folder)
        self.assertEqual(code, 0, out.getvalue())
        self.assertIn("Running 1 test modules (main) with 2 workers.", out.getvalue())
        self.assertIn("test_plain (1 tests)", out.getvalue())
        self.assertNotIn("test_herdr", out.getvalue())

    def test_main_reports_a_bad_setting_or_list_without_running(self) -> None:
        self.write(test_a=PASSING)
        for env, listed, message in (({run_tests.JOBS_ENV: "none"}, frozenset(), "must be a positive integer"),
                                     ({}, frozenset({"test_gone"}), "do not exist: test_gone")):
            with self.subTest(message=message):
                err, out = io.StringIO(), io.StringIO()
                with mock.patch.object(run_tests, "REAL_HERDR_MODULES", listed), \
                        mock.patch.dict(os.environ, env), contextlib.redirect_stderr(err), \
                        contextlib.redirect_stdout(out):
                    self.assertEqual(run_tests.main([], self.folder), 2)
                self.assertIn(message, err.getvalue())
                self.assertEqual(out.getvalue(), "")


if __name__ == "__main__":
    unittest.main()

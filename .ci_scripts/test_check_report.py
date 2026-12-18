#!/usr/bin/env python3
"""Offline tests for the check_report library and the meta check template (docs/draft_specs/meta-repos.md)."""

from __future__ import annotations

import importlib.util
import io
import os
import re
import subprocess
import sys
import tempfile
import unittest
import unittest.mock
from collections.abc import Iterator
from pathlib import Path

from git_test_support import scrubbed_os_environ
from yaml_lite_test_support import LIB, REPO, import_lib

check_report = import_lib("check_report")
SUMMARY_RE = re.compile(r"^Summary: (\d+) errors in (\d+) checks; (\d+) error lines above$")
TEMPLATE = REPO / "skills" / "agent-fleet" / "scripts" / "meta_check_template.py"
GIT = ["git", "-c", "user.name=t", "-c", "user.email=t@t.invalid", "-c", "commit.gpgsign=false"]


class CollectorTest(unittest.TestCase):
    """The collector counts and prints."""

    def test_clean_run(self) -> None:
        out = io.StringIO()
        self.assertEqual(check_report.Collector().finish(out), 0)
        self.assertEqual(out.getvalue(), "Summary: 0 errors in 0 checks; 0 error lines above\n")

    def test_counts_and_tail(self) -> None:
        collector = check_report.Collector()
        collector.warning("slow")
        collector.error("one", check="a")
        collector.error("two\nmore", check="a")
        collector.error("three", check="b")
        collector.error("   ")
        out = io.StringIO()
        self.assertEqual(collector.finish(out), 1)
        lines = out.getvalue().splitlines()
        match = SUMMARY_RE.match(lines[-1])
        if match is None:
            self.fail(f"no summary line in {lines[-1]!r}")
        self.assertEqual(match.groups(), ("3", "2", "4"))
        shown = lines[-(int(match.group(3)) + 1):]
        self.assertEqual(shown[0], "error: [a] one")
        self.assertEqual(shown[2], "  more")
        self.assertEqual(len(shown), 5)
        self.assertEqual(lines[0], "warning: slow")

    def test_unnamed_check(self) -> None:
        collector = check_report.Collector()
        collector.error("x")
        out = io.StringIO()
        collector.finish(out)
        self.assertIn("error: [(unnamed)] x", out.getvalue())


class RunTest(unittest.TestCase):
    """The runner keeps going after a failure."""

    def test_keeps_going(self) -> None:
        collector = check_report.Collector()
        check_report.run_command(collector, "bad", f"{sys.executable} -c 'print(1); raise SystemExit(3)'")
        check_report.run_command(collector, "ok", f"{sys.executable} -c pass")
        check_report.run_command(collector, "missing", "no-such-command-here")
        out = io.StringIO()
        self.assertEqual(collector.finish(out), 1)
        text = out.getvalue()
        self.assertIn("exited 3", text)
        self.assertIn("cannot run", text)
        self.assertIn("Summary: 2 errors in 2 checks;", text)

    def test_parse_json_and_yaml(self) -> None:
        expected = [("lint", "just lint", None)]
        self.assertEqual(check_report.parse_checks('[{"name": "lint", "command": "just lint"}]'), expected)
        self.assertEqual(check_report.parse_checks("- name: lint\n  command: just lint\n"), expected)
        self.assertEqual(
            check_report.parse_checks("- name: lint\n  command: just lint\n  timeout: 7\n"),
            [("lint", "just lint", 7.0)],
        )
        for bad in ('{"a": 1}', '[{"name": "x"}]', "- name: x\nbroken", "- command: x\n  timeout: soon\n"):
            with self.assertRaises(ValueError):
                check_report.parse_checks(bad)

    def test_main_file_and_usage(self) -> None:
        with tempfile.TemporaryDirectory() as folder:
            path = os.path.join(folder, "checks.yaml")
            with open(path, "w", encoding="utf-8") as handle:
                handle.write(f"- name: ok\n  command: {sys.executable} -c pass\n")
            out = io.StringIO()
            with unittest.mock.patch("sys.stdout", out):
                self.assertEqual(check_report.main(["run", "--file", path]), 0)
            self.assertTrue(out.getvalue().startswith("Summary: 0 errors"))
            err = io.StringIO()
            with unittest.mock.patch("sys.stderr", err):
                self.assertEqual(check_report.main(["run"]), 2)
                self.assertEqual(check_report.main([]), 2)
                self.assertEqual(check_report.main(["run", "--file", os.path.join(folder, "none")]), 2)


class RobustRunTest(unittest.TestCase):
    """A hung, noisy, or broken command never ends the run."""

    def test_timeout_records_partial_output_and_continues(self) -> None:
        collector = check_report.Collector()
        hang = f"{sys.executable} -u -c 'import time; print(\"partial\"); time.sleep(30)'"
        check_report.run_command(collector, "hang", hang, timeout=0.5)
        check_report.run_command(collector, "bad", f"{sys.executable} -c 'raise SystemExit(2)'")
        out = io.StringIO()
        collector.finish(out)
        text = out.getvalue()
        self.assertIn("timed out after 0.5s", text)
        self.assertIn("partial", text)
        self.assertIn("exited 2", text)

    def test_passes_timeout_and_closed_stdin(self) -> None:
        done = subprocess.CompletedProcess([], 0, "", "")
        with unittest.mock.patch("subprocess.run", return_value=done) as run:
            check_report.run_command(check_report.Collector(), "x", "true")
            self.assertEqual(run.call_args.kwargs["stdin"], subprocess.DEVNULL)
            self.assertEqual(run.call_args.kwargs["timeout"], check_report.DEFAULT_TIMEOUT)
            check_report.run_command(check_report.Collector(), "x", "true", timeout=3)
            self.assertEqual(run.call_args.kwargs["timeout"], 3)

    def test_undecodable_output_is_replaced(self) -> None:
        collector = check_report.Collector()
        command = f"{sys.executable} -c 'import sys; sys.stdout.buffer.write(bytes([255, 10])); raise SystemExit(1)'"
        check_report.run_command(collector, "bytes", command)
        out = io.StringIO()
        collector.finish(out)
        self.assertIn("exited 1", out.getvalue())
        self.assertIn("\ufffd", out.getvalue())
        self.assertNotIn("cannot run", out.getvalue())

    def test_only_a_parse_failure_or_start_failure_is_not_run(self) -> None:
        collector = check_report.Collector()
        check_report.run_command(collector, "quote", "echo 'unclosed")
        check_report.run_command(collector, "missing", "no-such-command-here")
        out = io.StringIO()
        collector.finish(out)
        self.assertIn("cannot parse `echo 'unclosed`", out.getvalue())
        self.assertIn("cannot run `no-such-command-here`", out.getvalue())

    def test_run_check_catches_and_continues(self) -> None:
        def boom(*_args: object) -> list[str]:
            raise KeyError("missing")

        collector = check_report.Collector()
        self.assertEqual(check_report.run_check(collector, "boom", boom, 1), [])
        self.assertEqual(check_report.run_check(collector, "fine", lambda x: [f"got {x}"], 2), ["got 2"])
        out = io.StringIO()
        collector.finish(out)
        self.assertIn("error: [boom] check raised KeyError: 'missing'", out.getvalue())

    def test_run_check_catches_more_errors_and_generators(self) -> None:
        def undefined(*_args: object) -> list[str]:
            raise NameError("nope")

        def generator(*_args: object) -> Iterator[str]:
            yield "first"
            raise KeyError("late")

        collector = check_report.Collector()
        self.assertEqual(check_report.run_check(collector, "name", undefined), [])
        self.assertEqual(check_report.run_check(collector, "gen", generator), [])
        self.assertEqual(check_report.run_check(collector, "later", lambda: ["still here"]), ["still here"])
        out = io.StringIO()
        collector.finish(out)
        self.assertIn("error: [name] check raised NameError: nope", out.getvalue())
        self.assertIn("error: [gen] check raised KeyError: 'late'", out.getvalue())

    def test_run_check_catches_any_exception_but_not_an_exit(self) -> None:
        class CustomError(Exception):
            """An exception type no fixed list would name."""

        def custom(*_args: object) -> list[str]:
            raise CustomError("odd")

        def leaves(*_args: object) -> list[str]:
            raise SystemExit(3)

        collector = check_report.Collector()
        self.assertEqual(check_report.run_check(collector, "custom", custom), [])
        with self.assertRaises(SystemExit):
            check_report.run_check(collector, "exit", leaves)
        out = io.StringIO()
        collector.finish(out)
        self.assertIn("error: [custom] check raised CustomError: odd (", out.getvalue())
        self.assertIn("test_check_report.py:", out.getvalue())


class CommandLineTest(unittest.TestCase):
    """The command line takes the forgiving forms of cli_tolerance."""

    def run_main(self, *argv: str) -> tuple[int, str]:
        out = io.StringIO()
        with unittest.mock.patch("sys.stdout", out), unittest.mock.patch("sys.stderr", io.StringIO()):
            return check_report.main(list(argv)), out.getvalue()

    def test_equals_form_and_timeout_flag(self) -> None:
        with tempfile.TemporaryDirectory() as folder:
            path = os.path.join(folder, "checks.yaml")
            with open(path, "w", encoding="utf-8") as handle:
                handle.write(f"- name: slow\n  command: {sys.executable} -c 'import time; time.sleep(30)'\n")
                handle.write(f"- name: set\n  command: {sys.executable} -c 'import time; time.sleep(30)'\n")
                handle.write("  timeout: 0.3\n")
            status, text = self.run_main("run", f"--file={path}", "--timeout=0.4")
        self.assertEqual(status, 1)
        self.assertIn("timed out after 0.4s", text)
        self.assertIn("timed out after 0.3s", text)
        self.assertIn("Summary: 2 errors in 2 checks;", text)

    def test_switch_before_the_command(self) -> None:
        status, text = self.run_main("--timeout", "5", "run", "--", f"{sys.executable} -c pass")
        self.assertEqual((status, text), (0, "Summary: 0 errors in 0 checks; 0 error lines above\n"))

    def test_bad_timeout_is_usage_error(self) -> None:
        self.assertEqual(self.run_main("run", "--timeout", "soon", "--", "true")[0], 2)


class TemplateTest(unittest.TestCase):
    """The template checks the meta checkout, the children, and the allowed worktrees only."""

    def load(self, layout: str):
        spec = importlib.util.spec_from_file_location("meta_check_template", TEMPLATE)
        module = importlib.util.module_from_spec(spec)
        with unittest.mock.patch.dict(os.environ, {"DOTAGENTS_SKILLS_LIB": str(LIB)}):
            spec.loader.exec_module(module)
        module.LAYOUT = layout
        return module

    def git(self, cwd: Path, *args: str) -> None:
        subprocess.run([*GIT, *args], cwd=cwd, check=True, capture_output=True)

    def test_layouts(self) -> None:
        with scrubbed_os_environ(), tempfile.TemporaryDirectory() as folder:
            top = Path(folder).resolve()
            meta, app = top / "meta", top / "meta" / "app"
            app.mkdir(parents=True)
            self.git(app, "init", "-q", "-b", "main")
            self.git(app, "commit", "-q", "--allow-empty", "-m", "first")
            self.git(meta, "init", "-q", "-b", "main")
            self.git(meta, "config", "-f", ".gitmodules", "submodule.app.path", "app")
            (meta / "meta_conflict.md").write_text("<<<<<<< x\n", encoding="utf-8")
            inside = meta / "app_worktrees" / "w1"
            beside = top / "app_wt-w2"
            stray = meta / "stray"
            for path, branch in ((inside, "b1"), (beside, "b2"), (stray, "b3")):
                self.git(app, "worktree", "add", "-q", "-b", branch, str(path))
            (inside / "bad.md").write_text("<<<<<<< y\n", encoding="utf-8")
            template = self.load("child-worktrees-in-meta")
            self.assertEqual(template.children(meta), [app])
            self.assertEqual(template.worktrees(meta, app), [inside])
            self.assertEqual(template.label(inside, meta), "app_worktrees/w1 (b1)")
            self.assertEqual([p.name for p in template.files(meta)].count("bad.md"), 0)
            self.assertEqual(self.load("siblings").worktrees(meta, app), [beside])
            out = io.StringIO()
            with unittest.mock.patch("sys.stdout", out):
                self.assertEqual(template.main(meta), 1)
            text = out.getvalue()
            self.assertIn("error: [conflict-markers app_worktrees/w1 (b1)] bad.md: merge conflict marker", text)
            self.assertIn("[conflict-markers . (main)] meta_conflict.md", text)
            self.assertNotIn("stray", text)
            self.assertIn("Summary: 2 errors in 2 checks; 2 error lines above", text)

    def test_a_raising_check_does_not_end_the_run(self) -> None:
        with scrubbed_os_environ(), tempfile.TemporaryDirectory() as folder:
            meta = Path(folder).resolve()
            self.git(meta, "init", "-q", "-b", "main")
            template = self.load("child-worktrees-in-meta")

            def boom(_root: Path) -> list[str]:
                raise RuntimeError("broke")

            template.CHECKS = [("boom", boom), ("later", lambda _root: ["later error"])]
            template.COMMANDS = []
            out = io.StringIO()
            with unittest.mock.patch("sys.stdout", out):
                self.assertEqual(template.main(meta), 1)
            self.assertIn("[boom . (main)] check raised RuntimeError: broke", out.getvalue())
            self.assertIn("[later . (main)] later error", out.getvalue())

    def test_command_runs_in_each_root(self) -> None:
        with scrubbed_os_environ(), tempfile.TemporaryDirectory() as folder:
            meta = Path(folder).resolve()
            self.git(meta, "init", "-q", "-b", "main")
            template = self.load("child-worktrees-in-meta")
            template.CHECKS = []
            template.COMMANDS = [("fail", f"{sys.executable} -c 'raise SystemExit(1)'")]
            out = io.StringIO()
            with unittest.mock.patch("sys.stdout", out):
                self.assertEqual(template.main(meta), 1)
            self.assertIn("[fail . (main)]", out.getvalue())


if __name__ == "__main__":
    unittest.main()

#!/usr/bin/env python3
"""Tolerant-CLI tables of decision_log.py, herdr_send.py, and todos.py (docs/specs/cli-tolerance.md, Tool Sections)."""

from __future__ import annotations

import argparse
import contextlib
import importlib
import io
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from decision_log_test_support import ENTRY, LogTestCase, cli
from git_test_support import clean_git_env
from yaml_lite_test_support import REPO, import_lib, yaml_lite
from scratch_env import make_temp_dir

cli_tolerance = import_lib("cli_tolerance")
importlib.import_module("herdr_test_support")
herdr_parser = importlib.import_module("herdr_lib.cli_parser")
sys.path.insert(0, str(REPO / "skills" / "task-management" / "scripts"))
todos_parser = importlib.import_module("todos_lib.cli_parser")
todos = importlib.import_module("todos")


def parsed(parser: argparse.ArgumentParser, argv: list[str]) -> argparse.Namespace:
    """Parse argv tolerantly with stderr captured."""
    with contextlib.redirect_stderr(io.StringIO()):
        return cli_tolerance.parse(parser, argv)


class DecisionLogTableTests(unittest.TestCase):
    def check(self, cases: list[tuple[list[str], str, object]]) -> None:
        for argv, dest, value in cases:
            with self.subTest(argv=argv):
                self.assertEqual(getattr(parsed(cli.build_parser(), argv), dest), value)

    def test_tool_wide_synonyms(self) -> None:
        self.check([(["--path", "p", "list"], "file", Path("p")), (["list", "--log-file", "p"], "file", Path("p")),
                    (["--file", "p", "check", "a"], "file", Path("p"))])

    def test_add_and_promote_synonyms(self) -> None:
        for base in (["add", "Q"], ["promote", "a"]):
            self.check([([*base, "--choice", "x", "--choice", "y"], "option", ["x", "y"]),
                        ([*base, "--why", "w"], "reason", "w"), ([*base, "--recommendation", "b"], "recommend", "b"),
                        ([*base, "--silent-default", "d"], "default", "d"),
                        ([*base, "--due", "24h"], "deadline", "24h")])
        self.check([(["add", "Q", "--asker", "captain"], "requester", "captain")])
        with self.assertRaises(SystemExit):
            parsed(cli.build_parser(), ["promote", "a", "--asker", "captain"])

    def test_answer_synonyms(self) -> None:
        base = ["answer", "a", "--evidence", "e"]
        self.check([([*base, "--choice", "b"], "option", "b"), ([*base, "--chosen", "b"], "option", "b"),
                    (["answer", "a", "--quote", "q"], "evidence", "q"),
                    (["answer", "a", "--words", "q"], "evidence", "q"),
                    ([*base, "--where", "w"], "evidence_where", "w"), ([*base, "--when", "t"], "evidence_when", "t"),
                    ([*base, "--comment", "c"], "note", "c"), ([*base, "--answered-by", "o"], "by", "o"),
                    ([*base, "--ref", "r"], "record", "r")])

    def test_close_and_list_synonyms(self) -> None:
        self.check([(["close", "a", "--why", "w"], "reason", "w"),
                    (["close", "a", "--reason", "w", "--replaced-by", "b"], "superseded_by", "B"),
                    (["list", "--query", "q"], "search", ["q"]), (["list", "--state", "OPEN"], "status", ["open"])])

    def test_letters_fold_and_option_text_does_not(self) -> None:
        self.check([(["add", "Q", "--parent", "a", "--follows", "b"], "parent", "A"),
                    (["add", "Q", "--follows", "b"], "follows", "B"),
                    (["add", "Q", "--option", "left"], "option", ["left"]),
                    (["promote", "log:c"], "letter", "log:C"), (["check", "c"], "letter", "C"),
                    (["archive", "a", "b"], "letters", ["A", "B"]), (["show", "log:12"], "citation", "log:12"),
                    (["show", "c"], "citation", "C"), (["close", "c", "--reason", "r"], "letter", "C"),
                    (["list", "--type", "Question"], "type", "question")])

    def test_command_names_fold(self) -> None:
        self.check([(["LIST"], "command", "list")])


class DecisionLogDefaultTests(LogTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.ok("init")
        self.add()

    def test_evidence_where_and_when_are_derived_from_the_pane_and_clock(self) -> None:
        os.environ["HERDR_PANE_ID"] = "p_9"
        code, _, err = self.run_cli("answer", "a", "--choice", "a", "--evidence", "Go.")
        self.assertEqual(code, 0, err)
        self.assertEqual(err, "Note: read --choice as --option\nNote: read a as A\n"
                              "Note: defaulted --evidence-where to herdr pane p_9\n"
                              "Note: defaulted --evidence-when to 2026-12-11T10:00:00Z\n"
                              "Note: herdr could not name pane p_9; skipped\n"
                              "Note: read a as option A\n")
        answer = self.ok("show", "A")["card"]["answer"]
        self.assertEqual(answer["evidence"],
                         [{"quote": "Go.", "where": "herdr pane p_9", "when": "2026-12-11T10:00:00Z"}])
        self.assertEqual(answer["option"], "A")

    def test_evidence_where_without_a_pane_is_a_usage_error(self) -> None:
        for pane in (None, ""):
            with self.subTest(pane=pane):
                if pane is not None:
                    os.environ["HERDR_PANE_ID"] = pane
                err = self.usage_fails("answer", "A", "--option", "A", "--evidence", "Go.", code=2,
                                       message="the following arguments are required: --evidence-where")
                self.assertIn("--evidence-where <EVIDENCE_WHERE>", err)

    def test_given_values_are_kept_and_timestamps_normalised(self) -> None:
        code, _, err = self.run_cli("answer", "A", "--option", "A", "--evidence", "Go.", "--where", "chat",
                                    "--when", "2026-12-11 04:59-05:00")
        self.assertEqual(code, 0, err)
        self.assertEqual(err, "Note: read --where as --evidence-where\nNote: read --when as --evidence-when\n"
                              "Note: defaulted --evidence-when to 2026-12-11T09:59:00Z\n")
        self.assertEqual(self.ok("show", "A")["card"]["answer"]["evidence"][0]["when"], "2026-12-11T09:59:00Z")

    def test_canonical_timestamp_has_no_note(self) -> None:
        code, _, err = self.run_cli("answer", "A", "--option", "A", "--evidence", "Go.", "--evidence-where", "chat",
                                    "--evidence-when", "2026-12-11T09:59:00Z")
        self.assertEqual((code, err), (0, ""))

    def test_future_rule_applies_to_the_normalised_value(self) -> None:
        self.arg_fails("answer", "A", "--option", "A", "--evidence", "Go.", "--where", "chat",
                       "--when", "2026-12-11 10:06", message="'2026-12-11T10:06:00Z': it is more than 5 minutes")

    def test_deadline_timestamp_forms(self) -> None:
        code, out, err = self.run_cli("add", "Q", "--option", "L", "--option", "R", "--recommend", "a", "--why", "r",
                                      "--default", "d", "--due", "2026-12-20 10:00")
        self.assertEqual(code, 0, err)
        self.assertEqual(err, "Note: read --why as --reason\nNote: read --due as --deadline\n"
                              "Note: defaulted --deadline to 2026-12-20T10:00:00Z\nNote: read a as option A\n")
        letter = yaml_lite.loads(out)["letter"]
        self.assertEqual(self.ok("show", letter)["card"]["silent_default"]["deadline"], "2026-12-20T10:00:00Z")


class DecisionLogScriptTests(unittest.TestCase):
    def test_observed_slip_succeeds_with_derived_where_and_when(self) -> None:
        """The slip that prompted the spec: --choice for --option, no --evidence-where or --evidence-when."""
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            env = clean_git_env({"PATH": os.environ.get("PATH", ""), "HOME": str(root / "home"),
                                 "XDG_DATA_HOME": str(root / "data"), "XDG_STATE_HOME": str(root / "state"),
                                 "XDG_CONFIG_HOME": str(root / "config"), "HERDR_PANE_ID": "w1:p4"})
            log = str(root / "decisions.yaml")

            def run(*argv: str) -> subprocess.CompletedProcess:
                return subprocess.run([sys.executable, str(ENTRY), *argv], cwd=root, env=env, capture_output=True,
                                      text=True, check=False)

            self.assertEqual(run("init", "--file", log).returncode, 0)
            self.assertEqual(run("add", "Which?", "--option", "L", "--option", "R", "--recommend", "A", "--reason", "r",
                                 "--default", "d", "--file", log).returncode, 0)
            result = run("answer", "A", "--choice", "A", "--evidence", "Use A.", "--file", log)
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertIn("Note: defaulted --evidence-where to herdr pane w1:p4\n", result.stderr)
            self.assertRegex(result.stderr, r"Note: defaulted --evidence-when to \d{4}-\d\d-\d\dT\d\d:\d\d:\d\dZ\n")
            card = yaml_lite.loads(run("show", "a", "--file", log).stdout)["card"]
            self.assertEqual((card["status"], card["answer"]["option"]), ("answered", "A"))
            self.assertEqual(card["answer"]["evidence"][0]["where"], "herdr pane w1:p4")
            self.assertEqual(card["answer"]["recorded_by"]["pane"], "w1:p4")


class HerdrTableTests(unittest.TestCase):
    def check(self, cases: list[tuple[list[str], str, object]]) -> None:
        for argv, dest, value in cases:
            with self.subTest(argv=argv):
                self.assertEqual(getattr(parsed(herdr_parser.setup_arg_parser(), argv), dest), value)

    def test_message_synonyms(self) -> None:
        for base in (["prompt", "coder"], ["run", "w1:p1"]):
            self.check([([*base, "--message", "hi"], "text", "hi"), ([*base, "--msg", "hi"], "text", "hi"),
                        ([*base, "--text-file", "m.txt"], "file", Path("m.txt")),
                        ([*base, "--text", "x", "--profile", "PI"], "tui", "pi")])
        self.check([(["check", "coder", "--profile", "pi"], "tui", "pi")])

    def test_wait_kind_and_role_synonyms(self) -> None:
        self.check([(["check", "coder", "--timeout", "5"], "wait", 5.0),
                    (["prompt", "coder", "--text", "x", "--timeout", "5"], "wait", 5.0),
                    (["check", "coder", "--kind", "pi"], "expect_kind", "pi"),
                    (["prompt", "coder", "--text", "x", "--kind", "pi"], "expect_kind", "pi"),
                    (["prompt", "coder", "--text", "x", "--sender", "lead"], "from_name", "lead"),
                    (["pending", "list", "--name", "lead"], "from_name", "lead"),
                    (["pending", "drop", "--target", "t", "--sender", "lead"], "from_name", "lead"),
                    (["--name", "lead", "PENDING", "List"], "from_name", "lead")])
        for argv in (["run", "w1:p1", "--text", "x", "--timeout", "5"], ["check", "coder", "--role", "lead"],
                     ["check", "coder", "--message", "hi"]):
            with self.subTest(argv=argv), self.assertRaises(SystemExit):
                parsed(herdr_parser.setup_arg_parser(), argv)

    def test_stdin_dash_is_never_a_switch(self) -> None:
        args = parsed(herdr_parser.setup_arg_parser(), ["prompt", "coder", "-", "--wait", "0"])
        self.assertTrue(args.stdin)


class TodosTableTests(unittest.TestCase):
    def check(self, cases: list[tuple[list[str], str, object]]) -> None:
        for argv, dest, value in cases:
            with self.subTest(argv=argv):
                self.assertEqual(getattr(parsed(todos_parser.setup_arg_parser(), argv), dest), value)

    def test_synonyms_and_folding(self) -> None:
        self.check([(["--path", "t.yaml", "list"], "file", Path("t.yaml")),
                    (["show", "x", "--path", "t"], "file", Path("t")),
                    (["list", "--state", "Done"], "status", "done"),
                    (["add", "T", "--state", "pending"], "status", "pending"),
                    (["update", "x", "--state", "BLOCKED"], "status", "blocked"), (["list", "AGENT"], "kind", "agent"),
                    (["update", "x", "--add-tag", "a"], "add_tags", ["a"])])
        with self.assertRaises(SystemExit):
            parsed(todos_parser.setup_arg_parser(), ["move", "x", "--state", "done"])


class TodosArgumentTests(unittest.TestCase):
    def setUp(self) -> None:
        temp = make_temp_dir(self)
        self.file = temp / "todos.yaml"

    def check(self, *argv: str) -> tuple[argparse.Namespace | int, str]:
        """Run check_arguments; return the namespace or the usage error's exit code, and stderr."""
        parser = todos_parser.setup_arg_parser()
        err = io.StringIO()
        with contextlib.redirect_stderr(err):
            try:
                args = cli_tolerance.parse(parser, [*argv, "--file", str(self.file)])
                todos.check_arguments(parser, args)
            except SystemExit as stop:
                return stop.code, err.getvalue()
        return args, err.getvalue()

    def test_created_takes_the_common_forms(self) -> None:
        for command in (["update", "t"], ["meta"]):
            with self.subTest(command=command):
                args, err = self.check(*command, "--created", "2026-12-11 04:59-05:00")
                self.assertEqual(args.created, "2026-12-11T09:59:00Z")
                self.assertEqual(err, "Note: defaulted --created to 2026-12-11T09:59:00Z\n")
                args, err = self.check(*command, "--created", "")
                self.assertEqual((args.created, err), ("", ""))

    def test_argument_errors_are_usage_errors_keeping_exit_1(self) -> None:
        for argv, message in ((["update", "t", "--created", "yesterday"], "invalid timestamp 'yesterday'"),
                              (["meta", "--created", "0001-01-01T00:00+01:00"], "invalid timestamp"),
                              (["add", "T", "--due", "tomorrow"], "--due must be a date"),
                              (["update", "t", "--due", "2026-02-30"], "--due must be a date"),
                              (["update", "t", "--blocked-reason", "w", "--state", "done"], "--blocked-reason sets"),
                              (["move", "t"], "Must specify --parent or --root"),
                              (["move", "t", "--root", "--parent", "p"], "Cannot specify both")):
            with self.subTest(argv=argv):
                code, err = self.check(*argv)
                self.assertEqual(code, 1)
                self.assertIn(message, err)
                self.assertIn("\nExample: ", err)


if __name__ == "__main__":
    unittest.main()

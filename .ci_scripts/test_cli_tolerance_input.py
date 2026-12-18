#!/usr/bin/env python3
"""Offline tests for command input in the shared cli_tolerance package (docs/specs/cli-tolerance.md, Command Input)."""

from __future__ import annotations

import argparse
import contextlib
import io
import json
import os
import sys
import tempfile
import time
import unittest
from collections.abc import Callable
from pathlib import Path
from unittest import mock

from yaml_lite_test_support import import_lib

cli_tolerance = import_lib("cli_tolerance")
cli_tolerance_mode = import_lib("cli_tolerance.mode")
yaml_lite = import_lib("yaml_lite")
batch = import_lib("cli_tolerance.batch")
TolerantParser = cli_tolerance.TolerantParser
QUIET = {"DOTAGENTS_CLI_STDIN_WAIT_SECONDS": "0.05"}


def build() -> TolerantParser:
    """A tool with a root switch, commands with positionals, switches, and lists, and one nested group."""
    root = TolerantParser(prog="tool.py", synonyms={"--path": "--file"})
    root.add_argument("--file")
    commands = root.add_subparsers(dest="command", required=True)
    add = commands.add_parser("add", synonyms={"--state": "--status"})
    add.add_argument("title", metavar="TITLE")
    add.add_argument("--status", choices=["pending", "done"])
    add.add_argument("--tag", "--label", action="append")
    add.add_argument("--owners", nargs="+")
    add.add_argument("--count", type=int)
    add.add_argument("--dry-run", action="store_true")
    add.add_argument("--review", action=argparse.BooleanOptionalAction)
    answer = commands.add_parser("answer")
    answer.add_argument("letter")
    answer.add_argument("--choice", required=True)
    group = commands.add_parser("watch")
    actions = group.add_subparsers(dest="watch_command", required=True)
    watch_add = actions.add_parser("add")
    watch_add.add_argument("name")
    return root


def bare() -> TolerantParser:
    """A tool with no subcommands and no positionals, so a run with switches alone names no operation."""
    parser = TolerantParser(prog="bare.py")
    parser.add_argument("--fleet")
    return parser


class Tool:
    """A fake tool whose main parses with the shared helper, records each call, and fails on request."""

    def __init__(self, parser: Callable[[], TolerantParser] = build) -> None:
        self.parser = parser
        self.calls: list[list[str]] = []
        self.parsed: list[dict] = []

    def __call__(self, argv: list[str]) -> int:
        self.calls.append(list(argv))
        args = cli_tolerance.parse(self.parser(), argv)
        self.parsed.append(vars(args))
        title = getattr(args, "title", "") or ""
        if title.startswith("fail"):
            print(f"Error: cannot add {title}", file=sys.stderr)
            return 3
        if title == "silent":
            return 4
        print(f"ran {' '.join(argv)}")
        return 0


def run(tool: Tool, *argv: str, stdin: io.TextIOBase | None = None, env: dict | None = None) -> tuple[int, str, str]:
    out, err = io.StringIO(), io.StringIO()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
        try:
            code = batch.run_with_input(tool, list(argv), stdin=stdin or io.StringIO(""), env=env or QUIET)
        except SystemExit as stop:
            code = stop.code
    return code, out.getvalue(), err.getvalue()


class InputCase(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.dir = Path(self.tmp.name)

    def doc(self, data: object, name: str = "ops.yaml") -> str:
        path = self.dir / name
        path.write_text(json.dumps(data) if name.endswith(".json") else yaml_lite.dumps(data), encoding="utf-8")
        return str(path)

    def write(self, text: str, name: str = "ops.yaml") -> str:
        path = self.dir / name
        path.write_text(text, encoding="utf-8")
        return str(path)

    def pipe(self, data: bytes | None, close: bool = True) -> io.TextIOBase:
        read, write = os.pipe()
        if data:
            os.write(write, data)
        if close:
            os.close(write)
        else:
            self.addCleanup(os.close, write)
        stream = os.fdopen(read, "r", encoding="utf-8")
        self.addCleanup(stream.close)
        return stream

    def result(self, out: str) -> list[dict]:
        return yaml_lite.loads(out)["operations"]


class DocumentShapeTests(InputCase):
    def test_without_input_the_tool_runs_once_on_its_command_line(self) -> None:
        tool = Tool()
        code, out, err = run(tool, "add", "Plain")
        self.assertEqual((code, tool.calls[-1], out, err), (0, ["add", "Plain"], "ran add Plain\n", ""))
        self.assertEqual(len(tool.parsed), 1)

    def test_each_top_level_key_is_one_operation_in_order(self) -> None:
        tool = Tool()
        path = self.write("add:\n  title: Fix the build\n  status: done\n  tag: [ci, urgent]\n"
                          "answer:\n  letter: B\n  choice: b\n")
        code, out, _ = run(tool, "--input", path)
        self.assertEqual(code, 0)
        self.assertEqual(tool.parsed[-2]["tag"], ["ci", "urgent"])
        self.assertEqual((tool.parsed[-2]["title"], tool.parsed[-2]["status"]), ("Fix the build", "done"))
        self.assertEqual((tool.parsed[-1]["letter"], tool.parsed[-1]["choice"]), ("B", "b"))
        self.assertEqual([entry["op"] for entry in self.result(out)], ["1 add", "2 answer"])
        self.assertEqual([entry["status"] for entry in self.result(out)], ["done", "done"])
        self.assertTrue(self.result(out)[0]["output"].startswith("ran add"))

    def test_json_is_read_as_yaml_and_underscores_are_hyphens(self) -> None:
        tool = Tool()
        code, _, _ = run(tool, f"--input={self.doc({'add': {'title': 'x', 'dry_run': True}}, 'ops.json')}")
        self.assertEqual(code, 0)
        self.assertTrue(tool.parsed[-1]["dry_run"])

    def test_a_list_of_one_key_mappings_repeats_a_subcommand(self) -> None:
        tool = Tool()
        code, out, _ = run(tool, "--input", self.write("- add: {title: one}\n- add: {title: two}\n"))
        self.assertEqual(code, 0)
        self.assertEqual([parsed["title"] for parsed in tool.parsed[-2:]], ["one", "two"])
        self.assertEqual([entry["op"] for entry in self.result(out)], ["1 add", "2 add"])

    def test_a_nested_subcommand_nests(self) -> None:
        tool = Tool()
        code, out, _ = run(tool, "--input", self.write("watch:\n  add:\n    name: coder\n"))
        self.assertEqual(code, 0)
        self.assertEqual((tool.parsed[-1]["watch_command"], tool.parsed[-1]["name"]), ("add", "coder"))
        self.assertEqual(self.result(out)[0]["op"], "1 watch add")

    def test_a_subcommand_on_the_command_line_takes_its_options_alone(self) -> None:
        tool = Tool()
        code, out, _ = run(tool, "add", "--input", self.write("title: alone\ncount: 3\n"))
        self.assertEqual(code, 0)
        self.assertEqual((tool.parsed[-1]["title"], tool.parsed[-1]["count"]), ("alone", 3))
        self.assertEqual(self.result(out)[0]["op"], "1 add")

    def test_a_tool_without_subcommands_takes_options_alone(self) -> None:
        def flat() -> TolerantParser:
            parser = TolerantParser(prog="flat.py")
            parser.add_argument("--fleet")
            parser.add_argument("pool")
            return parser
        tool = Tool(flat)
        code, out, _ = run(tool, "--input", self.write("fleet: alpha\npool: claude\n"))
        self.assertEqual(code, 0)
        self.assertEqual((tool.parsed[-1]["fleet"], tool.parsed[-1]["pool"]), ("alpha", "claude"))
        self.assertEqual(self.result(out)[0]["op"], "1")

    def test_switch_values_and_lists_follow_the_option(self) -> None:
        tool = Tool()
        path = self.write("add:\n  title: x\n  dry-run: false\n  owners: [ana, bo]\n  tag: solo\n")
        code, _, _ = run(tool, "--input", path)
        self.assertEqual(code, 0)
        parsed = tool.parsed[-1]
        self.assertEqual((parsed["dry_run"], parsed["owners"], parsed["tag"]), (False, ["ana", "bo"], ["solo"]))

    def test_false_gives_a_two_way_switch_its_no_form_and_leaves_out_a_plain_switch(self) -> None:
        tool = Tool()
        code, _, _ = run(tool, "--input", self.write("- add: {title: a, review: false, dry-run: false}\n"
                                                     "- add: {title: b, review: true}\n"))
        self.assertEqual(code, 0)
        self.assertEqual([(parsed["review"], parsed["dry_run"]) for parsed in tool.parsed],
                         [(False, False), (True, False)])
        self.assertIn("--no-review", tool.calls[-2])

    def test_the_command_line_overrides_the_same_key_in_every_operation(self) -> None:
        tool = Tool()
        path = self.write("- add: {title: a, file: doc.yaml}\n- add: {title: b}\n")
        code, _, _ = run(tool, "--path", "cli.yaml", "--input", path)
        self.assertEqual(code, 0)
        self.assertEqual([parsed["file"] for parsed in tool.parsed[-2:]], ["cli.yaml", "cli.yaml"])

    def test_a_key_may_be_any_long_spelling_the_parser_accepts(self) -> None:
        tool = Tool()
        code, _, _ = run(tool, "--input", self.write("add: {title: x, state: done, path: f.yaml, label: one}\n"))
        self.assertEqual(code, 0)
        self.assertEqual((tool.parsed[-1]["status"], tool.parsed[-1]["file"], tool.parsed[-1]["tag"]),
                         ("done", "f.yaml", ["one"]))

    def test_two_keys_for_one_option_are_a_problem(self) -> None:
        tool = Tool()
        code, _, err = run(tool, "--input", self.write("add: {title: x, state: done, status: pending}\n"))
        self.assertEqual(code, 2)
        self.assertIn("Error: operation 1 add: key status: --status is already given as state", err)

    def test_positional_aliases_reject_duplicates_with_the_canonical_metavar(self) -> None:
        def aliased() -> TolerantParser:
            parser = TolerantParser(prog="aliased.py")
            parser.add_argument("lead", metavar="captain")
            return parser

        for first, second in (("lead", "captain"), ("captain", "lead")):
            with self.subTest(first=first):
                tool = Tool(aliased)
                code, _out, err = run(tool, "--input", self.doc({first: "one", second: "two"}))
                self.assertEqual(code, 2)
                self.assertIn(f"key {second}: captain is already given", err)
                self.assertEqual(tool.parsed, [])

    def test_input_is_in_the_help_but_never_a_document_key(self) -> None:
        out = io.StringIO()
        with contextlib.redirect_stdout(out), self.assertRaises(SystemExit):
            cli_tolerance.parse(build(), ["--help"])
        self.assertIn("--input FILE", out.getvalue())
        code, _, err = run(Tool(), "--input", self.write("add: {title: x, input: other.yaml}\n"))
        self.assertEqual(code, 2)
        self.assertIn("key input: unknown option", err)

    def test_input_after_a_bare_double_dash_is_not_read(self) -> None:
        self.assertEqual(batch.split_input(["add", "--", "--input", "x"]), (None, ["add", "--", "--input", "x"]))


class ValidationTests(InputCase):
    def test_every_problem_is_reported_and_nothing_runs(self) -> None:
        tool = Tool()
        path = self.write("- add: {title: a, count: many, colour: red}\n- remove: {id: 1}\n- answer: {letter: A}\n"
                          "- add: {title: b, tag: {x: 1}}\n")
        code, out, err = run(tool, "--input", path)
        self.assertEqual((code, out), (2, ""))
        self.assertIn("Error: operation 1 add: key colour: unknown option", err)
        self.assertIn("Error: operation 2 remove: unknown subcommand remove; expected one of add, answer, watch", err)
        self.assertIn("Error: operation 4 add: key tag: takes a value or a list of values, not a mapping", err)
        self.assertIn("Error: operation 3 answer: the following arguments are required: --choice", err)
        self.assertEqual(tool.parsed, [])

    def test_a_wrong_value_type_from_the_parser_is_a_problem(self) -> None:
        tool = Tool()
        code, _, err = run(tool, "--input", self.write("add: {title: a, count: many}\n"))
        self.assertEqual(code, 2)
        self.assertIn("Error: operation 1 add: argument --count: invalid int value: 'many'", err)

    def test_a_switch_given_a_value_and_a_null_value_are_problems(self) -> None:
        tool = Tool()
        code, _, err = run(tool, "--input", self.write("add: {title: a, dry-run: yes please, count: null}\n"))
        self.assertEqual(code, 2)
        self.assertIn("key dry-run: is a switch that takes no value; give true or false", err)
        self.assertIn("key count: takes a value or a list of values, not null", err)

    def test_a_top_level_scalar_or_unparsable_document_is_refused(self) -> None:
        for text, message in (("- 1\n- 2\n", "the document must be a mapping, or a list of mappings"),
                              ("hello there\n", "the document does not parse")):
            with self.subTest(text=text):
                code, _, err = run(Tool(), "--input", self.write(text))
                self.assertEqual(code, 2)
                self.assertIn(f"Error: {message}", err)

    def test_input_needs_one_readable_source(self) -> None:
        for argv, message in ((["--input"], "--input needs a file name"),
                              (["--input", "a", "--input", "b"], "give --input once"),
                              (["--input", str(self.dir / "missing.yaml")], "cannot read --input")):
            with self.subTest(argv=argv):
                code, _, err = run(Tool(), *argv)
                self.assertEqual(code, 2)
                self.assertIn(message, err)

    def test_a_tool_that_never_parses_cannot_take_input(self) -> None:
        code, _, err = run(lambda argv: 0, "--input", self.write("add: {}\n"))
        self.assertEqual(code, 2)
        self.assertIn("cannot take --input", err)


class BatchRunTests(InputCase):
    def test_the_first_failure_stops_the_batch_and_names_its_reason(self) -> None:
        tool = Tool()
        path = self.write("- add: {title: one}\n- add: {title: fail now}\n- add: {title: three}\n")
        code, out, err = run(tool, "--input", path)
        self.assertEqual(code, 3)
        self.assertEqual(self.result(out), [
            {"op": "1 add", "status": "done", "output": "ran add one\n"},
            {"op": "2 add", "status": "failed", "reason": "cannot add fail now", "exit_code": 3},
            {"op": "3 add", "status": "skipped"}])
        self.assertIn("Error: cannot add fail now", err)
        self.assertEqual([parsed["title"] for parsed in tool.parsed], ["one", "fail now"])

    def test_an_exception_fails_its_operation_and_the_result_is_still_printed(self) -> None:
        def raising(argv: list[str]) -> int:
            args = cli_tolerance.parse(build(), argv)
            if args.title == "boom":
                raise IsADirectoryError(21, "Is a directory", "board")
            print(f"ran {args.title}")
            return 0
        path = self.write("- add: {title: one}\n- add: {title: boom}\n- add: {title: x}\n")
        code, out, _ = run(raising, "--input", path)
        self.assertEqual(code, 1)
        self.assertEqual(self.result(out), [
            {"op": "1 add", "status": "done", "output": "ran one\n"},
            {"op": "2 add", "status": "failed", "reason": "IsADirectoryError: [Errno 21] Is a directory: 'board'",
             "exit_code": 1},
            {"op": "3 add", "status": "skipped"}])

    def test_a_tool_error_fails_its_operation_and_the_result_is_still_printed(self) -> None:
        class LedgerError(cli_tolerance.ToolError):
            """A tool's own error, as each tool derives from the shared base."""

        def raising(argv: list[str]) -> int:
            args = cli_tolerance.parse(build(), argv)
            if args.title == "boom":
                raise LedgerError("the ledger is locked")
            return 0
        code, out, _ = run(raising, "--input", self.write("- add: {title: boom}\n- add: {title: x}\n"))
        self.assertEqual(code, 1)
        self.assertEqual(self.result(out), [
            {"op": "1 add", "status": "failed", "reason": "LedgerError: the ledger is locked", "exit_code": 1},
            {"op": "2 add", "status": "skipped"}])

    def test_a_usage_line_with_a_message_is_the_reason(self) -> None:
        def usage(argv: list[str]) -> int:
            cli_tolerance.parse(build(), argv)
            print("usage: entry set coder model needs a VALUE", file=sys.stderr)
            return 2
        code, out, _ = run(usage, "--input", self.write("add: {title: x}\n"))
        self.assertEqual(code, 2)
        self.assertEqual(self.result(out)[0]["reason"], "entry set coder model needs a VALUE")

    def test_a_reason_the_tool_does_not_give_is_unknown(self) -> None:
        code, out, _ = run(Tool(), "--input", self.write("add: {title: silent}\n"))
        self.assertEqual(code, 4)
        self.assertEqual(self.result(out), [{"op": "1 add", "status": "failed", "reason": "unknown", "exit_code": 4}])

    def test_a_usage_error_while_running_is_the_reason(self) -> None:
        def strict(argv: list[str]) -> int:
            parser = build()
            args = cli_tolerance.parse(parser, argv)
            parser.error(f"no pane for {args.title}", 1)
            return 0
        code, out, _ = run(strict, "--input", self.write("add: {title: x}\n"))
        self.assertEqual(code, 1)
        self.assertEqual(self.result(out)[0]["reason"], "no pane for x")


class StdinTests(InputCase):
    def test_a_piped_document_is_read_without_input(self) -> None:
        tool = Tool()
        code, out, _ = run(tool, stdin=self.pipe(b"add:\n  title: piped\n"))
        self.assertEqual(code, 0)
        self.assertEqual(self.result(out)[0]["output"], "ran add piped\n")

    def test_an_idle_open_pipe_is_no_input_after_the_wait_without_a_note(self) -> None:
        started = time.monotonic()
        code, out, err = run(Tool(bare), "--fleet", "a", stdin=self.pipe(None, close=False))
        self.assertLess(time.monotonic() - started, 1.5)
        self.assertEqual((code, out, err), (0, "ran --fleet a\n", ""))

    def test_an_empty_closed_pipe_returns_at_once_without_a_note(self) -> None:
        started = time.monotonic()
        code, out, err = run(Tool(bare), "--fleet", "a", stdin=self.pipe(None),
                             env={"DOTAGENTS_CLI_STDIN_WAIT_SECONDS": "5"})
        self.assertLess(time.monotonic() - started, 1.0)
        self.assertEqual((code, out, err), (0, "ran --fleet a\n", ""))

    def test_a_pipe_holding_only_whitespace_is_no_input_without_a_note(self) -> None:
        code, out, err = run(Tool(bare), "--fleet", "a", stdin=self.pipe(b"  \n"))
        self.assertEqual((code, out, err), (0, "ran --fleet a\n", ""))

    def test_piped_text_that_is_not_a_document_is_a_usage_error(self) -> None:
        tool = Tool()
        code, _, err = run(tool, stdin=self.pipe(b"just a message\n"))
        self.assertEqual(code, 2)
        self.assertIn("Error: the document does not parse", err)
        self.assertEqual(tool.parsed, [])

    def test_a_terminal_or_unreadable_stdin_is_never_read(self) -> None:
        self.assertFalse(batch.is_piped(io.StringIO("add: {}\n")))
        self.assertTrue(batch.is_piped(self.pipe(b"x")))

    def test_a_pseudo_terminal_is_never_read(self) -> None:
        primary, secondary = os.openpty()
        self.addCleanup(os.close, primary)
        terminal = os.fdopen(secondary, "r", encoding="utf-8")
        self.addCleanup(terminal.close)
        self.assertFalse(batch.is_piped(terminal))
        code, out, err = run(Tool(bare), "--fleet", "a", stdin=terminal)
        self.assertEqual((code, out, err), (0, "ran --fleet a\n", ""))

    def test_the_null_device_is_never_read(self) -> None:
        with open(os.devnull, encoding="utf-8") as null:
            self.assertFalse(batch.is_piped(null))
            code, out, _ = run(Tool(bare), "--fleet", "a", stdin=null)
        self.assertEqual((code, out), (0, "ran --fleet a\n"))

    def test_where_select_cannot_watch_a_pipe_a_reader_thread_waits(self) -> None:
        no_select = mock.patch.object(batch.select, "select", side_effect=OSError("not a socket"))
        with no_select:
            self.assertEqual(batch.read_waiting(self.pipe(b"fleet: thread\n"), 1), "fleet: thread\n")
            self.assertEqual(batch.read_waiting(self.pipe(None), 1), "")
            started = time.monotonic()
            self.assertIsNone(batch.read_waiting(self.pipe(None, close=False), 0.05))
            self.assertLess(time.monotonic() - started, 1.0)

    def test_data_already_in_the_pipe_is_read_with_no_wait(self) -> None:
        for attempt in range(20):
            with self.subTest(attempt=attempt):
                stream = self.pipe(b"fleet: ready\n")
                self.assertEqual(batch.read_waiting(stream, 0), "fleet: ready\n")

    def test_input_dash_reads_the_whole_stream(self) -> None:
        tool = Tool()
        code, out, _ = run(tool, "--input", "-", stdin=io.StringIO("answer: {letter: C, choice: c}\n"))
        self.assertEqual(code, 0)
        self.assertEqual(self.result(out)[0]["op"], "1 answer")


class SourceTests(InputCase):
    """Where the document comes from, decided from the command line before standard input is touched."""

    def test_a_first_positional_naming_a_file_is_the_document(self) -> None:
        tool = Tool()
        code, out, _ = run(tool, "--path", "f.yaml", self.write("add: {title: from file}\n"))
        self.assertEqual(code, 0)
        self.assertEqual((tool.parsed[-1]["title"], tool.parsed[-1]["file"]), ("from file", "f.yaml"))
        self.assertEqual(self.result(out)[0]["op"], "1 add")

    def test_after_a_subcommand_a_file_like_positional_keeps_its_meaning(self) -> None:
        tool = Tool()
        path = self.write("add: {title: unused}\n")
        code, out, _ = run(tool, "add", path)
        self.assertEqual((code, out), (0, f"ran add {path}\n"))

    def test_a_first_positional_naming_a_missing_file_is_the_usual_error(self) -> None:
        code, _, err = run(Tool(), str(self.dir / "missing.yaml"))
        self.assertEqual(code, 2)
        self.assertIn("invalid choice", err)

    def test_a_tool_whose_first_positional_is_data_keeps_it(self) -> None:
        def flat() -> TolerantParser:
            parser = TolerantParser(prog="flat.py")
            parser.add_argument("pool")
            return parser
        tool = Tool(flat)
        path = self.write("pool: claude\n")
        code, _, _ = run(tool, path)
        self.assertEqual((code, tool.parsed[-1]["pool"]), (0, path))

    def test_a_tool_without_positionals_takes_a_positional_document(self) -> None:
        tool = Tool(bare)
        code, _, _ = run(tool, self.write("fleet: alpha\n"))
        self.assertEqual((code, tool.parsed[-1]["fleet"]), (0, "alpha"))

    def test_a_named_operation_leaves_stdin_unread(self) -> None:
        stream = self.pipe(b"add: {title: piped}\n")
        code, out, _ = run(Tool(), "add", "given", stdin=stream)
        self.assertEqual((code, out), (0, "ran add given\n"))
        self.assertEqual(stream.read(), "add: {title: piped}\n")

    def test_a_positional_document_leaves_stdin_unread(self) -> None:
        stream = self.pipe(b"add: {title: piped}\n")
        tool = Tool()
        code, _, _ = run(tool, self.write("add: {title: from file}\n"), stdin=stream)
        self.assertEqual((code, tool.parsed[-1]["title"]), (0, "from file"))
        self.assertEqual(stream.read(), "add: {title: piped}\n")

    def test_switch_values_alone_do_not_name_an_operation(self) -> None:
        tool = Tool()
        code, _, _ = run(tool, "--path", "f.yaml", stdin=self.pipe(b"add: {title: piped}\n"))
        self.assertEqual((code, tool.parsed[-1]["title"], tool.parsed[-1]["file"]), (0, "piped", "f.yaml"))

    def test_input_dash_reads_a_file_named_on_its_one_line(self) -> None:
        tool = Tool()
        path = self.write("add: {title: named}\n")
        code, _, _ = run(tool, "--input", "-", stdin=io.StringIO(f"{path}\n"))
        self.assertEqual((code, tool.parsed[-1]["title"]), (0, "named"))

    def test_a_redirected_file_may_hold_a_document_or_a_path(self) -> None:
        document = self.write("add: {title: redirected}\n", "doc.yaml")
        pointer = self.write(f"{document}\n", "pointer.txt")
        for path in (document, pointer):
            with self.subTest(path=path), open(path, encoding="utf-8") as stream:
                tool = Tool()
                code, _, _ = run(tool, stdin=stream)
                self.assertEqual((code, tool.parsed[-1]["title"]), (0, "redirected"))

    def test_one_line_that_is_not_a_file_is_read_as_before(self) -> None:
        code, _, err = run(Tool(), "--input", "-", stdin=io.StringIO("no such file here\n"))
        self.assertEqual(code, 2)
        self.assertIn("Error: the document does not parse", err)


def sender() -> TolerantParser:
    """A herdr_send.py-like tool: prompt takes a message as --text, --file, or - for stdin, one of them required."""
    root = TolerantParser(prog="send.py")
    commands = root.add_subparsers(dest="command", required=True)
    prompt = commands.add_parser("prompt", synonyms={"--msg": "--text", "--message": "--text"})
    prompt.add_argument("target")
    prompt.add_argument("--from", dest="from_name")
    group = prompt.add_mutually_exclusive_group(required=True)
    group.add_argument("--text")
    group.add_argument("--file")
    group.add_argument("-", dest="stdin", action="store_true")
    return root


class Sender:
    """A fake sender whose main reads its message through the shared helper, as herdr_send.py does."""

    def __init__(self) -> None:
        self.sent: list[tuple[str, str, str | None]] = []

    def __call__(self, argv: list[str]) -> int:
        args = cli_tolerance.parse(sender(), argv)
        text = cli_tolerance.stdin_message() if args.stdin else args.text
        self.sent.append((args.target, text, args.from_name))
        print(f"sent {text}")
        return 0


MESSAGE = {"message": cli_tolerance.MessageSwitches(text="--text", stdin="-", others=("--file",))}


class MessageTests(InputCase):
    """A tool that takes a message on stdin: piped input is a document only when it is a mapping of known keys
    that names the message, and otherwise it is the message."""

    def send(self, *argv: str, stdin: io.TextIOBase) -> tuple[Sender, int, str, str]:
        tool = Sender()
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            try:
                code = batch.run_with_input(tool, list(argv), stdin=stdin, env=QUIET, **MESSAGE)
            except SystemExit as stop:
                code = stop.code
        return tool, code, out.getvalue(), err.getvalue()

    def test_piped_text_without_a_message_flag_is_the_message(self) -> None:
        tool, code, _, err = self.send("prompt", "coder", stdin=self.pipe(b"hello there\n"))
        self.assertEqual((code, tool.sent), (0, [("coder", "hello there\n", None)]))
        self.assertEqual(err, "Note: read stdin as the message\n")

    def test_a_mapping_naming_the_message_by_a_synonym_is_a_document(self) -> None:
        for key in ("msg", "message", "text"):
            with self.subTest(key=key):
                tool, code, out, err = self.send("prompt", "coder",
                                                 stdin=self.pipe(f"{key}: hi\nfrom: lead\n".encode()))
                self.assertEqual((code, tool.sent, err), (0, [("coder", "hi", "lead")], ""))
                self.assertEqual(self.result(out)[0]["op"], "1 prompt")

    def test_a_mapping_without_the_message_or_with_unknown_keys_is_the_message(self) -> None:
        for text in ("from: lead\n", "msg: hi\ncolour: red\n", "- msg: hi\n"):
            with self.subTest(text=text):
                tool, code, _, err = self.send("prompt", "coder", stdin=self.pipe(text.encode()))
                self.assertEqual((code, tool.sent), (0, [("coder", text, None)]))
                self.assertEqual(err, "Note: read stdin as the message\n")

    def test_one_line_naming_a_document_file_is_that_document(self) -> None:
        path = self.write("msg: from the file\n")
        tool, code, _, _ = self.send("prompt", "coder", stdin=self.pipe(f"{path}\n".encode()))
        self.assertEqual((code, tool.sent), (0, [("coder", "from the file", None)]))

    def test_a_message_flag_leaves_stdin_unread(self) -> None:
        stream = self.pipe(b"piped\n")
        tool, code, _, _ = self.send("prompt", "coder", "--msg", "given", stdin=stream)
        self.assertEqual((code, tool.sent), (0, [("coder", "given", None)]))
        self.assertEqual(stream.read(), "piped\n")

    def test_an_explicit_dash_reads_the_message_without_a_note(self) -> None:
        tool, code, _, err = self.send("prompt", "coder", "-", stdin=self.pipe(b"msg: kept as text\n"))
        self.assertEqual((code, tool.sent, err), (0, [("coder", "msg: kept as text\n", None)], ""))

    def test_no_message_at_all_is_the_tool_s_own_error(self) -> None:
        read, write = os.pipe()
        self.addCleanup(os.close, write)
        stream = os.fdopen(read, "r", encoding="utf-8")
        self.addCleanup(stream.close)
        tool, code, _, err = self.send("prompt", "coder", stdin=stream)
        self.assertEqual((code, tool.sent), (2, []))
        self.assertIn("one of the arguments --text --file - is required", err)


class NoteTests(InputCase):
    """A move's note prints once per process, and never in a batch's check pass (docs/specs/config-paths.md)."""

    def test_a_no_longer_read_note_prints_once_across_a_batch(self) -> None:
        config_paths = import_lib("config_paths")
        old, new = self.dir / "old.yaml", self.dir / "new.yaml"
        old.write_text("x\n", encoding="utf-8")
        new.write_text("y\n", encoding="utf-8")

        def reading(argv: list[str]) -> int:
            parser = build()
            parser.checks_after_parse = True
            cli_tolerance.parse(parser, argv)
            config_paths.adopt(old, new, lambda text: cli_tolerance.note_fix(sys.stderr, text))
            cli_tolerance.arguments_checked()
            return 0
        code, _, err = run(reading, "--input", self.write("- add: {title: a}\n- add: {title: b}\n"))
        self.assertEqual(code, 0)
        self.assertEqual(err.count(f"Note: {old} is no longer read; {new} is used"), 1)

    def test_no_note_is_written_in_the_check_pass(self) -> None:
        err = io.StringIO()
        with cli_tolerance_mode.parse_mode("check"):
            self.assertFalse(cli_tolerance.note_fix(err, "quiet"))
        self.assertEqual(err.getvalue(), "")
        self.assertTrue(cli_tolerance.note_fix(err, "loud"))
        self.assertEqual(err.getvalue(), "Note: loud\n")


class WaitTests(InputCase):
    def env(self, **extra: str) -> dict:
        return {"XDG_CONFIG_HOME": str(self.dir), **extra}

    def settings(self, text: str) -> None:
        (self.dir / "dotagents").mkdir(exist_ok=True)
        (self.dir / "dotagents" / "cli.yaml").write_text(text, encoding="utf-8")

    def wait(self, env: dict) -> tuple[float, str]:
        err = io.StringIO()
        return batch.stdin_wait(env, err), err.getvalue()

    def test_default_is_two_seconds(self) -> None:
        self.assertEqual(self.wait(self.env()), (2.0, ""))

    def test_cli_yaml_sets_it_and_the_environment_overrides_it(self) -> None:
        self.settings("stdin_wait_seconds: 0.5\n")
        self.assertEqual(self.wait(self.env()), (0.5, ""))
        self.assertEqual(self.wait(self.env(DOTAGENTS_CLI_STDIN_WAIT_SECONDS="7")), (7.0, ""))

    def test_bad_values_are_noted_and_the_next_source_used(self) -> None:
        self.settings("stdin_wait_seconds: 3\n")
        wait, note = self.wait(self.env(DOTAGENTS_CLI_STDIN_WAIT_SECONDS="-1"))
        self.assertEqual(wait, 3.0)
        self.assertIn("Note: ignored DOTAGENTS_CLI_STDIN_WAIT_SECONDS=-1", note)
        self.settings("stdin_wait_seconds: soon\n")
        wait, note = self.wait(self.env())
        self.assertEqual(wait, 2.0)
        self.assertIn("Note: ignored stdin_wait_seconds in", note)
        self.settings("stdin_wait_seconds: [\n")
        self.assertEqual(self.wait(self.env())[0], 2.0)

    def test_the_settings_file_follows_xdg_config_home_then_home(self) -> None:
        self.assertEqual(batch.cli_settings_path({"XDG_CONFIG_HOME": "/x"}), Path("/x/dotagents/cli.yaml"))
        self.assertEqual(batch.cli_settings_path({"XDG_CONFIG_HOME": " ", "HOME": "/h"}),
                         Path("/h/.config/dotagents/cli.yaml"))


if __name__ == "__main__":
    unittest.main()

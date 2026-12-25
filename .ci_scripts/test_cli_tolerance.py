#!/usr/bin/env python3
"""Offline tests for the shared cli_tolerance package (docs/specs/cli-tolerance.md)."""

from __future__ import annotations

import argparse
import contextlib
import io
import unittest
from datetime import datetime, timezone

from yaml_lite_test_support import import_lib

cli_tolerance = import_lib("cli_tolerance")
TolerantParser = cli_tolerance.TolerantParser


def build() -> TolerantParser:
    """A two-level tool: a root switch, commands with their own switches, and one nested group."""
    root = TolerantParser(prog="tool.py", synonyms={"--path": "--file"})
    root.add_argument("--fleet")
    root.add_argument("--verbose", action="store_true")
    commands = root.add_subparsers(dest="command", required=True)
    answer = commands.add_parser("answer", synonyms={"--choice": "--option", "--where": "--evidence-where"})
    answer.add_argument("letter", type=cli_tolerance.fold_letter)
    answer.add_argument("--file")
    answer.add_argument("--option", type=cli_tolerance.fold_letter)
    answer.add_argument("--evidence", required=True)
    answer.add_argument("--evidence-where")
    answer.add_argument("--evidence-when", metavar="TIMESTAMP")
    answer.add_argument("--tags", nargs="+")
    listing = commands.add_parser("list", synonyms={"--state": "--status"})
    listing.add_argument("--file")
    listing.add_argument("--status", action="append", choices=["open", "answered"])
    listing.add_argument("--fleet")
    listing.add_argument("--count", type=int)
    group = commands.add_parser("watch")
    actions = group.add_subparsers(dest="watch_command", required=True)
    add = actions.add_parser("add", synonyms={"--sender": "--from"})
    add.add_argument("name")
    add.add_argument("--from", dest="from_name")
    add.add_argument("--count", action="store_true")
    return root


class Stopped(Exception):
    """A usage error: the exit code and everything written to stderr."""

    def __init__(self, code: int, err: str) -> None:
        super().__init__(err)
        self.code = code
        self.err = err


def run(argv: list[str], parser: TolerantParser | None = None) -> tuple[argparse.Namespace, list[str]]:
    """Parse argv; return the namespace and the rewritten vector, or raise Stopped on a usage error."""
    parser = parser or build()
    err = io.StringIO()
    with contextlib.redirect_stderr(err), contextlib.redirect_stdout(io.StringIO()):
        try:
            args = cli_tolerance.parse(parser, argv)
        except SystemExit as stop:
            raise Stopped(stop.code, err.getvalue()) from None
    return args, parser.vector


class RewriteTests(unittest.TestCase):
    def assert_vector(self, argv: list[str], expected: list[str]) -> argparse.Namespace:
        args, vector = run(argv)
        self.assertEqual(vector, expected)
        return args

    def test_command_names_are_folded(self) -> None:
        args = self.assert_vector(["ANSWER", "a", "--evidence", "e"], ["answer", "a", "--evidence", "e"])
        self.assertEqual((args.command, args.letter), ("answer", "A"))
        args = self.assert_vector(["Watch", "ADD", "x"], ["watch", "add", "x"])
        self.assertEqual(args.watch_command, "add")

    def test_first_other_word_ends_the_descent(self) -> None:
        with self.assertRaises(Stopped) as stopped:
            run(["bogus", "answer"])
        self.assertIn("invalid choice: 'bogus'", stopped.exception.err)

    def test_tool_wide_and_command_synonyms(self) -> None:
        args = self.assert_vector(["answer", "c", "--choice", "b", "--where=pane", "--path", "x", "--evidence", "e"],
                                  ["answer", "c", "--option", "b", "--evidence-where=pane", "--file", "x",
                                   "--evidence", "e"])
        self.assertEqual((args.option, args.evidence_where, args.file), ("B", "pane", "x"))

    def test_a_synonym_of_another_command_is_not_resolved(self) -> None:
        with self.assertRaises(Stopped) as stopped:
            run(["list", "--choice", "b"])
        self.assertIn("unrecognized arguments: --choice b", stopped.exception.err)

    def test_canonical_switch_is_left_alone(self) -> None:
        parser = build()
        parser.synonyms["--file"] = "--fleet"
        self.assertEqual(run(["list", "--file", "x"], parser)[0].file, "x")

    def test_root_switch_moves_to_the_start(self) -> None:
        args = self.assert_vector(["answer", "a", "--verbose", "--evidence", "e"],
                                  ["--verbose", "answer", "a", "--evidence", "e"])
        self.assertTrue(args.verbose)

    def test_command_switch_moves_after_its_command(self) -> None:
        args = self.assert_vector(["--path", "f", "answer", "a", "--evidence", "e"],
                                  ["answer", "--file", "f", "a", "--evidence", "e"])
        self.assertEqual(args.file, "f")
        args = self.assert_vector(["--sender", "lead", "watch", "add", "x"], ["watch", "add", "--from", "lead", "x"])
        self.assertEqual(args.from_name, "lead")

    def test_switch_declared_at_two_levels_stays(self) -> None:
        args = self.assert_vector(["--fleet", "a", "list", "--fleet", "b"], ["--fleet", "a", "list", "--fleet", "b"])
        self.assertEqual(args.fleet, "b")

    def test_variable_values_stay(self) -> None:
        with self.assertRaises(Stopped):
            run(["--tags", "x", "answer", "a", "--evidence", "e"])

    def test_disagreeing_arity_is_never_relocated(self) -> None:
        with self.assertRaises(Stopped) as stopped:
            run(["--count", "watch", "add", "x"])
        self.assertIn("unrecognized arguments", stopped.exception.err)

    def test_equal_values_collapse(self) -> None:
        args = self.assert_vector(["--file", "f", "answer", "a", "--file", "f", "--evidence", "e"],
                                  ["answer", "a", "--file", "f", "--evidence", "e"])
        self.assertEqual(args.file, "f")

    def test_different_values_conflict(self) -> None:
        with self.assertRaises(Stopped) as stopped:
            run(["--file", "f", "answer", "a", "--file", "g", "--evidence", "e"])
        self.assertEqual(stopped.exception.code, 2)
        self.assertIn("--file is given twice with different values: 'f' and 'g'", stopped.exception.err)
        self.assertTrue(stopped.exception.err.endswith("Example: tool.py answer --file <FILE> a --evidence e\n"),
                        stopped.exception.err)
        with self.assertRaises(Stopped) as stopped:
            run(["answer", "a", "--file=f", "--evidence", "e", "--verbose", "--fleet", "x", "--fleet=y"])
        self.assertTrue(stopped.exception.err.endswith("Example: tool.py --verbose --fleet <FLEET> answer a --file=f "
                                                       "--evidence e\n"), stopped.exception.err)

    def test_after_double_dash_nothing_is_rewritten(self) -> None:
        argv = ["answer", "--evidence", "e", "--", "--choice"]
        self.assertEqual(self.assert_vector(argv, argv).letter, "--choice")

    def test_a_switch_prefix_is_unrecognised_and_dropped_from_the_example(self) -> None:
        for prefix in ("--evidence-w", "--opt"):
            with self.subTest(prefix=prefix):
                with self.assertRaises(Stopped) as stopped:
                    run(["answer", "a", "--evidence", "e", prefix, "x"])
                err = stopped.exception.err
                self.assertIn(f"unrecognized arguments: {prefix} x", err)
                self.assertIn("Example: tool.py answer a --evidence e\n", err)

    def test_every_parser_turns_abbreviation_off(self) -> None:
        self.assertTrue(all(not level.allow_abbrev for level in cli_tolerance.parser.tree(build())))


class FoldTests(unittest.TestCase):
    def test_fold_choice(self) -> None:
        fold = cli_tolerance.fold_choice(["open", "Open2", "answered"])
        self.assertEqual([fold("open"), fold("OPEN"), fold("open2"), fold("nope")], ["open", "open", "Open2", "nope"])

    def test_fold_choice_ambiguity_names_candidates(self) -> None:
        fold = cli_tolerance.fold_choice(["Ab", "aB"])
        with self.assertRaises(argparse.ArgumentTypeError) as caught:
            fold("ab")
        self.assertEqual(str(caught.exception), "ambiguous choice: 'ab' could match 'Ab', 'aB'")

    def test_choices_fold_through_the_parser(self) -> None:
        self.assertEqual(run(["list", "--state", "OPEN"])[0].status, ["open"])
        with self.assertRaises(Stopped) as stopped:
            run(["list", "--status", "shut"])
        self.assertIn("Example: tool.py list --status <open|answered>", stopped.exception.err)

    def test_choice_type_is_kept(self) -> None:
        parser = TolerantParser(prog="p")
        parser.add_argument("--level", type=int, choices=[1, 2])
        self.assertEqual(run(["--level", "2"], parser)[0].level, 2)

    def test_fold_letter(self) -> None:
        for given, folded in (("c", "C"), ("ab", "AB"), ("alpha:c", "alpha:C"), ("alpha:12", "alpha:12"),
                              ("12", "12"), ("", ""), ("é", "é"), ("a-b", "a-b")):
            with self.subTest(given=given):
                self.assertEqual(cli_tolerance.fold_letter(given), folded)


class NoteTests(unittest.TestCase):
    """Every fix is reported as a Note: line, and an input left unchanged is not."""

    def notes(self, argv: list[str]) -> list[str]:
        err = io.StringIO()
        with contextlib.redirect_stderr(err):
            cli_tolerance.parse(build(), argv)
        return err.getvalue().splitlines()

    def test_command_synonym_relocation_and_fold_notes(self) -> None:
        self.assertEqual(self.notes(["ANSWER", "C", "--choice", "b", "--evidence", "e"]),
                         ["Note: read ANSWER as command answer", "Note: read --choice as --option",
                          "Note: read b as B"])
        self.assertEqual(self.notes(["answer", "C", "--evidence", "e", "--verbose"]),
                         ["Note: moved --verbose to the start"])
        self.assertEqual(self.notes(["answer", "C", "--verbose", "--evidence", "e", "--verbose"]),
                         ["Note: collapsed repeated --verbose into one", "Note: moved --verbose to the start"])
        self.assertEqual(self.notes(["watch", "--sender", "r", "add", "n"]),
                         ["Note: read --sender as --from", "Note: moved --from to after add"])
        self.assertEqual(self.notes(["list", "--state", "OPEN"]),
                         ["Note: read --state as --status", "Note: read OPEN as open"])

    def test_unchanged_input_has_no_note(self) -> None:
        self.assertEqual(self.notes(["--verbose", "answer", "C", "--option", "B", "--evidence", "e"]), [])
        self.assertEqual(self.notes(["list", "--status", "open"]), [])

    def test_note_fix(self) -> None:
        stream = io.StringIO()
        cli_tolerance.note_fix(stream, "read b as B")
        self.assertEqual(stream.getvalue(), "Note: read b as B\n")


class LineBreakTests(unittest.TestCase):
    def test_escaped_breaks_are_read_and_reported_once(self) -> None:
        for given, expected, noted in (("a\\nb\\nc", "a\nb\nc", True), ("a\\\\nb", "a\\\\nb", False),
                                       ("plain", "plain", False), ("a\nb", "a\nb", False)):
            with self.subTest(given=given):
                stream = io.StringIO()
                self.assertEqual(cli_tolerance.read_escaped_breaks("--note", given, stream), expected)
                self.assertEqual(stream.getvalue(), "Note: read \\n in --note as a line break\n" if noted else "")

    def test_fold_breaks(self) -> None:
        for given, expected in (("a\nb", "a / b"), ("a \r\n\n\t b", "a / b"), ("\n a\n", "a"),
                                ("  a  ", "  a  "), ("a\rb", "a / b"), ("\n\n", "")):
            with self.subTest(given=given):
                self.assertEqual(cli_tolerance.fold_breaks(given), expected)


class TimestampTests(unittest.TestCase):
    def test_accepted_forms(self) -> None:
        moment = datetime(2026, 12, 11, 9, 59, tzinfo=timezone.utc)
        for text in ("2026-12-11T09:59:00Z", "2026-12-11t09:59z", "2026-12-11 09:59", " 2026-12-11T09:59:00.123456789 ",
                     "2026-12-11T04:59:00-05:00", "2026-12-11T10:59+0100", "2026-12-11T11:59:00+02",
                     "2026-12-11T09:59:00.5Z", "2026-12-11T07:59:00-02", "20261211T095900Z", "2026-12-11T09:59:00,5"):
            with self.subTest(text=text):
                self.assertEqual(cli_tolerance.parse_timestamp(text), moment)

    def test_hour_only_form_that_fromisoformat_accepts(self) -> None:
        self.assertEqual(cli_tolerance.parse_timestamp("2026-10-01T09+02:00"),
                         datetime(2026, 10, 1, 7, tzinfo=timezone.utc))

    def test_refused_forms(self) -> None:
        for text in ("2026-12-11", "yesterday", "2026-02-30T00:00:00Z", "2026-12-11T25:00:00Z",
                     "2026-12-11T09:59:00+01:75", "2026-12-11T09:59:00+24:00",
                     "2026-12-11  09:59", "2026-12-11T09:59:00.Z", "20261211", "0001-01-01T00:00+01:00",
                     "9999-12-31T23:59-01:00"):
            with self.subTest(text=text):
                self.assertIsNone(cli_tolerance.parse_timestamp(text))

    def test_note_default(self) -> None:
        stream = io.StringIO()
        cli_tolerance.note_default(stream, "--evidence-when", "2026-12-11T09:59:00Z")
        self.assertEqual(stream.getvalue(), "Note: defaulted --evidence-when to 2026-12-11T09:59:00Z\n")


class NormaliseTimestampTests(unittest.TestCase):
    def test_a_timestamp_is_rewritten_to_its_utc_form_with_a_note(self) -> None:
        args = argparse.Namespace(evidence_when="2026-12-11T04:59:00-05:00")
        err = io.StringIO()
        with contextlib.redirect_stderr(err):
            cli_tolerance.normalise_timestamp(build(), args, "--evidence-when")
        self.assertEqual(args.evidence_when, "2026-12-11T09:59:00Z")
        self.assertEqual(err.getvalue(), "Note: defaulted --evidence-when to 2026-12-11T09:59:00Z\n")

    def test_a_canonical_timestamp_is_kept_without_a_note(self) -> None:
        args = argparse.Namespace(evidence_when="2026-12-11T09:59:00Z")
        err = io.StringIO()
        with contextlib.redirect_stderr(err):
            cli_tolerance.normalise_timestamp(build(), args, "--evidence-when")
        self.assertEqual((args.evidence_when, err.getvalue()), ("2026-12-11T09:59:00Z", ""))

    def test_an_invalid_timestamp_is_a_usage_error_with_exit_code_1(self) -> None:
        parser = build()
        run(["answer", "A", "--evidence", "e", "--evidence-when", "soon"], parser)
        err = io.StringIO()
        with contextlib.redirect_stderr(err), self.assertRaises(SystemExit) as stop:
            cli_tolerance.normalise_timestamp(parser, argparse.Namespace(evidence_when="soon"), "--evidence-when")
        self.assertEqual(stop.exception.code, 1)
        self.assertIn("argument --evidence-when: invalid timestamp 'soon': use a timestamp such as "
                      "YYYY-MM-DDTHH:MM:SSZ", err.getvalue())

    def test_a_past_time_may_be_a_date_and_may_not_be_after_now(self) -> None:
        now = datetime(2026, 12, 11, 10, 0, tzinfo=timezone.utc)
        args = argparse.Namespace(at="2026-12-11")
        with contextlib.redirect_stderr(io.StringIO()):
            cli_tolerance.normalise_past_timestamp(build(), args, "--at", now)
        self.assertEqual(args.at, "2026-12-11T00:00:00Z")
        parser = build()
        run(["answer", "A", "--evidence", "e"], parser)
        err = io.StringIO()
        with contextlib.redirect_stderr(err), self.assertRaises(SystemExit) as stop:
            cli_tolerance.normalise_past_timestamp(parser, argparse.Namespace(at="2026-12-12"), "--at", now)
        self.assertEqual(stop.exception.code, 1)
        self.assertIn("argument --at: invalid timestamp '2026-12-12': it is in the future", err.getvalue())


class ReportToolErrorTests(unittest.TestCase):
    def report(self, error: Exception, argv: list[str]) -> tuple[object, str]:
        """Report error for a parser that parsed argv; return the exit code and stderr."""
        parser = build()
        run(argv, parser)
        err = io.StringIO()
        with contextlib.redirect_stderr(err):
            try:
                code: object = cli_tolerance.report_tool_error(parser, error)
            except SystemExit as stop:
                code = stop.code
        return code, err.getvalue()

    def test_a_tool_error_is_an_error_line_with_exit_code_1(self) -> None:
        self.assertEqual(self.report(cli_tolerance.ToolError("no such card"), ["list"]),
                         (1, "Error: no such card\n"))

    def test_a_tool_error_class_can_name_its_own_lead_in(self) -> None:
        class WriteError(cli_tolerance.ToolError):
            label = "Error writing file"

        self.assertEqual(self.report(WriteError("disk full"), ["list"]), (1, "Error writing file: disk full\n"))

    def test_a_usage_error_is_reported_with_its_corrected_example(self) -> None:
        error = cli_tolerance.UsageError("bad option", fix=("--option", "B"))
        code, err = self.report(error, ["answer", "a", "--evidence", "e", "--option", "z"])
        self.assertEqual(code, 1)
        self.assertIn("bad option", err)
        self.assertIn("--option B", err)
        self.assertNotIn("--option Z", err)

    def test_a_usage_error_without_a_fix_keeps_the_command_line(self) -> None:
        code, err = self.report(cli_tolerance.UsageError("bad"), ["list", "--count", "3"])
        self.assertEqual(code, 1)
        self.assertIn("--count 3", err)


class ExampleTests(unittest.TestCase):
    def stopped(self, argv: list[str]) -> str:
        with self.assertRaises(Stopped) as stopped:
            run(argv)
        self.assertEqual(stopped.exception.code, 2)
        return stopped.exception.err

    def test_usage_message_and_example_in_order(self) -> None:
        err = self.stopped(["answer", "a"])
        lines = err.splitlines()
        self.assertEqual(lines.pop(0), "Note: read a as A")
        self.assertTrue(lines[0].startswith("usage: tool.py answer"))
        self.assertIn("tool.py answer: error: the following arguments are required: --evidence", err)
        self.assertEqual(lines[-1], "Example: tool.py answer a --evidence <EVIDENCE>")

    def test_unrecognised_switch_and_its_value_are_dropped(self) -> None:
        err = self.stopped(["answer", "a", "--evidence", "e", "--nope", "x", "--bad"])
        self.assertTrue(err.endswith("Example: tool.py answer a --evidence e\n"), err)

    def test_missing_positional_and_quoting(self) -> None:
        err = self.stopped(["watch", "add", "--sender", "it's"])
        self.assertTrue(err.endswith("Example: tool.py watch add --from 'it'\"'\"'s' <NAME>\n"), err)

    def test_invalid_positional_value(self) -> None:
        parser = TolerantParser(prog="p")
        parser.add_argument("count", type=int)
        with self.assertRaises(Stopped) as stopped:
            run(["many"], parser)
        self.assertTrue(stopped.exception.err.endswith("Example: p <COUNT>\n"), stopped.exception.err)

    def test_invalid_inline_value(self) -> None:
        err = self.stopped(["list", "--count=many"])
        self.assertTrue(err.endswith("Example: tool.py list --count=<COUNT>\n"), err)

    def test_no_command_lists_the_commands(self) -> None:
        self.assertTrue(self.stopped([]).endswith("Example: tool.py <answer|list|watch>\n"))
        self.assertTrue(self.stopped(["--verbose"]).endswith("Example: tool.py <answer|list|watch> --verbose\n"))
        self.assertTrue(self.stopped(["bogus"]).endswith("Example: tool.py <answer|list|watch>\n"))

    def test_negative_value_rejected_by_choices(self) -> None:
        parser = TolerantParser(prog="p")
        parser.add_argument("--level", type=int, choices=[1, 2])
        with self.assertRaises(Stopped) as stopped:
            run(["--level", "-1"], parser)
        self.assertTrue(stopped.exception.err.endswith("Example: p --level <1|2>\n"), stopped.exception.err)

    def test_positional_metavar_and_unquoted_rejection(self) -> None:
        def strict(text: str) -> str:
            raise argparse.ArgumentTypeError(f"invalid word {text}")

        parser = TolerantParser(prog="p")
        parser.add_argument("count", type=int, metavar="N")
        parser.add_argument("word", type=strict)
        for argv, example in ((["x", "y"], "p <N> y"), (["1", "y"], "p 1 y")):
            with self.subTest(argv=argv), self.assertRaises(Stopped) as stopped:
                run(argv, parser)
            self.assertTrue(stopped.exception.err.endswith(f"Example: {example}\n"), stopped.exception.err)

    def test_error_naming_an_unknown_argument_keeps_the_words(self) -> None:
        parser = build()
        run(["list", "--file", "f"], parser)
        err = io.StringIO()
        with contextlib.redirect_stderr(err), self.assertRaises(SystemExit):
            parser.error("argument --nope: invalid thing")
        self.assertTrue(err.getvalue().endswith("Example: tool.py list --file f\n"), err.getvalue())

    def test_parsing_twice_folds_once(self) -> None:
        parser = build()
        run(["list", "--status", "OPEN"], parser)
        self.assertEqual(run(["list", "--status", "Answered"], parser)[0].status, ["answered"])

    def test_tool_detected_error_keeps_its_exit_code(self) -> None:
        parser = build()
        args, _ = run(["answer", "a", "--evidence", "e", "--evidence-when", "soon"], parser)
        err = io.StringIO()
        with contextlib.redirect_stderr(err), self.assertRaises(SystemExit) as stop:
            parser.error(f"argument --evidence-when: invalid timestamp {args.evidence_when!r}", 1)
        self.assertEqual(stop.exception.code, 1)
        self.assertTrue(err.getvalue().endswith(
            "Example: tool.py answer a --evidence e --evidence-when <TIMESTAMP>\n"), err.getvalue())

    def test_missing_derived_switch_is_appended(self) -> None:
        parser = build()
        run(["answer", "a", "--evidence", "e"], parser)
        err = io.StringIO()
        with contextlib.redirect_stderr(err), self.assertRaises(SystemExit) as stop:
            parser.error("the following arguments are required: --evidence-where")
        self.assertEqual(stop.exception.code, 2)
        self.assertTrue(err.getvalue().endswith(
            "Example: tool.py answer a --evidence e --evidence-where <EVIDENCE_WHERE>\n"), err.getvalue())


if __name__ == "__main__":
    unittest.main()

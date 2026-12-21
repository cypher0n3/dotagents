#!/usr/bin/env python3
"""Offline tests for cli_tolerance.output (docs/specs/cli-tolerance.md, Agent-Friendly Output)."""

from __future__ import annotations

import io
import unittest
from pathlib import Path

from scratch_env import make_temp_dir
from yaml_lite_test_support import import_lib

cli_tolerance = import_lib("cli_tolerance")
output = cli_tolerance.output


class Terminal(io.StringIO):
    def isatty(self) -> bool:
        return True


class SwitchTests(unittest.TestCase):
    def parser(self):
        parser = cli_tolerance.TolerantParser(prog="tool.py")
        output.add_output_switches(parser)
        return parser

    def test_all_and_full_set_the_same_flag(self) -> None:
        for argv, expected in (([], False), (["--all"], True), (["--full"], True)):
            with self.subTest(argv=argv):
                self.assertIs(cli_tolerance.parse(self.parser(), argv).all, expected)


class CapTests(unittest.TestCase):
    def test_a_short_list_is_unchanged(self) -> None:
        items = list(range(output.MAX_ITEMS))
        self.assertEqual(output.cap(items, False), items)

    def test_a_long_list_is_cut_with_a_rerun_line(self) -> None:
        items = list(range(25))
        self.assertEqual(output.cap(items, False), [*range(20), "... 5 more; rerun with --all"])

    def test_a_pointer_is_named_in_the_cut_line(self) -> None:
        self.assertEqual(output.cap(list(range(21)), False, "a/b.yaml")[-1],
                         "... 1 more; rerun with --all or read a/b.yaml")

    def test_show_all_keeps_every_item(self) -> None:
        items = list(range(50))
        self.assertEqual(output.cap(items, True), items)


class TriageTests(unittest.TestCase):
    ITEMS = [{"s": "ok"}, {"s": "bad", "n": 1}, {"s": "info"}, {"s": "ok"}, {"s": "bad", "n": 2}]

    def triage(self, show_all: bool):
        return output.triage(self.ITEMS, lambda item: item["s"] == "bad", lambda item: item["s"], show_all)

    def test_problems_only_by_default_with_fine_counts(self) -> None:
        shown, counts = self.triage(False)
        self.assertEqual(shown, [{"s": "bad", "n": 1}, {"s": "bad", "n": 2}])
        self.assertEqual(list(counts.items()), [("ok", 2), ("info", 1)])

    def test_show_all_lists_fine_items_after_problems(self) -> None:
        shown, counts = self.triage(True)
        self.assertEqual([item["s"] for item in shown], ["bad", "bad", "ok", "info", "ok"])
        self.assertEqual(counts, {"ok": 2, "info": 1})

    def test_no_items(self) -> None:
        self.assertEqual(output.triage([], bool, str, False), ([], {}))


class SummaryTests(unittest.TestCase):
    def test_plain_summary(self) -> None:
        self.assertEqual(output.summary("2 problems"), "Summary: 2 problems")

    def test_hidden_fine_items_are_named(self) -> None:
        self.assertEqual(output.summary("0 problems", hidden=3),
                         "Summary: 0 problems; 3 fine items not listed; rerun with --all")


class EmitTests(unittest.TestCase):
    def setUp(self) -> None:
        self.state = make_temp_dir(self)
        self.env = {"XDG_STATE_HOME": str(self.state)}
        self.out, self.err = io.StringIO(), io.StringIO()

    def emit(self, text: str) -> None:
        output.emit(text, self.out, self.err, "tool.py", self.env)

    def test_short_output_is_written_as_is(self) -> None:
        text = "a: 1\nSummary: fine\n"
        self.emit(text)
        self.assertEqual((self.out.getvalue(), self.err.getvalue()), (text, ""))
        self.assertFalse((self.state / output.OUTPUT_DIR).exists())

    def test_output_at_the_limit_is_written_as_is(self) -> None:
        text = "x\n" * (output.MAX_LINES - 1) + "Summary: s\n"
        self.emit(text)
        self.assertEqual(self.out.getvalue(), text)

    def test_large_output_is_saved_and_the_path_and_summary_printed(self) -> None:
        text = "x\n" * output.MAX_LINES + "Summary: done\n"
        self.emit(text)
        first, last = self.out.getvalue().splitlines()
        prefix = f"Output: {output.MAX_LINES + 1} lines saved to "
        self.assertTrue(first.startswith(prefix), first)
        saved = Path(first.removeprefix(prefix))
        self.assertEqual(saved.parent, self.state / output.OUTPUT_DIR)
        self.assertTrue(saved.name.startswith("tool.py-") and saved.name.endswith(".txt"))
        self.assertEqual(saved.read_text(encoding="utf-8"), text)
        self.assertEqual(last, "Summary: done")
        self.assertEqual(self.err.getvalue(), "")

    def test_each_save_gets_its_own_file(self) -> None:
        text = "x\n" * (output.MAX_LINES + 1)
        self.emit(text)
        self.emit(text)
        self.assertEqual(len(list((self.state / output.OUTPUT_DIR).iterdir())), 2)

    def test_an_unwritable_state_folder_prints_everything_with_a_note(self) -> None:
        blocker = self.state / "file"
        blocker.write_text("", encoding="utf-8")
        self.env["XDG_STATE_HOME"] = str(blocker)
        text = "x\n" * output.MAX_LINES + "Summary: done\n"
        self.emit(text)
        self.assertEqual(self.out.getvalue(), text)
        self.assertTrue(self.err.getvalue().startswith("Note: cannot save the 201-line output"), self.err.getvalue())


class TerminalTests(unittest.TestCase):
    def test_only_a_terminal_counts(self) -> None:
        self.assertTrue(output.on_terminal(Terminal()))
        self.assertFalse(output.on_terminal(io.StringIO()))
        self.assertFalse(output.on_terminal(object()))


if __name__ == "__main__":
    unittest.main()

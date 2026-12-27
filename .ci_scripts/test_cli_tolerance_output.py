#!/usr/bin/env python3
"""Offline tests for cli_tolerance.output (docs/specs/cli-tolerance.md, Agent-Friendly Output)."""

from __future__ import annotations

import io
import os
import time
import unittest
from unittest import mock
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


BIG = "x\n" * output.MAX_LINES + "Summary: done\n"
DAY = 86400


class EmitTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = make_temp_dir(self)
        self.env = {"TMPDIR": str(self.tmp)}
        self.out, self.err = io.StringIO(), io.StringIO()
        self.folder = self.tmp / f"{output.OUTPUT_DIR}-{os.getuid()}"

    def emit(self, text: str) -> None:
        output.emit(text, self.out, self.err, "tool.py", self.env)

    def saved(self) -> Path:
        first = self.out.getvalue().splitlines()[0]
        return Path(first.split(" saved to ", 1)[1])

    def old_file(self, name: str, days: float) -> Path:
        self.folder.mkdir(exist_ok=True, mode=0o700)
        path = self.folder / name
        path.write_text("old", encoding="utf-8")
        moment = time.time() - days * DAY
        os.utime(path, (moment, moment))
        return path

    def test_short_output_is_written_as_is(self) -> None:
        text = "a: 1\nSummary: fine\n"
        self.emit(text)
        self.assertEqual((self.out.getvalue(), self.err.getvalue()), (text, ""))
        self.assertFalse(self.folder.exists())

    def test_output_at_the_limit_is_written_as_is(self) -> None:
        text = "x\n" * (output.MAX_LINES - 1) + "Summary: s\n"
        self.emit(text)
        self.assertEqual(self.out.getvalue(), text)

    def test_large_output_is_saved_and_the_path_and_summary_printed(self) -> None:
        self.emit(BIG)
        first, last = self.out.getvalue().splitlines()
        prefix = f"Output: {output.MAX_LINES + 1} lines saved to "
        self.assertTrue(first.startswith(prefix), first)
        saved = self.saved()
        self.assertEqual(saved.parent, self.folder)
        self.assertTrue(saved.name.startswith("tool.py-") and saved.name.endswith(".txt"))
        self.assertEqual(saved.read_text(encoding="utf-8"), BIG)
        self.assertEqual(last, "Summary: done")
        self.assertEqual(self.err.getvalue(), "")

    def test_each_save_gets_its_own_file(self) -> None:
        self.emit(BIG)
        self.emit(BIG)
        self.assertEqual(len(list(self.folder.iterdir())), 2)

    def test_the_folder_is_under_the_system_temp_dir_when_tmpdir_is_not_in_the_env(self) -> None:
        self.env = {}
        with mock.patch.object(output.tempfile, "gettempdir", return_value=str(self.tmp)):
            self.emit(BIG)
        self.assertEqual(self.saved().parent, self.folder)

    def test_the_folder_is_private_to_the_user(self) -> None:
        self.emit(BIG)
        self.assertEqual(self.folder.stat().st_mode & 0o777, 0o700)

    def test_a_loose_folder_the_user_owns_is_tightened(self) -> None:
        self.folder.mkdir(mode=0o755)
        self.folder.chmod(0o755)
        self.emit(BIG)
        self.assertEqual(self.folder.stat().st_mode & 0o777, 0o700)
        self.assertEqual(self.saved().parent, self.folder)

    def test_a_symlink_is_refused_and_never_followed(self) -> None:
        target = self.tmp / "elsewhere"
        target.mkdir()
        self.folder.symlink_to(target)
        self.emit(BIG)
        self.assertEqual(self.out.getvalue(), BIG)
        self.assertIn("symlink", self.err.getvalue())
        self.assertTrue(self.err.getvalue().startswith("Note: cannot save the 201-line output"))
        self.assertEqual(list(target.iterdir()), [])

    def test_a_plain_file_in_the_folders_place_is_refused(self) -> None:
        self.folder.write_text("", encoding="utf-8")
        self.emit(BIG)
        self.assertEqual(self.out.getvalue(), BIG)
        self.assertIn("not a folder", self.err.getvalue())

    def test_a_folder_owned_by_another_user_is_refused(self) -> None:
        with mock.patch.object(output, "_user", return_value=os.getuid() + 1):
            self.folder = self.tmp / f"{output.OUTPUT_DIR}-{os.getuid() + 1}"
            self.folder.mkdir(mode=0o700)
            self.emit(BIG)
        self.assertEqual(self.out.getvalue(), BIG)
        self.assertIn("owned by another user", self.err.getvalue())
        self.assertEqual(list(self.folder.iterdir()), [])

    def test_an_unusable_temp_dir_prints_everything_with_a_note(self) -> None:
        self.env = {"TMPDIR": str(self.tmp / "missing")}
        self.emit(BIG)
        self.assertEqual(self.out.getvalue(), BIG)
        self.assertTrue(self.err.getvalue().startswith("Note: cannot save the 201-line output"), self.err.getvalue())

    def test_a_save_deletes_named_files_older_than_thirty_days_and_keeps_the_rest(self) -> None:
        stale = self.old_file("tool.py-abcd1234.txt", 31)
        fresh = self.old_file("tool.py-efgh5678.txt", 29)
        self.emit(BIG)
        self.assertFalse(stale.exists())
        self.assertTrue(fresh.exists())
        self.assertTrue(self.saved().exists())
        self.assertEqual(self.err.getvalue(), "")

    def test_pruning_touches_only_files_the_helper_names(self) -> None:
        other = self.old_file("notes.txt", 90)
        wrong_length = self.old_file("tool.py-abc.txt", 90)
        link = self.folder / "tool.py-linkname.txt"
        link.symlink_to(other)
        os.utime(link, (1, 1), follow_symlinks=False)
        sub = self.folder / "tool.py-subdir12.txt"
        sub.mkdir()
        os.utime(sub, (1, 1))
        self.emit(BIG)
        for path in (other, wrong_length, sub):
            self.assertTrue(path.exists(), path)
        self.assertTrue(link.is_symlink())

    def test_the_days_variable_overrides_thirty(self) -> None:
        self.env["AGENT_TOOL_OUTPUT_DAYS"] = "2"
        stale = self.old_file("tool.py-abcd1234.txt", 3)
        fresh = self.old_file("tool.py-efgh5678.txt", 1)
        self.emit(BIG)
        self.assertEqual((stale.exists(), fresh.exists()), (False, True))
        self.assertEqual(self.err.getvalue(), "")

    def test_a_longer_days_value_keeps_older_files(self) -> None:
        self.env["AGENT_TOOL_OUTPUT_DAYS"] = "90"
        kept = self.old_file("tool.py-abcd1234.txt", 60)
        self.emit(BIG)
        self.assertTrue(kept.exists())

    def test_an_invalid_days_value_warns_and_uses_thirty(self) -> None:
        for value in ("soon", "0", "-5", "1.5", ""):
            with self.subTest(value=value):
                self.err = io.StringIO()
                self.env["AGENT_TOOL_OUTPUT_DAYS"] = value
                stale = self.old_file("tool.py-abcd1234.txt", 31)
                fresh = self.old_file("tool.py-efgh5678.txt", 29)
                self.emit(BIG)
                self.assertIn("AGENT_TOOL_OUTPUT_DAYS", self.err.getvalue())
                self.assertIn("using 30", self.err.getvalue())
                self.assertEqual((stale.exists(), fresh.exists()), (False, True))
                fresh.unlink()

    def test_a_pruning_failure_warns_and_keeps_the_current_output(self) -> None:
        stale = self.old_file("tool.py-abcd1234.txt", 31)
        with mock.patch.object(Path, "unlink", side_effect=PermissionError("denied")):
            self.emit(BIG)
        self.assertTrue(stale.exists())
        self.assertIn("cannot prune", self.err.getvalue())
        self.assertIn("denied", self.err.getvalue())
        self.assertTrue(self.out.getvalue().startswith("Output: "))
        self.assertEqual(self.saved().read_text(encoding="utf-8"), BIG)

    def test_an_unreadable_folder_listing_warns_and_keeps_the_current_output(self) -> None:
        with mock.patch.object(Path, "iterdir", side_effect=PermissionError("denied")):
            self.emit(BIG)
        self.assertIn("cannot prune old saved output", self.err.getvalue())
        self.assertTrue(self.out.getvalue().startswith("Output: "))


class TerminalTests(unittest.TestCase):
    def test_only_a_terminal_counts(self) -> None:
        self.assertTrue(output.on_terminal(Terminal()))
        self.assertFalse(output.on_terminal(io.StringIO()))
        self.assertFalse(output.on_terminal(object()))


if __name__ == "__main__":
    unittest.main()

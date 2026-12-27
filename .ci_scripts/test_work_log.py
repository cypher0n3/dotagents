#!/usr/bin/env python3
"""Offline tests for the work-log commands: add, append, list, show, export, and delete (docs/specs/work-log.md)."""

from __future__ import annotations

import contextlib
import importlib
import io
import os
import re
import subprocess
import sys
import threading
import time
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest import mock

from work_log_test_support import DAY, ENTRY, NOW, WorkLogTestCase, cli, store, yaml_lite


class AddTests(WorkLogTestCase):
    def test_first_add_creates_the_root_file_folder_and_day_file(self) -> None:
        result = self.add("Built it", "--body", "It works.", "--task", "T1", "--repo", "app", "--repo", "lib",
                          "--ref", "abc123")
        path = self.root / "2026-12-usnyc" / f"{DAY}.yaml"
        self.assertEqual(result, {"file": str(path), "log": DAY, "citation": f"{DAY}:1", "created": True})
        self.assertEqual(yaml_lite.load(self.root / "work-log.yaml"),
                         {"timezone": "America/New_York", "created": "2026-12-17T09:30:00-05:00"})
        self.assertEqual(self.day_file(), {
            "meta": {"id": DAY, "timezone": "America/New_York", "created": "2026-12-17T09:30:00-05:00",
                     "last_entry": 1},
            "entries": [{"id": 1, "kind": "done", "title": "Built it", "body": "It works.", "agent": "coder",
                         "task": "T1", "repos": ["app", "lib"], "refs": ["abc123"],
                         "created": "2026-12-17T09:30:00-05:00"}]})

    def test_numbers_rise_and_are_never_reused_after_a_delete(self) -> None:
        self.add("One")
        self.add("Two")
        self.ok("delete", "2", "--force")
        self.assertEqual(self.add("Three")["citation"], f"{DAY}:3")
        self.assertEqual([entry["id"] for entry in self.day_file()["entries"]], [1, 3])
        self.assertEqual(self.day_file()["meta"]["last_entry"], 3)

    def test_a_repeated_key_or_request_adds_nothing(self) -> None:
        self.add("Keyed", "--key", "k1")
        repeat = self.add("Other title", "--key", "k1")
        self.assertEqual((repeat["citation"], repeat["created"]), (f"{DAY}:1", False))
        self.add("Plain")
        again = self.add("Plain")
        self.assertEqual((again["citation"], again["created"]), (f"{DAY}:2", False))
        self.assertEqual(len(self.day_file()["entries"]), 2)

    def test_the_day_is_the_root_zones_date_not_utcs(self) -> None:
        late = datetime(2026, 12, 18, 3, 0, tzinfo=timezone.utc)
        self.assertEqual(self.add(now=late)["log"], DAY)
        self.assertEqual(self.day_file()["entries"][0]["created"], "2026-12-17T22:00:00-05:00")

    def test_kind_is_case_insensitive_and_must_be_known(self) -> None:
        self.ok("add", "Seen", "--kind", "FINDING", "--agent", "coder")
        self.assertEqual(self.day_file()["entries"][0]["kind"], "finding")
        code, _, err = self.run_cli("add", "Odd", "--kind", "idea")
        self.assertEqual(code, 2, err)
        self.assertIn("Example: work_log.py add", err)

    def test_no_host_zone_fails_and_names_the_timezone_command(self) -> None:
        with mock.patch.dict("os.environ", {"TZ": ""}):
            self.fails("add", "Built it", "--kind", "done", message="timezone NAME")
        self.assertFalse(self.root.exists())

    def test_escaped_line_breaks_are_read_in_free_text(self) -> None:
        self.add("Built it", "--body", "First.\\nSecond.")
        self.assertEqual(self.day_file()["entries"][0]["body"], "First.\nSecond.")


class AppendTests(WorkLogTestCase):
    def test_append_adds_a_timestamped_item_with_by_and_kind(self) -> None:
        self.add()
        later = NOW + timedelta(minutes=5)
        result = self.ok("append", "1", "--text", "Merged.", "--kind", "landed", "--agent", "reviewer", now=later)
        self.assertEqual((result["citation"], result["at"]), (f"{DAY}:1", "2026-12-17T09:35:00-05:00"))
        self.ok("append", f"{DAY}:1", "--text", "Shipped.", "--agent", "reviewer", now=later)
        entry = self.day_file()["entries"][0]
        self.assertEqual(entry["appends"], [
            {"at": "2026-12-17T09:35:00-05:00", "by": "reviewer", "kind": "landed", "text": "Merged."},
            {"at": "2026-12-17T09:35:00-05:00", "by": "reviewer", "text": "Shipped."}])
        self.assertEqual(entry["title"], "Built it")

    def test_append_goes_into_the_entrys_own_day_file(self) -> None:
        self.add()
        tomorrow = NOW + timedelta(days=1)
        self.ok("append", f"{DAY}:1", "--text", "Still true.", "--agent", "coder", now=tomorrow)
        self.assertEqual(len(self.day_file()["entries"][0]["appends"]), 1)
        self.assertFalse((self.root / "2026-12-usnyc" / "2026-12-18.yaml").exists())

    def test_append_needs_an_agent_outside_an_agent_home(self) -> None:
        self.add()
        before = self.snapshot()
        code, _, err = self.run_cli("append", "1", "--text", "Merged.")
        self.assertEqual(code, 1)
        self.assertIn("--agent", err)
        self.assertEqual(before, self.snapshot())

    def test_unknown_entries_and_a_clock_behind_are_errors(self) -> None:
        self.add()
        self.fails("append", "9", "--text", "x", "--agent", "a", message="no entry 9")
        self.fails("append", "1", "--text", "x", "--agent", "a", now=NOW - timedelta(minutes=1),
                   message="behind the entry's last time")
        code, _, err = self.run_cli("append", "one", "--text", "x", "--agent", "a")
        self.assertEqual(code, 1)
        self.assertIn("invalid entry citation", err)


class ReadTests(WorkLogTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.add("Built the parser", "--task", "T1", "--repo", "app", "--body", "Uses a table.")
        self.ok("add", "Found a leak", "--kind", "finding", "--agent", "reviewer", now=NOW + timedelta(minutes=1))
        self.ok("append", "2", "--text", "Fixed in abc.", "--kind", "result", "--agent", "coder",
                now=NOW + timedelta(minutes=2))

    def titles(self, *argv: str, now: datetime = NOW + timedelta(minutes=3)) -> list[str]:
        return [entry["title"] for entry in self.ok("list", *argv, now=now)["entries"]]

    def test_list_summarises_todays_entries(self) -> None:
        result = self.ok("list", now=NOW + timedelta(minutes=3))
        self.assertEqual(result["log"], DAY)
        self.assertEqual(result["entries"][1], {
            "citation": f"{DAY}:2", "kind": "finding", "title": "Found a leak", "agent": "reviewer",
            "created": "2026-12-17T09:31:00-05:00", "changed_at": "2026-12-17T09:32:00-05:00",
            "timezone": "America/New_York", "appends": 1})

    def test_list_filters(self) -> None:
        cases = {("--agent", "Reviewer"): ["Found a leak"], ("--task", "T1"): ["Built the parser"],
                 ("--repo", "app"): ["Built the parser"], ("--kind", "finding"): ["Found a leak"],
                 ("--append-kind", "result"): ["Found a leak"], ("--search", "ABC", "-i"): ["Found a leak"],
                 ("--search", "table"): ["Built the parser"], ("--limit", "1"): ["Found a leak"]}
        for argv, expected in cases.items():
            with self.subTest(argv=argv):
                self.assertEqual(self.titles(*argv), expected)

    def test_list_reads_days_and_ranges(self) -> None:
        tomorrow = NOW + timedelta(days=1)
        self.add("Next day", now=tomorrow)
        self.assertEqual(self.titles(now=tomorrow), ["Next day"])
        self.assertEqual(self.titles("--date", "yesterday", now=tomorrow), ["Built the parser", "Found a leak"])
        result = self.ok("list", "--from", "2026-12-16", "--to", "2026-12-19", now=tomorrow)
        self.assertEqual(len(result["files"]), 2)
        self.assertEqual(len(result["entries"]), 3)
        self.assertEqual(self.titles("--date", "2026-12-01"), [])

    def test_a_long_range_lists_the_month_folders_once(self) -> None:
        self.add("Next month", now=NOW + timedelta(days=20))
        (self.root / "notes").mkdir()
        (self.root / "2026-12-usnyc" / "readme.txt").write_text("x\n", encoding="utf-8")
        real_iterdir, real_glob = Path.iterdir, Path.glob
        calls: list[str] = []

        def iterdir(path):
            calls.append(str(path))
            return real_iterdir(path)

        def glob(path, pattern, **kwargs):
            calls.append(f"{path}:{pattern}")
            return real_glob(path, pattern, **kwargs)

        with mock.patch.object(Path, "iterdir", iterdir), mock.patch.object(Path, "glob", glob):
            result = self.ok("list", "--from", "0001-01-01", "--to", "9999-12-31")
        self.assertEqual([entry["title"] for entry in result["entries"]],
                         ["Built the parser", "Found a leak", "Next month"])
        self.assertLess(len(calls), 10, calls)
        self.assertEqual(len(self.ok("list", "--from", "2026-12-18", "--to", "2027-01-31")["entries"]), 1)

    def test_list_ends_with_a_summary_and_caps_long_lists(self) -> None:
        _, out, _ = self.run_cli("list", now=NOW + timedelta(minutes=3))
        self.assertEqual(out.splitlines()[-1], "Summary: 2 entries listed")
        _, out, _ = self.run_cli("list", "--date", "2026-12-01")
        self.assertEqual(out.splitlines()[-1], "Summary: no entries match")
        for number in range(23):
            self.add(f"Item {number}", now=NOW + timedelta(minutes=3))
        listed = self.ok("list", now=NOW + timedelta(minutes=4))["entries"]
        self.assertEqual(len(listed), 21)
        self.assertEqual(listed[-1], "... 5 more; rerun with --all")
        self.assertEqual(len(self.all_entries(now=NOW + timedelta(minutes=4))), 25)

    def test_very_long_list_is_saved_to_a_file(self) -> None:
        for number in range(30):
            self.add(f"Item {number}", now=NOW + timedelta(minutes=3))
        _, out, _ = self.run_cli("list", "--full", now=NOW + timedelta(minutes=4))
        first, last = out.splitlines()
        self.assertRegex(first, r"^Output: \d+ lines saved to .*work_log\.py-.*\.txt$")
        self.assertEqual(last, "Summary: 32 entries listed")

    def test_list_refuses_bad_dates_and_mixed_day_switches(self) -> None:
        for argv in (("--date", "2026-13-01"), ("--from", "2026-12-18", "--to", "2026-12-17"),
                     ("--date", "today", "--from", "2026-12-01"), ("--to", "2026-12-01")):
            with self.subTest(argv=argv):
                code, _, err = self.run_cli("list", *argv)
                self.assertEqual(code, 1, err)
                self.assertIn("Example: work_log.py list", err)

    def test_show_prints_the_whole_entry(self) -> None:
        result = self.ok("show", "2")
        self.assertEqual(result["citation"], f"{DAY}:2")
        self.assertEqual(result["entry"]["appends"][0]["text"], "Fixed in abc.")
        self.assertEqual(self.ok("show", "1", "--date", DAY)["entry"]["title"], "Built the parser")

    def test_export_prints_markdown(self) -> None:
        code, out, err = self.run_cli("export", "--kind", "finding")
        self.assertEqual(code, 0, err)
        self.assertEqual(out, "\n".join([
            "## Work Log", "", f"### {DAY}:2 Found a leak", "", "- Kind: finding",
            "- Created: 2026-12-17T09:31:00-05:00 (America/New_York)", "- Agent: reviewer",
            "- Appends, oldest first:", "  - 2026-12-17T09:32:00-05:00, coder, result: Fixed in abc.", ""]))
        _, out, _ = self.run_cli("export", "--search", "nothing")
        self.assertIn("No entries match.", out)

    def test_readers_take_no_lock_and_write_nothing(self) -> None:
        before = self.snapshot()
        self.ok("list")
        self.ok("show", "1")
        self.run_cli("export")
        self.assertEqual(before, self.snapshot())


class PathLikeInputTests(WorkLogTestCase):
    def test_path_like_dates_and_codes_are_refused_and_touch_nothing_outside_the_root(self) -> None:
        self.add()
        outside = self.base / "outside.yaml"
        outside.write_text("keep\n", encoding="utf-8")
        cases = [("list", "--date", "../outside"), ("list", "--date", f"{DAY}@../x"),
                 ("list", "--date", f"{DAY}@us/nyc"), ("list", "--from", "../../etc"),
                 ("show", f"{DAY}@../../x:1"), ("show", "../1"), ("show", f"{DAY}/..:1"),
                 ("delete", "--log", "--date", "../outside", "--force"),
                 ("delete", f"{DAY}@..:1", "--force"),
                 ("append", f"{DAY}@us/../nyc:1", "--text", "x", "--agent", "a")]
        before = self.snapshot()
        for argv in cases:
            with self.subTest(argv=argv):
                code, _, err = self.run_cli(*argv)
                self.assertEqual(code, 1, err)
                self.assertTrue("invalid date" in err or "invalid entry citation" in err, err)
        self.assertEqual(before, self.snapshot())
        self.assertEqual(outside.read_text(encoding="utf-8"), "keep\n")


class DeleteTests(WorkLogTestCase):
    def test_delete_without_force_changes_nothing_and_prints_the_corrected_command(self) -> None:
        self.add()
        err = self.fails("delete", "1", message="needs --force")
        self.assertIn("Corrected command: work_log.py delete 1 --root", err)
        self.assertTrue(err.rstrip().endswith("--force"), err)
        self.fails("delete", "--log", message="needs --force")

    def test_delete_entries_and_unknown_ids(self) -> None:
        self.add("One")
        self.add("Two")
        self.fails("delete", "1", "7", "--force", message="no entry 7")
        self.assertEqual(self.ok("delete", "1", f"{DAY}:2", "--force")["deleted"], [f"{DAY}:1", f"{DAY}:2"])
        self.assertEqual(self.day_file()["entries"], [])
        self.assertEqual(self.day_file()["meta"]["last_entry"], 2)

    def test_delete_log_removes_the_file_and_keeps_its_lock_and_folder(self) -> None:
        self.add()
        folder = self.root / "2026-12-usnyc"
        result = self.ok("delete", "--log", "--date", DAY, "--force")
        self.assertEqual((result["log"], result["deleted_log"]), (DAY, True))
        self.assertFalse((folder / f"{DAY}.yaml").exists())
        self.assertTrue((folder / f"{DAY}.yaml.lock").exists())
        self.fails("delete", "--log", "--force", message="no day file")
        self.assertEqual(self.add()["citation"], f"{DAY}:1")

    def test_delete_log_waits_for_the_lock_and_leaves_the_same_lock_file(self) -> None:
        self.add()
        path = self.root / "2026-12-usnyc" / f"{DAY}.yaml"
        lock = path.with_name(path.name + ".lock")
        results: list[int] = []

        def deleter() -> None:
            results.append(self.run_cli("delete", "--log", "--force")[0])

        with store.locked(path):
            inode = lock.stat().st_ino
            thread = threading.Thread(target=deleter)
            thread.start()
            time.sleep(0.2)
            self.assertEqual(results, [])
            self.assertTrue(path.exists())
        thread.join(5)
        self.assertEqual(results, [0])
        self.assertFalse(path.exists())
        self.assertEqual(lock.stat().st_ino, inode)

    def test_delete_needs_entries_or_log_but_not_both(self) -> None:
        for argv in (("delete", "--force"), ("delete", "1", "--log", "--force")):
            with self.subTest(argv=argv):
                code, _, err = self.run_cli(*argv)
                self.assertEqual(code, 1, err)
                self.assertIn("Example: work_log.py delete", err)


class ValidationTests(WorkLogTestCase):
    def test_a_hand_edit_that_breaks_a_rule_is_refused(self) -> None:
        self.add()
        path = self.root / "2026-12-usnyc" / f"{DAY}.yaml"
        data = self.day_file()
        data["entries"].append(dict(data["entries"][0]))
        path.write_text(yaml_lite.dumps(data), encoding="utf-8")
        self.fails("list", message="duplicate entry id 1")

    def test_a_low_last_entry_is_repaired_on_write(self) -> None:
        self.add()
        path = self.root / "2026-12-usnyc" / f"{DAY}.yaml"
        path.write_text(path.read_text(encoding="utf-8").replace("last_entry: 1", "last_entry: 0"), encoding="utf-8")
        code, _, err = self.run_cli("list")
        self.assertEqual(code, 0, err)
        self.assertIn("would repair", err)
        self.assertEqual(self.add("Two")["citation"], f"{DAY}:2")

    def test_each_write_takes_the_day_files_lock_once_even_when_it_repairs(self) -> None:
        self.add()
        path = self.root / "2026-12-usnyc" / f"{DAY}.yaml"
        commands = (("add", "Two", "--kind", "note", "--agent", "coder"),
                    ("append", "1", "--text", "x", "--agent", "coder"), ("delete", "1", "--force"))
        for argv in commands:
            with self.subTest(command=argv[0]):
                path.write_text(re.sub(r"last_entry: \d+", "last_entry: 0", path.read_text(encoding="utf-8")),
                                encoding="utf-8")
                taken = []
                locked = store.locked_file.locked
                with mock.patch.object(store.locked_file, "locked",
                                       side_effect=lambda target, *a, **k: taken.append(target) or locked(target)):
                    code, _, err = self.run_cli(*argv)
                self.assertEqual(code, 0, err)
                self.assertIn("repaired", err)
                self.assertEqual(taken.count(path), 1)


class SynonymTests(WorkLogTestCase):
    def test_the_synonym_table_of_cli_tolerance_md(self) -> None:
        self.ok("add", "Built it", "--type", "done", "--agent", "coder", "--dir", str(self.root), root=False)
        self.ok("append", "1", "--message", "Merged.", "--agent", "coder")
        self.ok("append", "1", "--note", "Shipped.", "--agent", "coder", "--type", "landed")
        self.assertEqual([item["text"] for item in self.day_file()["entries"][0]["appends"]], ["Merged.", "Shipped."])
        for argv in (("--query", "built"), ("--since", "yesterday"), ("--since", DAY, "--until", DAY),
                     ("--day", "today")):
            with self.subTest(argv=argv):
                self.assertEqual(len(self.ok("list", *argv)["entries"]), 1)
        self.assertEqual(self.ok("show", "1", "--day", DAY)["citation"], f"{DAY}:1")


class InputTests(WorkLogTestCase):
    def test_a_document_runs_several_adds(self) -> None:
        document = self.base / "ops.yaml"
        document.write_text('- add:\n    title: "One"\n    kind: "done"\n    agent: "coder"\n'
                            '- add:\n    title: "Two"\n    kind: "note"\n    agent: "coder"\n', encoding="utf-8")
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = cli.cli_tolerance.run_with_input(lambda argv: cli.main(argv, now=NOW),
                                                    ["--input", str(document), "--root", str(self.root)])
        self.assertEqual(code, 0, err.getvalue())
        self.assertEqual([entry["status"] for entry in yaml_lite.loads(out.getvalue())["operations"]],
                         ["done", "done"])
        self.assertEqual([entry["title"] for entry in self.day_file()["entries"]], ["One", "Two"])


class ConcurrencyAndAccessTests(WorkLogTestCase):
    WRITERS = 20

    def parallel_adds(self) -> set[str]:
        """Run WRITERS adds at once on the real clock; return every title the root holds afterwards."""
        env = {**os.environ, "PYTHONDONTWRITEBYTECODE": "1"}
        runs = [subprocess.Popen([sys.executable, str(ENTRY), "add", f"Entry {n}", "--kind", "done",
                                  "--agent", "coder", "--root", str(self.root)], env=env, stdin=subprocess.DEVNULL,
                                 stdout=subprocess.DEVNULL, stderr=subprocess.PIPE, text=True)
                for n in range(self.WRITERS)]
        for run in runs:
            _, err = run.communicate(timeout=60)
            self.assertEqual(run.returncode, 0, err)
        # The writers use the real clock, so read every date rather than up to the test's fixed today.
        listed = self.all_entries("--from", "2000-01-01", "--to", "9999-12-31")
        return {entry["title"] for entry in listed}

    def test_parallel_adds_to_a_new_root_lose_no_entry(self) -> None:
        self.assertEqual(self.parallel_adds(), {f"Entry {n}" for n in range(self.WRITERS)})

    def test_parallel_adds_lose_no_entry(self) -> None:
        self.add("First")
        self.assertEqual(self.parallel_adds(), {"First", *(f"Entry {n}" for n in range(self.WRITERS))})

    def test_a_root_file_another_writer_just_created_is_read_not_repaired(self) -> None:
        self.ok("timezone", "Europe/Paris")
        rootfile = importlib.import_module("work_log_lib.rootfile")
        real_read = rootfile.Root._read
        calls = []

        def first_read_misses(root):
            calls.append(1)
            return None if len(calls) == 1 else real_read(root)

        with mock.patch.object(rootfile.Root, "_read", first_read_misses):
            result = self.add()
        self.assertIn("2026-12-frpar", result["file"])

    @unittest.skipIf(os.geteuid() == 0, "root can read any folder")
    def test_an_unreadable_month_folder_is_an_error_line(self) -> None:
        self.add("First")
        folder = next(path for path in self.root.iterdir() if path.is_dir())
        folder.chmod(0)
        self.addCleanup(folder.chmod, 0o755)
        code, _, err = self.run_cli("list", "--from", "2000-01-01")
        self.assertEqual(code, 1)
        self.assertIn("Error: Cannot read", err)


if __name__ == "__main__":
    unittest.main()

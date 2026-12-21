#!/usr/bin/env python3
"""Offline tests for decision-log validation, letters, storage, locking, and the script entry point."""

from __future__ import annotations

import os
import subprocess
import sys
import threading
import time
import unittest
from pathlib import Path
from unittest import mock

from decision_log_test_support import ENTRY, EVIDENCE, LogTestCase, cards, store, yaml_lite

VALID = """meta:
  id: t
  created: '2026-12-11T10:00:00Z'
  last_ruling: 1
open:
  - letter: A
    type: decision
    question: Q?
    options:
      - id: A
        text: x
      - id: B
        text: y
    recommendation:
      option: A
      reason: r
    silent_default:
      text: d
    status: open
    key: k
    created: '2026-12-11T10:00:00Z'
answered:
  - letter: B
    type: decision
    question: Q?
    options:
      - id: A
        text: x
      - id: B
        text: y
    recommendation:
      option: A
      reason: r
    silent_default:
      text: d
    status: answered
    created: '2026-12-11T10:00:00Z'
    answer:
      option: B
      ruling: 1
      evidence:
        quote: q
        where: w
        when: '2026-12-11T10:00:00Z'
      recorded_by:
        pane: outside herdr
      at: '2026-12-11T10:00:00Z'
"""

ANSWER_BLOCK = """    answer:
      option: B
      ruling: 1
      evidence:
        quote: q
        where: w
        when: '2026-12-11T10:00:00Z'
      recorded_by:
        pane: outside herdr
      at: '2026-12-11T10:00:00Z'
"""


class LetterTests(unittest.TestCase):
    def test_letter_round_trip(self) -> None:
        for letter, value in (("A", 1), ("Z", 26), ("AA", 27), ("AZ", 52), ("BA", 53), ("ZZ", 702), ("AAA", 703)):
            with self.subTest(letter=letter):
                self.assertEqual(cards.letter_value(letter), value)
                self.assertEqual(cards.value_letter(value), letter)

    def test_next_letter_after_highest_in_either_section(self) -> None:
        data = {"open": [{"letter": "C"}], "answered": [{"letter": "Z"}]}
        self.assertEqual(cards.next_letter(data), "AA")
        self.assertEqual(cards.next_letter({"open": [], "answered": []}), "A")


class ReorderTests(unittest.TestCase):
    def test_reorder_keeps_key_comments(self) -> None:
        card = yaml_lite.loads("status: open  # still open\n# the question\nquestion: Which?\nletter: A\n")
        cards.reorder(card)
        self.assertEqual(list(card), ["letter", "question", "status"])
        self.assertEqual(yaml_lite.dumps(card),
                         "letter: A\n# the question\nquestion: Which?\nstatus: open  # still open\n")


class ValidationTests(LogTestCase):
    def write(self, text: str) -> None:
        self.path.write_text(text, encoding="utf-8")

    def test_valid_file_loads_and_keeps_comments(self) -> None:
        self.write("# operator decisions\n" + VALID)
        self.assertEqual(self.cards("list", "--status", "all")[1]["ruling"], 1)
        self.add()
        self.assertTrue(self.path.read_text(encoding="utf-8").startswith("# operator decisions\n"))
        self.assertEqual(self.data()["open"][1]["letter"], "C")

    def test_hand_edits_that_break_rules_are_refused(self) -> None:
        cases = {
            "Duplicate letter": VALID.replace("  - letter: B", "  - letter: A"),
            "Two open cards hold key": VALID.replace("answered:\n", "").replace(
                "  - letter: B", "  - letter: B\n    key: k").replace("status: answered", "status: open")
            .replace(ANSWER_BLOCK, "").replace("  created: '2026-12-11T10:00:00Z'\n  last_ruling: 1",
                                               "  created: '2026-12-11T10:00:00Z'\n  last_ruling: 0")
            + "answered: []\n",
            "archived but still open": VALID.replace("status: answered", "status: open").replace(ANSWER_BLOCK, ""),
            "must hold an answer exactly": VALID.replace(ANSWER_BLOCK, ""),
            "must hold closed exactly": VALID.replace("status: answered", "status: withdrawn").replace(
                ANSWER_BLOCK, ""),
            "must name superseded_by": VALID.replace("status: answered", "status: superseded").replace(
                ANSWER_BLOCK, "    closed:\n      reason: x\n      at: '2026-12-11T10:00:00Z'\n"),
            "superseded by unknown card": VALID.replace("status: answered", "status: superseded").replace(
                ANSWER_BLOCK, "    closed:\n      reason: x\n      superseded_by: Q\n"
                              "      at: '2026-12-11T10:00:00Z'\n"),
            "repeats an option ID": VALID.replace("id: B", "id: A"),
            "between 1 and 26 options": VALID.replace(
                "    options:\n      - id: A\n        text: x\n      - id: B\n        text: y\n",
                "    options: []\n", 1),
            "not a prefix of its options": VALID.replace(
                "    recommendation:", "    option_history:\n      - at: '2026-12-11T10:00:00Z'\n        options:\n"
                "          - id: A\n            text: z\n    recommendation:", 1),
            "recommends an unknown option": VALID.replace("option: A\n      reason", "option: C\n      reason", 1),
            "neither option nor note": VALID.replace("      option: B\n      ruling", "      ruling"),
            "answers with an unknown option": VALID.replace("      option: B\n      ruling", "      option: C\n"
                                                            "      ruling"),
            "decisions.yaml:19: $.open[0].status: \"maybe\" is not one of":
                VALID.replace("status: open", "status: maybe"),
            "decisions.yaml:1: multi-line flow collections are not supported": "meta: [unclosed\n",
        }
        for message, text in cases.items():
            with self.subTest(message=message):
                self.write(text)
                self.fails("list", message=message)

    def test_duplicate_ruling_refused(self) -> None:
        second = VALID.split("answered:\n", 1)[1].replace("letter: B", "letter: C")
        self.write(VALID + second)
        self.fails("list", message="Duplicate ruling number: 1")

    def test_root_must_be_a_mapping(self) -> None:
        self.write("- a\n")
        self.fails("list", message="Schema validation failed")


class StorageTests(LogTestCase):
    def test_write_keeps_mode_and_leaves_no_temp_files(self) -> None:
        self.ok("init")
        self.path.chmod(0o600)
        self.add()
        self.assertEqual(self.path.stat().st_mode & 0o777, 0o600)
        leftovers = [p.name for p in self.path.parent.iterdir() if p.name.endswith(".tmp")]
        self.assertEqual(leftovers, [])
        self.assertTrue((self.path.parent / "decisions.yaml.lock").exists())

    def test_failed_rename_reports_error_and_keeps_file(self) -> None:
        self.ok("init")
        with mock.patch("os.replace", side_effect=OSError("disk full")):
            self.fails("init", message="already exists")
            self.fails("add", "Q", "--option", "a", "--option", "b", "--recommend", "A", "--reason", "r",
                       "--default", "d", message="disk full")
        self.assertEqual([p.name for p in self.path.parent.iterdir() if p.name.endswith(".tmp")], [])

    def test_init_creates_parent_directories(self) -> None:
        self.path = self.root / "a" / "b" / "decisions.yaml"
        self.ok("init")
        self.assertTrue(self.path.exists())

    def test_unusable_directory_is_an_error(self) -> None:
        blocker = self.root / "plain-file"
        blocker.write_text("", encoding="utf-8")
        self.path = blocker / "sub" / "decisions.yaml"
        self.fails("init", message="Cannot create")

    def test_unopenable_lock_is_an_error(self) -> None:
        self.ok("init")
        real_open = os.open

        def deny_lock(path, *args, **kwargs):
            if str(path).endswith(".lock"):
                raise PermissionError(13, "Permission denied", str(path))
            return real_open(path, *args, **kwargs)

        with mock.patch("os.open", side_effect=deny_lock):
            self.fails("archive", message="Cannot lock")

    def test_repaired_inline_list_is_reported(self) -> None:
        self.path.write_text(VALID.replace("    key: k\n", "    key: k\n    blocks: [t1, t2]\n"), encoding="utf-8")
        code, _, err = self.run_cli("answer", "A", "--option", "A")
        self.assertEqual(code, 0)
        self.assertIn("rewrote the inline collection at line 21 in block style", err)
        self.assertEqual(self.data()["open"][0]["blocks"], ["t1", "t2"])

    def test_a_repairing_write_takes_the_lock_once(self) -> None:
        self.path.write_text(VALID.replace("    key: k\n", "    key: k\n    blocks: [t1, t2]\n"), encoding="utf-8")
        taken = []
        locked = store.locked_file.locked
        with mock.patch.object(store.locked_file, "locked",
                               side_effect=lambda target, *a, **k: taken.append(target) or locked(target)):
            code, _, err = self.run_cli("answer", "A", "--option", "A")
        self.assertEqual(code, 0, err)
        self.assertIn("repaired", err)
        self.assertEqual(taken, [self.path])

    def test_second_writer_waits_for_the_lock(self) -> None:
        self.ok("init")
        released = threading.Event()
        finished: list[float] = []

        def writer() -> None:
            self.add()
            finished.append(time.monotonic())

        with store.locked(self.path):
            thread = threading.Thread(target=writer)
            thread.start()
            time.sleep(0.2)
            self.assertEqual(finished, [])
            released.set()
        thread.join(5)
        self.assertEqual(len(finished), 1)
        self.assertEqual(self.data()["open"][0]["letter"], "A")


class EntryPointTests(LogTestCase):
    def run_script(self, *argv: str, env_file: bool = False) -> subprocess.CompletedProcess:
        env = dict(os.environ)
        args = [sys.executable, str(ENTRY), *argv]
        if env_file:
            env["DECISION_LOG_FILE"] = str(self.path)
        else:
            args += ["--file", str(self.path)]
        return subprocess.run(args, capture_output=True, text=True, env=env, check=False)

    def test_script_runs_end_to_end(self) -> None:
        self.assertEqual(self.run_script("init", "--log-id", "e2e").returncode, 0)
        added = self.run_script("add", "Q?", "--option", "a", "--option", "b", "--recommend", "B",
                                "--reason", "r", "--default", "d", env_file=True)
        head = f"file: {self.path.resolve()}\nlog: e2e\n"
        self.assertEqual((added.returncode, added.stdout), (0, head + "letter: A\ncreated: true\n"))
        self.assertEqual(self.run_script("check", "A").returncode, 0)
        self.assertEqual(self.run_script("answer", "A", "--option", "A", *EVIDENCE).stdout,
                         head + "letter: A\nstatus: answered\nruling: 1\n")
        self.assertEqual(self.run_script("check", "A").returncode, 3)
        self.assertEqual(self.run_script("check", "B").returncode, 4)

    def test_default_locations_from_script(self) -> None:
        outside = self.root / "elsewhere"
        outside.mkdir()
        result = subprocess.run([sys.executable, str(ENTRY), "init"], cwd=outside,
                                capture_output=True, text=True, check=False)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertTrue((Path(os.environ["XDG_DATA_HOME"]) / "decision-log" / "decisions.yaml").exists())
        captain = self.root / "work" / "agents" / "captain"
        captain.mkdir(parents=True)
        result = subprocess.run([sys.executable, str(ENTRY), "init"], cwd=captain,
                                capture_output=True, text=True, check=False)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertTrue((captain.parent / "_data" / "decisions.yaml").exists())

    def test_usage_errors(self) -> None:
        for argv in ((), ("show",), ("close", "A"), ("add",), ("list", "--status", "bogus"),
                     ("add", "Q", "--type", "x"),
                     ("promote",), ("export",), ("export", "--session", "s", "--format", "html"),
                     ("answer", "A", "--option", "A"), ("answer", "A", "--evidence", "x")):
            with self.subTest(argv=argv):
                self.assertEqual(self.run_script(*argv).returncode, 2)


if __name__ == "__main__":
    unittest.main()

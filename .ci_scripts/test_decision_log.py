#!/usr/bin/env python3
"""Offline tests for the decision-log commands, run in process with a fixed clock."""

from __future__ import annotations

import unittest
from datetime import timedelta
from pathlib import Path

from decision_log_test_support import NOW, LogTestCase, yaml_lite


class InitTests(LogTestCase):
    def test_init_creates_empty_sections_and_ruling_counter(self) -> None:
        self.assertEqual(self.ok("init", "--title", "Ops", "--log-id", "ops"), {"created": True})
        data = self.data()
        self.assertEqual(data["meta"], {"id": "ops", "title": "Ops", "created": "2026-12-11T10:00:00Z",
                                        "last_ruling": 0})
        self.assertEqual((data["open"], data["answered"]), ([], []))

    def test_init_without_title(self) -> None:
        self.ok("init")
        self.assertNotIn("title", self.data()["meta"])

    def test_init_refuses_existing_file(self) -> None:
        self.ok("init")
        self.fails("init", message="already exists")

    def test_commands_need_the_file(self) -> None:
        for argv in (("list",), ("show", "A"), ("check", "A"), ("archive",), ("answer", "A", "--note", "x")):
            with self.subTest(argv=argv):
                self.fails(*argv, message="run init first")


class AddTests(LogTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.ok("init")

    def test_add_assigns_letters_and_writes_full_card(self) -> None:
        self.assertEqual(self.add(), {"letter": "A", "created": True})
        self.assertEqual(self.add("Second?", "--requester", "captain", "--blocks", "t1", "t2",
                                  "--deadline", "24h", "--key", "k"), {"letter": "B", "created": True})
        card = self.data()["open"][1]
        self.assertEqual(list(card), ["letter", "type", "key", "question", "options", "recommendation",
                                      "silent_default", "status", "requester", "blocks", "created"])
        self.assertEqual(card["options"], [{"id": "A", "text": "Left"}, {"id": "B", "text": "Right"}])
        self.assertEqual(card["recommendation"], {"option": "A", "reason": "Shorter."})
        self.assertEqual(card["silent_default"], {"text": "Go left.", "deadline": "2026-12-12T10:00:00Z"})
        self.assertEqual((card["status"], card["blocks"]), ("open", ["t1", "t2"]))

    def test_minimal_card_omits_optional_fields(self) -> None:
        self.add()
        card = self.data()["open"][0]
        for name in ("key", "requester", "blocks"):
            self.assertNotIn(name, card)
        self.assertNotIn("deadline", card["silent_default"])

    def test_deadline_forms(self) -> None:
        for given, stored in (("30m", "2026-12-11T10:30:00Z"), ("2d", "2026-12-13T10:00:00Z"),
                              ("2027-01-01T00:00:00Z", "2027-01-01T00:00:00Z")):
            with self.subTest(given=given):
                letter = self.add(f"Q {given}", "--deadline", given)["letter"]
                self.assertEqual(self.ok("show", letter)["card"]["silent_default"]["deadline"], stored)

    def test_add_errors(self) -> None:
        base = ("add", "Q", "--reason", "r", "--default", "d")
        self.arg_fails(*base, "--option", "only", "--recommend", "A", message="at least two --option")
        self.arg_fails("add", "Q", "--option", "a", "--option", "b", message="A decision needs")
        self.arg_fails(*base, "--option", "a", "--option", "b", "--recommend", "C",
                       message="argument --recommend: 'C' names none of the card's options; options are A (a), B (b)")
        self.usage_fails(*base, "--option", "a", "--option", "b", "--recommend", "A", "--deadline", "soon", code=1,
                         message="argument --deadline: invalid timestamp 'soon'")
        self.fails(*base, "--option", "a", "--option", "", "--recommend", "A", message="Schema validation")

    def test_twenty_six_options_allowed_and_twenty_seven_refused(self) -> None:
        options = [arg for i in range(27) for arg in ("--option", f"o{i}")]
        self.arg_fails("add", "Q", *options, "--recommend", "A", "--reason", "r", "--default", "d",
                       message="between 2 and 26")
        result = self.ok("add", "Q", *options[:52], "--recommend", "Z", "--reason", "r", "--default", "d")
        self.assertEqual(result["letter"], "A")

    def test_key_is_idempotent_while_open(self) -> None:
        self.add("Stuck?", "--key", "stuck:1")
        self.assertEqual(self.add("Stuck again?", "--key", "stuck:1"), {"letter": "A", "created": False})
        self.assertEqual(len(self.data()["open"]), 1)
        self.ok("close", "--key", "stuck:1", "--reason", "cleared")
        self.assertEqual(self.add("Stuck later?", "--key", "stuck:1"), {"letter": "B", "created": True})


class AnswerTests(LogTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.ok("init")
        self.add()
        self.add()

    def test_answer_numbers_rulings_in_answer_order(self) -> None:
        later = NOW + timedelta(hours=1)
        self.assertEqual(self.ok("answer", "B", "--option", "B", "--by", "op", "--record", "rec#7", now=later),
                         {"letter": "B", "status": "answered", "ruling": 1})
        self.assertEqual(self.ok("answer", "A", "--note", "Neither.")["ruling"], 2)
        data = self.data()
        self.assertEqual(data["meta"]["last_ruling"], 2)
        self.assertEqual(data["open"][1]["answer"], {
            "option": "B", "by": "op", "ruling": 1, "record": "rec#7",
            "evidence": [{"quote": "Go with it.", "where": "operator session", "when": "2026-12-11T09:59:00Z"}],
            "recorded_by": {"pane": "outside herdr"}, "at": "2026-12-11T11:00:00Z"})

    def test_ruling_stable_through_archive_and_never_reused(self) -> None:
        self.ok("answer", "A", "--option", "A")
        self.ok("archive")
        self.assertEqual(self.ok("show", "--ruling", "1")["section"], "answered")
        self.add()
        self.assertEqual(self.ok("answer", "C", "--option", "A")["ruling"], 2)

    def test_closed_cards_do_not_consume_rulings(self) -> None:
        self.ok("close", "A", "--reason", "moot")
        self.assertEqual(self.ok("answer", "B", "--option", "A")["ruling"], 1)

    def test_answer_errors(self) -> None:
        self.arg_fails("answer", "A", message="--option or --note")
        self.fails("answer", "Z", "--note", "x", message="No card with letter Z")
        self.ok("answer", "A", "--option", "A")
        self.fails("answer", "A", "--option", "A", message="already answered; pass --revise")


class CloseTests(LogTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.ok("init")
        self.add()
        self.add()

    def test_withdraw(self) -> None:
        self.assertEqual(self.ok("close", "A", "--reason", "moot"), {"closed": ["A"], "status": "withdrawn"})
        self.assertEqual(self.data()["open"][0]["closed"], {"reason": "moot", "at": "2026-12-11T10:00:00Z"})

    def test_supersede(self) -> None:
        self.assertEqual(self.ok("close", "A", "--reason", "merged", "--superseded-by", "B"),
                         {"closed": ["A"], "status": "superseded"})
        self.assertEqual(self.data()["open"][0]["closed"]["superseded_by"], "B")

    def test_close_by_key_closes_open_cards_and_repeats_safely(self) -> None:
        self.add("Q", "--key", "k")
        self.assertEqual(self.ok("close", "--key", "k", "--reason", "cleared"), {"closed": ["C"]})
        self.assertEqual(self.ok("close", "--key", "k", "--reason", "cleared"), {"closed": []})
        self.assertEqual(self.data()["open"][2]["status"], "withdrawn")

    def test_close_errors(self) -> None:
        self.fails("close", "A", "--reason", "x", "--superseded-by", "A", message="cannot supersede itself")
        self.fails("close", "A", "--reason", "x", "--superseded-by", "Q", message="No card with letter Q")
        self.usage_fails("close", "--key", "k", "--reason", "x", "--superseded-by", "B", code=1,
                         message="needs a letter")
        self.ok("close", "A", "--reason", "x")
        self.fails("close", "A", "--reason", "x", message="is withdrawn, not open")


class ArchiveTests(LogTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.ok("init")
        for _ in range(4):
            self.add()
        self.ok("answer", "A", "--option", "A")
        self.ok("close", "C", "--reason", "moot")

    def test_archive_all_resolved(self) -> None:
        self.assertEqual(self.ok("archive"), {"archived": ["A", "C"]})
        data = self.data()
        self.assertEqual([c["letter"] for c in data["open"]], ["B", "D"])
        self.assertEqual([c["letter"] for c in data["answered"]], ["A", "C"])
        self.assertEqual(self.ok("archive"), {"archived": []})

    def test_archive_named(self) -> None:
        self.assertEqual(self.ok("archive", "C"), {"archived": ["C"]})
        self.assertEqual(self.ok("archive", "A"), {"archived": ["A"]})
        self.assertEqual([c["letter"] for c in self.data()["answered"]], ["C", "A"])

    def test_archive_errors(self) -> None:
        self.fails("archive", "A", "B", message="Card B is still open")
        self.ok("archive", "A")
        self.fails("archive", "A", message="already archived")
        self.fails("archive", "Q", message="No card with letter Q")

    def test_letters_continue_after_archive(self) -> None:
        self.ok("archive")
        self.assertEqual(self.add()["letter"], "E")


class ReadTests(LogTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.ok("init")
        self.add("Rate limit for the batch API?", "--deadline", "1h", "--key", "api")
        self.add("Coverage minimum?")
        self.add("Old question?")
        self.ok("answer", "B", "--option", "B", "--note", "Keep eighty percent")
        self.ok("close", "C", "--reason", "moot")
        self.ok("archive", "C")

    def test_list_defaults_to_open(self) -> None:
        expected = {"letter": "A", "type": "decision", "status": "open", "section": "open",
                    "question": "Rate limit for the batch API?", "changed_at": "2026-12-11T10:00:00Z",
                    "deadline": "2026-12-11T11:00:00Z"}
        self.assertEqual(self.cards("list"), [expected])

    def test_list_status_filters(self) -> None:
        listed = self.cards("list", "--status", "all")
        self.assertEqual([(c["letter"], c["section"]) for c in listed], [("A", "open"), ("B", "open"),
                                                                         ("C", "answered")])
        self.assertEqual(listed[1]["ruling"], 1)
        both = self.cards("list", "--status", "answered", "--status", "withdrawn")
        self.assertEqual([c["letter"] for c in both], ["B", "C"])

    def test_list_overdue(self) -> None:
        self.assertEqual(self.cards("list", "--overdue"), [])
        late = self.cards("list", "--overdue", now=NOW + timedelta(hours=2))
        self.assertEqual([(c["letter"], c["overdue"]) for c in late], [("A", True)])

    def test_list_search_key_and_ruling(self) -> None:
        self.assertEqual([c["letter"] for c in self.cards("list", "--status", "all", "--search", "RATE", "-i")], ["A"])
        self.assertEqual([c["letter"] for c in self.cards("list", "--status", "all", "--search", "eighty")], ["B"])
        self.assertEqual([c["letter"] for c in self.cards("list", "--status", "all", "--search", "right")],
                         ["A", "B", "C"])
        self.assertEqual([c["letter"] for c in self.cards("list", "--key", "api")], ["A"])
        self.assertEqual([c["letter"] for c in self.cards("list", "--status", "all", "--ruling", "1")], ["B"])
        self.assertEqual(self.cards("list", "--search", "nothing-like-this"), [])

    def test_show(self) -> None:
        shown = self.ok("show", "C")
        self.assertEqual((shown["section"], shown["card"]["status"]), ("answered", "withdrawn"))
        self.assertEqual(self.ok("show", "--ruling", "1")["card"]["letter"], "B")
        self.fails("show", "Q", message="No card with letter Q")
        self.fails("show", "--ruling", "9", message="No card with ruling 9")

    def test_check_exit_codes(self) -> None:
        cases = (("A", 0, {"letter": "A", "exists": True, "status": "open"}),
                 ("B", 3, {"letter": "B", "exists": True, "status": "answered"}),
                 ("C", 3, {"letter": "C", "exists": True, "status": "withdrawn"}),
                 ("Q", 4, {"letter": "Q", "exists": False}))
        for letter, code, report in cases:
            with self.subTest(letter=letter):
                got_code, out, _ = self.run_cli("check", letter)
                self.assertEqual(got_code, code)
                self.assertIn(f"letter: {letter}", out)
                self.assertEqual(len(out.splitlines()), len(report) + 2)


class ListOutputTests(LogTestCase):
    """list follows Agent-Friendly Output: a capped card list and a summary line last."""

    def setUp(self) -> None:
        super().setUp()
        self.ok("init")

    def test_summary_line_ends_the_output(self) -> None:
        self.add()
        _, out, _ = self.run_cli("list")
        self.assertEqual(out.splitlines()[-1], "Summary: 1 cards listed")
        _, out, _ = self.run_cli("list", "--search", "nothing-like-this")
        self.assertEqual(out.splitlines()[-1], "Summary: no cards match")

    def test_long_list_is_capped_unless_all(self) -> None:
        for _ in range(25):
            self.add()
        listed = self.cards("list")
        self.assertEqual(len(listed), 21)
        self.assertEqual(listed[-1], f"... 5 more; rerun with --all or read {self.path}")
        self.assertEqual(len(self.cards("list", "--all")), 25)
        self.assertEqual(len(self.cards("list", "--full")), 25)

    def test_very_long_output_is_saved_to_a_file(self) -> None:
        for _ in range(40):
            self.add()
        code, out, _ = self.run_cli("list", "--all")
        self.assertEqual(code, 0)
        first, last = out.splitlines()
        self.assertRegex(first, r"^Output: \d+ lines saved to .*decision_log\.py-.*\.txt$")
        self.assertEqual(last, "Summary: 40 cards listed")
        saved = Path(first.split(" saved to ", 1)[1]).read_text(encoding="utf-8")
        self.assertEqual(len(yaml_lite.loads(saved)["cards"]), 40)


if __name__ == "__main__":
    unittest.main()

#!/usr/bin/env python3
"""Offline tests for decision-log `answer --append`: follow-on operator messages added to a recorded answer."""

from __future__ import annotations

import contextlib
import io
import unittest
from datetime import timedelta

from decision_log_test_support import NOW, LogTestCase, cli, yaml_lite

LATER = NOW + timedelta(hours=1)
FOLLOW_ON = ("--evidence-where", "operator session", "--evidence-when", "2026-12-11T10:02:00Z")
OLD_EVIDENCE = {"quote": "Go with it.", "where": "operator session", "when": "2026-12-11T09:59:00Z"}


class AppendTests(LogTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.ok("init", "--log-id", "ops")
        self.add()
        self.ok("answer", "A", "--option", "A", "--note", "Left.")

    def card(self) -> dict:
        return self.ok("show", "A")["card"]

    def test_append_keeps_option_and_ruling_and_adds_evidence(self) -> None:
        result = self.ok("answer", "A", "--append", "Also keep it fast.", *FOLLOW_ON, now=LATER)
        self.assertEqual(result, {"letter": "A", "status": "answered", "ruling": 1, "revisions": 1})
        answer = self.card()["answer"]
        self.assertEqual((answer["option"], answer["ruling"]), ("A", 1))
        self.assertEqual(answer["note"], "Left.\nAlso keep it fast.")
        self.assertEqual(answer["evidence"], [OLD_EVIDENCE, {
            "quote": "Also keep it fast.", "where": "operator session", "when": "2026-12-11T10:02:00Z"}])
        self.assertEqual(answer["at"], "2026-12-11T11:00:00Z")
        self.assertEqual(self.data()["meta"]["last_ruling"], 1)

    def test_old_answer_lands_in_revisions(self) -> None:
        self.ok("answer", "A", "--append", "More.", *FOLLOW_ON, now=LATER)
        card = self.card()
        self.assertEqual(len(card["revisions"]), 1)
        old = card["revisions"][0]
        self.assertEqual((old["note"], old["evidence"], old["at"]), ("Left.", [OLD_EVIDENCE], "2026-12-11T10:00:00Z"))
        self.assertEqual(self.ok("show", "--ruling", "1")["card"]["letter"], "A")

    def test_append_sets_a_note_when_there_was_none(self) -> None:
        self.add()
        self.ok("answer", "B", "--option", "B")
        self.ok("answer", "B", "--append", "Because it is simpler.", *FOLLOW_ON)
        self.assertEqual(self.ok("show", "B")["card"]["answer"]["note"], "Because it is simpler.")

    def test_append_with_option_sets_the_new_option(self) -> None:
        self.ok("answer", "A", "--append", "Make it B.", "--option", "B", *FOLLOW_ON)
        answer = self.card()["answer"]
        self.assertEqual((answer["option"], answer["ruling"], len(answer["evidence"])), ("B", 1, 2))
        self.assertEqual(self.card()["revisions"][0]["option"], "A")

    def test_append_with_an_unknown_option_is_refused(self) -> None:
        self.arg_fails("answer", "A", "--append", "Make it C.", "--option", "C", *FOLLOW_ON, message="'C'")
        self.arg_fails("answer", "A", "--append", "Make it Middle.", "--option", "Middle", *FOLLOW_ON,
                       message="--append cannot add an option")

    def test_append_is_refused_with_evidence_note_or_option_text(self) -> None:
        for flags in (("--evidence", "q"), ("--note", "n"), ("--option-text", "New"), ("--operator",),
                      ("--evidence", ""), ("--note", ""), ("--option-text", "")):
            with self.subTest(flags=flags):
                self.arg_fails("answer", "A", "--append", "More.", *flags, *FOLLOW_ON,
                               message=f"{flags[0]} is not allowed with --append")

    def test_append_on_an_interim_answered_card_keeps_or_recomputes_the_interim_result(self) -> None:
        self.add()
        self.ok("interim", "B", "--option", "B", "--reason", "Right is safer.")
        self.ok("answer", "B", "--option", "B")
        self.assertEqual(self.ok("show", "B")["card"]["answer"]["interim_result"], "confirmed")
        self.ok("answer", "B", "--append", "Still B.", *FOLLOW_ON)
        self.assertEqual(self.ok("show", "B")["card"]["answer"]["interim_result"], "confirmed")
        self.ok("answer", "B", "--append", "Make it A.", "--option", "A", *FOLLOW_ON)
        answer = self.ok("show", "B")["card"]["answer"]
        self.assertEqual((answer["option"], answer["interim_result"]), ("A", "overturned"))
        self.ok("answer", "B", "--append", "Back to B.", "--option", "B", *FOLLOW_ON)
        self.assertEqual(self.ok("show", "B")["card"]["answer"]["interim_result"], "confirmed")

    def test_tool_header_stays_the_first_line_after_an_append(self) -> None:
        self.ok("answer", "A", "--append", "More.", *FOLLOW_ON)
        first = self.path.read_text(encoding="utf-8").splitlines()[0]
        self.assertEqual(first, yaml_lite.Tool("decision-log", "decision_log.py").comment())

    def test_revise_after_an_append_is_accepted_and_append_can_follow_it(self) -> None:
        self.ok("answer", "A", "--append", "More.", *FOLLOW_ON)
        self.assertEqual(self.ok("answer", "A", "--option", "B", "--evidence", "Make it B.", "--revise",
                                 *FOLLOW_ON)["ruling"], 2)
        self.assertEqual(self.ok("answer", "A", "--append", "Because.", *FOLLOW_ON)["ruling"], 2)
        numbers = [entry["ruling"] for entry in (*self.card()["revisions"], self.card()["answer"])]
        self.assertEqual(numbers, [1, 1, 2, 2])
        self.assertEqual(self.data()["meta"]["last_ruling"], 2)

    def test_append_then_revise_operator_on_a_question(self) -> None:
        self.ok("add", "Why?", "--type", "question", "--owner", "operator", "--context", "c")
        self.ok("answer", "B", "--note", "n", "--evidence", "q", "--operator", *FOLLOW_ON)
        self.ok("answer", "B", "--append", "More.", *FOLLOW_ON)
        result = self.ok("answer", "B", "--note", "n2", "--evidence", "q2", "--operator", "--revise", *FOLLOW_ON)
        self.assertEqual(result["ruling"], 3)
        card = self.ok("show", "B")["card"]
        self.assertEqual([entry["ruling"] for entry in (*card["revisions"], card["answer"])], [2, 2, 3])

    def test_append_needs_an_answered_card_and_text(self) -> None:
        self.add()
        self.fails("answer", "B", "--append", "More.", *FOLLOW_ON, message="--revise needs an answered card")
        self.arg_fails("answer", "A", "--append", " ", *FOLLOW_ON, message="empty")

    def test_plain_answer_still_requires_evidence(self) -> None:
        err = io.StringIO()
        with contextlib.redirect_stderr(err), contextlib.redirect_stdout(io.StringIO()), \
                self.assertRaises(SystemExit) as caught:
            cli.main(["answer", "A", "--option", "B", "--revise", "--file", str(self.path)], now=NOW)
        self.assertEqual(caught.exception.code, 2)
        self.assertIn("required: --evidence", err.getvalue())

    def test_second_append_adds_a_third_entry(self) -> None:
        self.ok("answer", "A", "--append", "One.", *FOLLOW_ON)
        self.ok("answer", "A", "--append", "Two.", *FOLLOW_ON, now=LATER)
        card = self.card()
        self.assertEqual([entry["quote"] for entry in card["answer"]["evidence"]], ["Go with it.", "One.", "Two."])
        self.assertEqual(card["answer"]["note"], "Left.\nOne.\nTwo.")
        self.assertEqual(len(card["revisions"]), 2)

    def test_show_lists_entries_in_order_and_search_and_export_cover_them(self) -> None:
        self.ok("answer", "A", "--append", "Mention zebra here.", *FOLLOW_ON)
        out = self.run_cli("show", "A")[1]
        self.assertIn("Mention zebra here.", out)
        shown = yaml_lite.loads(out)["card"]["answer"]["evidence"]
        self.assertEqual([entry["quote"] for entry in shown], ["Go with it.", "Mention zebra here."])
        self.assertEqual([c["letter"] for c in self.cards("list", "--status", "all", "--search", "zebra")], ["A"])
        self.assertEqual(self.cards("list", "--status", "all")[0]["quote"], "Go with it.")
        self.add("Which session?", "--session", "s1")
        self.ok("answer", "B", "--option", "A")
        self.ok("answer", "B", "--append", "Later words.", *FOLLOW_ON)
        export = self.run_cli("export", "--session", "s1")[1]
        self.assertIn('- "Go with it."', export)
        self.assertIn('- "Later words."', export)


class OldShapeTests(LogTestCase):
    def test_single_quote_evidence_loads_and_is_written_back_as_a_list(self) -> None:
        self.ok("init", "--log-id", "ops")
        self.add()
        self.ok("answer", "A", "--option", "A")
        data = yaml_lite.load(self.path)
        data["open"][0]["answer"]["evidence"] = dict(OLD_EVIDENCE)
        self.path.write_text(yaml_lite.dumps(data), encoding="utf-8")
        code, out, err = self.run_cli("show", "A")
        self.assertEqual(code, 0, err)
        self.assertIn("evidence", out)
        self.assertEqual(self.data()["open"][0]["answer"]["evidence"], OLD_EVIDENCE)
        code, _, err = self.run_cli("answer", "A", "--append", "More.", *FOLLOW_ON)
        self.assertEqual(code, 0, err)
        self.assertIn("read the evidence of the current answer in card A as a one-entry list", err)
        written = self.data()["open"][0]
        self.assertEqual(written["answer"]["evidence"][0], OLD_EVIDENCE)
        self.assertEqual(written["revisions"][0]["evidence"], [OLD_EVIDENCE])

    def test_old_evidence_in_a_revision_is_named_as_a_revision(self) -> None:
        self.ok("init", "--log-id", "ops")
        self.add()
        self.ok("answer", "A", "--option", "A")
        self.ok("answer", "A", "--append", "More.", *FOLLOW_ON)
        data = yaml_lite.load(self.path)
        data["open"][0]["revisions"][0]["evidence"] = dict(OLD_EVIDENCE)
        self.path.write_text(yaml_lite.dumps(data), encoding="utf-8")
        code, _, err = self.run_cli("show", "A")
        self.assertEqual(code, 0, err)
        self.assertIn("read the evidence of a revision in card A as a one-entry list", err)
        self.assertNotIn("current answer", err)


if __name__ == "__main__":
    unittest.main()

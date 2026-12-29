#!/usr/bin/env python3
"""Offline tests for decision-log interim rulings: an agent acting before the operator answers."""

from __future__ import annotations

import os
import unittest
from unittest import mock

from decision_log_test_support import LogTestCase, store

INTERIM = ("interim", "A", "--option", "B", "--reason", "Right is safer.")
RULING = ("add", "R.", "--type", "ruling", "--evidence", "e", "--evidence-where", "w")


class InterimTests(LogTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.ok("init", "--log-id", "ops")
        self.add()

    def test_interim_records_the_option_reason_caller_and_time(self) -> None:
        with mock.patch.dict(os.environ, {"HERDR_PANE_ID": "p9"}), \
                mock.patch("fleet_config.caller.shutil.which", return_value=None):
            self.assertEqual(self.ok(*INTERIM), {"letter": "A", "status": "interim"})
        card = self.data()["open"][0]
        self.assertEqual(card["status"], "interim")
        self.assertEqual(card["interim"], {"option": "B", "reason": "Right is safer.", "applied_by": "p9",
                                           "at": "2026-12-11T10:00:00Z"})
        keys = list(card)
        self.assertLess(keys.index("status"), keys.index("interim"))

    def test_applied_by_is_the_agent_name_when_one_resolves(self) -> None:
        with mock.patch.dict(os.environ, {"HERDR_PANE_ID": "p9"}), \
                mock.patch("fleet_config.resolve_caller") as resolve:
            resolve.return_value = mock.Mock(name="caller", notes=[])
            resolve.return_value.name = "bond"
            self.ok(*INTERIM)
        self.assertEqual(self.data()["open"][0]["interim"]["applied_by"], "bond")

    def test_applied_by_without_a_pane_or_agent(self) -> None:
        self.ok(*INTERIM)
        self.assertEqual(self.data()["open"][0]["interim"]["applied_by"], "outside herdr")

    def test_option_resolves_by_text_and_unknown_option_is_refused(self) -> None:
        self.ok("interim", "A", "--option", "Right", "--reason", "r")
        self.assertEqual(self.data()["open"][0]["interim"]["option"], "B")

    def test_unknown_option_and_missing_reason_write_nothing(self) -> None:
        self.arg_fails("interim", "A", "--option", "Q", "--reason", "r", message="--option")
        self.usage_fails("interim", "A", "--option", "B", code=2, message="--reason")

    def test_interim_is_refused_on_cards_that_are_not_open(self) -> None:
        self.ok(*INTERIM)
        self.fails(*INTERIM, message="Card A is interim, not open")
        self.add()
        self.ok("answer", "B", "--option", "A")
        self.fails("interim", "B", "--option", "A", "--reason", "r", message="Card B is answered, not open")
        self.add()
        self.ok("close", "C", "--reason", "gone")
        self.fails("interim", "C", "--option", "A", "--reason", "r", message="Card C is withdrawn, not open")

    def test_interim_is_refused_on_a_question_without_options(self) -> None:
        self.ok("add", "Why?", "--type", "question", "--owner", "operator", "--context", "c")
        self.fails("interim", "B", "--option", "A", "--reason", "r", message="no options")

    def test_interim_works_on_a_question_with_options(self) -> None:
        self.ok("add", "Pick?", "--type", "question", "--owner", "operator", "--context", "c", "--option", "ex",
                "--option", "why")
        self.ok("interim", "B", "--option", "why", "--reason", "r")
        self.assertEqual(self.data()["open"][1]["status"], "interim")

    def test_an_interim_card_is_listed_as_open_and_found_by_status(self) -> None:
        self.ok(*INTERIM)
        self.assertEqual([card["letter"] for card in self.cards("list")], ["A"])
        self.assertEqual(self.cards("list")[0]["status"], "interim")
        self.assertEqual([card["letter"] for card in self.cards("list", "--status", "interim")], ["A"])
        self.assertEqual(self.cards("list", "--status", "open"), [])

    def test_an_interim_card_still_blocks(self) -> None:
        self.ok(*INTERIM)
        self.assertEqual(self.run_cli("check", "A")[0], 0)
        self.fails("archive", "A", message="still open")
        code, out, err = self.run_cli("archive")
        self.assertEqual(code, 0, err)
        self.assertIn("archived: []", out)
        self.assertEqual(self.data()["open"][0]["letter"], "A")

    def test_key_still_finds_the_interim_card(self) -> None:
        self.add("Keyed?", "--key", "k")
        self.ok("interim", "B", "--option", "A", "--reason", "r")
        self.assertEqual(self.add("Keyed?", "--key", "k"), {"letter": "B", "created": False})


class InterimAnswerTests(LogTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.ok("init", "--log-id", "ops")
        self.add()
        self.ok(*INTERIM)

    def test_the_same_option_confirms(self) -> None:
        self.assertEqual(self.ok("answer", "A", "--option", "B")["status"], "answered")
        card = self.data()["open"][0]
        self.assertEqual(card["answer"]["interim_result"], "confirmed")
        self.assertEqual(card["interim"]["option"], "B")

    def test_another_option_or_a_note_overturns(self) -> None:
        self.ok("answer", "A", "--option", "A")
        self.assertEqual(self.data()["open"][0]["answer"]["interim_result"], "overturned")
        self.add()
        self.ok("interim", "B", "--option", "A", "--reason", "r")
        self.ok("answer", "B", "--note", "Neither.")
        self.assertEqual(self.data()["open"][1]["answer"]["interim_result"], "overturned")

    def test_a_plain_answer_has_no_interim_result(self) -> None:
        self.add()
        self.ok("answer", "B", "--option", "A")
        self.assertNotIn("interim_result", self.data()["open"][1]["answer"])
        self.assertNotIn("interim", self.data()["open"][1])

    def test_revising_does_not_add_a_result_to_the_new_answer(self) -> None:
        self.ok("answer", "A", "--option", "B")
        self.ok("answer", "A", "--option", "A", "--revise")
        card = self.data()["open"][0]
        self.assertNotIn("interim_result", card["answer"])
        self.assertEqual(card["revisions"][0]["interim_result"], "confirmed")

    def test_close_and_supersede_close_an_interim_card_and_keep_the_audit(self) -> None:
        self.ok("close", "A", "--reason", "moot")
        card = self.data()["open"][0]
        self.assertEqual((card["status"], card["interim"]["option"]), ("withdrawn", "B"))
        self.add()
        self.ok("interim", "B", "--option", "A", "--reason", "r")
        self.ok(*RULING, "--supersedes", "B")
        self.assertEqual(self.data()["open"][1]["status"], "superseded")

    def test_close_by_key_closes_an_interim_card(self) -> None:
        self.add("K?", "--key", "k")
        self.ok("interim", "B", "--option", "A", "--reason", "r")
        self.assertEqual(self.ok("close", "--key", "k", "--reason", "gone"), {"closed": ["B"]})


class InterimCheckTests(LogTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.ok("init", "--log-id", "ops")
        self.add()
        self.ok(*INTERIM)

    def invalid(self, mutate) -> None:
        data = self.data()
        mutate(data["open"][0])
        with self.assertRaises(Exception):
            store.validate(data)

    def test_the_stored_interim_card_is_valid(self) -> None:
        store.validate(self.data())

    def test_interim_status_needs_the_block(self) -> None:
        self.invalid(lambda card: card.pop("interim"))

    def test_the_block_is_refused_on_an_open_card(self) -> None:
        self.invalid(lambda card: card.update(status="open"))

    def test_the_block_must_name_an_option_the_card_holds(self) -> None:
        self.invalid(lambda card: card["interim"].update(option="Z"))

    def test_the_block_shape_is_checked(self) -> None:
        self.invalid(lambda card: card["interim"].pop("reason"))
        self.invalid(lambda card: card["interim"].update(extra="x"))

    def test_an_interim_result_needs_the_block_and_the_block_needs_a_result_once_answered(self) -> None:
        self.ok("answer", "A", "--option", "B")
        data = self.data()
        store.validate(data)
        del data["open"][0]["interim"]
        with self.assertRaises(Exception):
            store.validate(data)
        data = self.data()
        del data["open"][0]["answer"]["interim_result"]
        with self.assertRaises(Exception):
            store.validate(data)

    def test_an_unknown_interim_result_is_refused(self) -> None:
        self.ok("answer", "A", "--option", "B")
        data = self.data()
        data["open"][0]["answer"]["interim_result"] = "maybe"
        with self.assertRaises(Exception):
            store.validate(data)


if __name__ == "__main__":
    unittest.main()

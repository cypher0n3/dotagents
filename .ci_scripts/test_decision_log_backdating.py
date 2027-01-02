#!/usr/bin/env python3
"""Offline tests for decision_log.py add --at (docs/specs/decision-log.md, Historical Cards; R-FLEET-240)."""

from __future__ import annotations

import unittest

from decision_log_test_support import NOW, LogTestCase, cards

PAST = "2026-11-03T14:05:00Z"
RECORDED = cards.timestamp(NOW)


class BackdatedCardTests(LogTestCase):
    """A backdated card holds the past time and its mark, and changes nothing else."""

    def setUp(self) -> None:
        super().setUp()
        self.ok("init")

    def times(self, index: int = -1) -> tuple:
        """Return created, historical, and recorded_at of an open card."""
        card = self.data()["open"][index]
        return card["created"], card.get("historical"), card.get("recorded_at")

    def test_at_dates_the_card_and_marks_it(self) -> None:
        self.add("Now?")
        before = self.data()["open"][0]
        self.assertEqual(self.add("Then?", "--at", "2026-11-03 16:05+02:00"), {"letter": "B", "created": True})
        self.assertEqual(self.times(), (PAST, True, RECORDED))
        self.assertEqual(self.data()["open"][0], before)
        self.assertEqual(self.times(0), (RECORDED, None, None))

    def test_a_date_is_the_start_of_that_utc_day_and_is_reported(self) -> None:
        code, _, err = self.run_cli("add", "Then?", "--type", "question", "--owner", "ann", "--context", "c",
                                    "--at", " 2026-11-03 ")
        self.assertEqual((code, err), (0, "Note: defaulted --at to 2026-11-03T00:00:00Z\n"))
        self.assertEqual(self.times()[0], "2026-11-03T00:00:00Z")

    def test_the_current_time_is_accepted_and_a_later_one_is_refused(self) -> None:
        self.add("Now?", "--at", RECORDED)
        for value in ("2026-12-11T10:00:01Z", "2026-12-12"):
            with self.subTest(value=value):
                self.arg_fails("add", "Later?", "--at", value, message="it is in the future")

    def test_an_invalid_time_is_a_usage_error(self) -> None:
        for value in ("yesterday", "2026-02-30", ""):
            with self.subTest(value=value):
                self.arg_fails("add", "Then?", "--at", value, message="argument --at: invalid timestamp")

    def test_a_repeat_matches_only_the_same_historical_card(self) -> None:
        self.add("Same?")
        self.assertEqual(self.add("Same?", "--at", RECORDED)["letter"], "B")
        self.assertEqual(self.add("Same?", "--at", PAST)["letter"], "C")
        self.assertEqual(self.add("Same?", "--at", PAST), {"letter": "C", "created": False})

    def test_a_deadline_duration_counts_from_now(self) -> None:
        self.add("Then?", "--at", PAST, "--deadline", "24h")
        self.assertEqual(self.data()["open"][0]["silent_default"]["deadline"], "2026-12-12T10:00:00Z")

    def test_reads_show_the_mark(self) -> None:
        self.add("Then?", "--at", PAST, "--session", "s")
        self.add("Now?", "--session", "s")
        listed = self.cards("list")
        self.assertEqual((listed[0]["changed_at"], listed[0]["historical"], listed[0]["recorded_at"]),
                         (PAST, True, RECORDED))
        self.assertNotIn("historical", listed[1])
        self.assertEqual(self.ok("show", "A")["card"]["recorded_at"], RECORDED)
        out = self.run_cli("export", "--session", "s")[1]
        self.assertEqual(out.count(f"- Historical: dated {PAST}, recorded {RECORDED}\n"), 1)
        self.assertEqual(out.count("Historical"), 1)

    def test_a_backdated_card_is_answered_with_past_evidence(self) -> None:
        self.add("Then?", "--at", PAST)
        self.ok("answer", "A", "--option", "A", "--evidence", "Left.", "--evidence-where", "chat",
                "--evidence-when", "2026-11-04T08:00:00Z")
        card = self.data()["open"][0]
        self.assertEqual((card["created"], card["answer"]["evidence"][0]["when"], card["answer"]["at"]),
                         (PAST, "2026-11-04T08:00:00Z", RECORDED))

    def test_a_hand_edit_that_drops_half_the_mark_is_refused(self) -> None:
        self.add("Then?", "--at", PAST)
        text = self.path.read_text(encoding="utf-8")
        self.path.write_text(text.replace("historical: true", ""), encoding="utf-8")
        self.fails("list", message="both historical and recorded_at")


if __name__ == "__main__":
    unittest.main()

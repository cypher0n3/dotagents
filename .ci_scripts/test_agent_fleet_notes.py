#!/usr/bin/env python3
"""Tests for agent notes to the operator (R-FLEET-162 through R-FLEET-171)."""

from __future__ import annotations

import contextlib
import tempfile
import unittest
from pathlib import Path

from agent_fleet_test_support import NO_XDG_ENV, lib
from test_agent_fleet_policy import CliCase

notes = lib("notes")
policy_mod = lib("policy")


def policy_with(notes_value: object) -> dict:
    return dict(policy_mod.DEFAULT_POLICY, captains=[policy_mod.new_captain("work_area", "/srv/x", NO_XDG_ENV)],
                notify={"notes": notes_value})


def settings(policy: dict) -> dict:
    return notes.settings(policy_mod.with_defaults(policy))


class SettingsTests(unittest.TestCase):
    def test_defaults_when_absent(self) -> None:
        expected = {"title_max": 60, "body_max": 300,
                    "urgent": {"per_sender_seconds": 900, "quiet_hours": "send"},
                    "fyi": {"per_fleet_seconds": 3600, "quiet_hours": "hold"}}
        self.assertEqual(settings({}), expected)
        self.assertEqual(settings({"notify": {"desktop": "on"}}), expected)

    def test_each_key_overrides_alone(self) -> None:
        merged = settings({"notify": {"notes": {"body_max": 200, "fyi": {"quiet_hours": "drop"}}}})
        self.assertEqual(merged["body_max"], 200)
        self.assertEqual(merged["title_max"], 60)
        self.assertEqual(merged["fyi"], {"per_fleet_seconds": 3600, "quiet_hours": "drop"})
        self.assertEqual(merged["urgent"], {"per_sender_seconds": 900, "quiet_hours": "send"})

    def test_settings_never_change_the_defaults(self) -> None:
        settings({"notify": {"notes": {"urgent": {"per_sender_seconds": 0}}}})
        self.assertEqual(settings({})["urgent"]["per_sender_seconds"], 900)


class PolicyValidationTests(unittest.TestCase):
    def test_every_key_in_range_is_valid(self) -> None:
        valid = {"title_max": 1, "body_max": 400,
                 "urgent": {"per_sender_seconds": 0, "quiet_hours": "hold"},
                 "fyi": {"per_fleet_seconds": 0, "quiet_hours": "drop"}}
        self.assertEqual(policy_mod.policy_errors(policy_with(valid)), [])
        self.assertEqual(policy_mod.policy_errors(policy_with({})), [])

    def test_unknown_key_or_out_of_range_value_is_refused(self) -> None:
        bad = [{"bell": True}, {"title_max": 0}, {"title_max": 201}, {"body_max": 0}, {"body_max": 401},
               {"title_max": "60"}, {"urgent": {"per_sender_seconds": -1}}, {"urgent": {"quiet_hours": "drop"}},
               {"urgent": {"per_fleet_seconds": 60}}, {"fyi": {"per_fleet_seconds": -1}},
               {"fyi": {"quiet_hours": "later"}}, {"fyi": {"per_sender_seconds": 60}}, {"normal": {}}]
        for value in bad:
            with self.subTest(value=value):
                self.assertTrue(policy_mod.policy_errors(policy_with(value)))


class PolicySetTests(CliCase):
    def test_set_validates_note_keys(self) -> None:
        self.seed()
        self.assertEqual(self.cli("set", "notify.notes.fyi.quiet_hours", "send")[0], 0)
        self.assertEqual(self.cli("get", "notify.notes.fyi.quiet_hours")[1], "send\n")
        code, _, err = self.cli("set", "notify.notes.title_max", "500")
        self.assertEqual(code, 1)
        self.assertIn("title_max", err)
        self.assertEqual(self.cli("get", "notify.notes.title_max")[0], 1)


class ContentTests(unittest.TestCase):
    limits = settings({})

    def test_title_and_body_within_limits_are_kept_whole(self) -> None:
        title, body = "t" * 60, "line one\nline two" + "b" * 283
        checked = notes.content(title, body, "", self.limits)
        self.assertEqual((checked.title, checked.body, checked.link), (title, body, ""))

    def test_over_limit_is_refused_naming_the_limit_never_truncated(self) -> None:
        cases = [("t" * 61, "body", "--title: has 61 characters; the limit is 60 (notify.notes.title_max)"),
                 ("title", "b" * 301, "--body: has 301 characters; the limit is 300 (notify.notes.body_max)")]
        for title, body, message in cases:
            with self.subTest(message=message), self.assertRaises(notes.NoteError) as caught:
                notes.content(title, body, "", self.limits)
            self.assertEqual(str(caught.exception), f"argument {message}")

    def test_policy_limits_apply(self) -> None:
        limits = settings({"notify": {"notes": {"title_max": 5}}})
        self.assertEqual(notes.content("12345", "b", "", limits).title, "12345")
        with self.assertRaises(notes.NoteError):
            notes.content("123456", "b", "", limits)

    def test_empty_title_or_body_is_refused(self) -> None:
        for title, body, switch in (("", "b", "--title"), ("t", " \n ", "--body")):
            with self.subTest(switch=switch), self.assertRaises(notes.NoteError) as caught:
                notes.content(title, body, "", self.limits)
            self.assertEqual(str(caught.exception), f"argument {switch}: is empty")

    def test_title_is_one_line_and_body_keeps_only_line_breaks(self) -> None:
        checked = notes.content("a\nb\x1b", "one\r\ntwo\x1b[31m\x07\nthree\u2028", "", self.limits)
        self.assertEqual(checked.title, "a b")
        self.assertEqual(notes.content("x\ty\u2028z", "b", "", self.limits).title, "x y z")
        self.assertEqual(checked.body, "one\ntwo[31m\nthree")

    def test_local_path_becomes_absolute_file_url(self) -> None:
        with tempfile.TemporaryDirectory() as folder:
            log = Path(folder) / "ci log.txt"
            log.write_text("x", encoding="utf-8")
            checked = notes.content("t", "b", str(log), self.limits)
            self.assertEqual(checked.link, log.resolve().as_uri())
            self.assertTrue(checked.link.startswith("file:///"))
            self.assertIn("ci%20log.txt", checked.link)
            with contextlib.chdir(folder):
                self.assertEqual(notes.content("t", "b", "ci log.txt", self.limits).link, log.resolve().as_uri())

    def test_https_url_is_kept(self) -> None:
        url = "https://ci.example.com/run/42"
        self.assertEqual(notes.content("t", "b", url, self.limits).link, url)

    def test_an_http_link_is_refused_with_the_https_remedy(self) -> None:
        with self.assertRaises(notes.NoteError) as caught:
            notes.content("t", "b", "http://ci.example.com/run/42", self.limits)
        self.assertIn("(http:// is not accepted; use https://)", str(caught.exception))

    def test_the_https_scheme_is_read_in_any_case_and_after_spaces(self) -> None:
        for link in ("HTTPS://ci.example.com/run/42", " https://ci.example.com/run/42 "):
            with self.subTest(link=link):
                self.assertEqual(notes.content("t", "b", link, self.limits).link, link.strip())

    def test_an_http_link_in_any_case_or_after_spaces_gets_the_remedy(self) -> None:
        for link in ("HTTP://ci.example.com", "  http://ci.example.com"):
            with self.subTest(link=link), self.assertRaises(notes.NoteError) as caught:
                notes.content("t", "b", link, self.limits)
            self.assertIn("(http:// is not accepted; use https://)", str(caught.exception))

    def test_other_links_are_refused(self) -> None:
        for link in ("https://", "/no/such/file/anywhere", "ftp://x", " "):
            with self.subTest(link=link), self.assertRaises(notes.NoteError) as caught:
                notes.content("t", "b", link, self.limits)
            self.assertIn("is neither an existing local path nor an https:// URL", str(caught.exception))


def past(at: float, level: str = "fyi", sender: str = "captain", *, shown: bool = True, held: bool = False):
    return notes.Past(at=at, level=level, sender=sender, shown=shown, held=held)


class GateTests(unittest.TestCase):
    limits = settings({})

    def gate(self, level: str, history: list, *, sender: str = "captain", now: float = 10_000.0, quiet: bool = False,
             limits: dict | None = None):
        return notes.gate(level, sender, now, quiet=quiet, history=history, limits=limits or self.limits)

    def test_first_note_of_each_level_is_shown(self) -> None:
        for level in notes.LEVELS:
            self.assertEqual(self.gate(level, []), notes.Gate(True))

    def test_urgent_limit_is_per_sender_for_15_minutes(self) -> None:
        history = [past(10_000.0 - 899, "urgent", "Captain")]
        self.assertEqual(self.gate("urgent", history), notes.Gate(False, "rate limit", held=True))
        self.assertEqual(self.gate("urgent", history, sender="coord"), notes.Gate(True))
        self.assertEqual(self.gate("urgent", [past(10_000.0 - 900, "urgent")]), notes.Gate(True))

    def test_fyi_limit_is_per_fleet_for_an_hour(self) -> None:
        history = [past(10_000.0 - 3599, "fyi", "coord")]
        self.assertEqual(self.gate("fyi", history), notes.Gate(False, "rate limit", held=True))
        self.assertEqual(self.gate("fyi", [past(10_000.0 - 3600, "fyi", "coord")]), notes.Gate(True))

    def test_levels_do_not_limit_each_other(self) -> None:
        self.assertEqual(self.gate("fyi", [past(9_999.0, "urgent")]), notes.Gate(True))
        self.assertEqual(self.gate("urgent", [past(9_999.0, "fyi")]), notes.Gate(True))

    def test_only_shown_notes_count_against_the_limit(self) -> None:
        history = [past(9_999.0, "urgent", shown=False, held=True), past(9_999.0, "fyi", shown=False)]
        self.assertEqual(self.gate("urgent", history), notes.Gate(True))
        self.assertEqual(self.gate("fyi", history), notes.Gate(True))

    def test_zero_interval_turns_the_limit_off(self) -> None:
        off = {"urgent": {"per_sender_seconds": 0}, "fyi": {"per_fleet_seconds": 0}}
        limits = settings({"notify": {"notes": off}})
        for level in notes.LEVELS:
            self.assertEqual(self.gate(level, [past(9_999.0, level)], limits=limits), notes.Gate(True))

    def test_policy_interval_applies(self) -> None:
        limits = settings({"notify": {"notes": {"fyi": {"per_fleet_seconds": 60}}}})
        self.assertEqual(self.gate("fyi", [past(10_000.0 - 61)], limits=limits), notes.Gate(True))
        self.assertFalse(self.gate("fyi", [past(10_000.0 - 59)], limits=limits).show)

    def test_quiet_hours_by_default_send_urgent_and_hold_fyi(self) -> None:
        self.assertEqual(self.gate("urgent", [], quiet=True), notes.Gate(True))
        self.assertEqual(self.gate("fyi", [], quiet=True), notes.Gate(False, "quiet hours", held=True))

    def test_quiet_hours_policy_choices(self) -> None:
        cases = [("urgent", "hold", notes.Gate(False, "quiet hours", held=True)),
                 ("fyi", "send", notes.Gate(True)),
                 ("fyi", "drop", notes.Gate(False, "quiet hours", held=False))]
        for level, choice, expected in cases:
            limits = settings({"notify": {"notes": {level: {"quiet_hours": choice}}}})
            with self.subTest(level=level, choice=choice):
                self.assertEqual(self.gate(level, [], quiet=True, limits=limits), expected)
                self.assertEqual(self.gate(level, [], quiet=False, limits=limits), notes.Gate(True))


class HeldLineTests(unittest.TestCase):
    @staticmethod
    def clock(moment: float) -> str:
        return f"@{int(moment)}"

    def test_no_held_notes_add_no_line(self) -> None:
        self.assertEqual(notes.held_line([], self.clock), "")
        self.assertEqual(notes.held_line([past(1.0), past(2.0, shown=False)], self.clock), "")

    def test_counts_held_notes_since_the_last_shown_one(self) -> None:
        history = [past(1.0, shown=False, held=True), past(5.0), past(6.0, shown=False, held=True),
                   past(7.0, "urgent", "coord", shown=False, held=True), past(8.0, shown=False),
                   past(9.0, shown=False, held=True)]
        self.assertEqual(notes.held_line(history, self.clock), "+3 more since @5; see the decision log")

    def test_with_no_shown_note_counts_from_the_first_held_one(self) -> None:
        history = [past(3.0, shown=False, held=True), past(4.0, shown=False, held=True)]
        self.assertEqual(notes.held_line(history, self.clock), "+2 more since @3; see the decision log")

    def test_default_clock_is_local_hours_and_minutes(self) -> None:
        self.assertRegex(notes.local_clock(0.0), r"^\d\d:\d\d$")


class ShownBodyTests(unittest.TestCase):
    limits = settings({})

    def test_link_over_its_limit_is_refused(self) -> None:
        url = "https://ci.example.com/" + "x" * (notes.LINK_MAX - 23)
        self.assertEqual(notes.content("t", "b", url, self.limits).link, url)
        with self.assertRaises(notes.NoteError) as caught:
            notes.content("t", "b", url + "x", self.limits)
        self.assertEqual(str(caught.exception), f"argument --link: has {notes.LINK_MAX + 1} characters; "
                                                f"the limit is {notes.LINK_MAX}")

    def test_parts_in_order_with_the_link_last(self) -> None:
        held = "+2 more since 14:05; see the decision log"
        self.assertEqual(notes.shown_body("body\nmore", "Captain: captain is missing", held, "https://x.example"),
                         f"body\nmore\nCaptain: captain is missing\n{held}\nhttps://x.example")
        self.assertEqual(notes.shown_body("body", "", "", ""), "body")

    def test_the_longest_allowed_note_fits_the_cap(self) -> None:
        longest = notes.shown_body("b" * 400, "Captain: " + "l" * 32 + " is missing",
                                   "+999999 more since 23:59; see the decision log", "h" * notes.LINK_MAX)
        self.assertLessEqual(len(longest), notes.NOTE_BODY_CAP)


class RecordTests(unittest.TestCase):
    def card(self, **fields: object) -> dict:
        context = notes.card_context("CI fails.\n\nPlease approve.", "urgent", "https://ci.example/1",
                                     "Captain: captain is hung")
        return {"letter": "A", "type": "question", "key": "note:alpha:coder:20261216T140500000000Z",
                "question": "alpha: push blocked", "context": context, "owner": "operator", "status": "open",
                "requester": "coder", "created": "2026-12-16T14:05:00Z", **fields}

    def test_key_names_fleet_sender_and_send_time(self) -> None:
        self.assertEqual(notes.note_key("alpha", "captain", 1_800_000_000.25),
                         "note:alpha:captain:20270115T080000250000Z")

    def test_a_sender_name_is_slugged_in_the_key_so_its_notify_line_still_parses(self) -> None:
        key = notes.note_key("alpha", " my  coder:2 ", 1_800_000_000.25)
        self.assertEqual(key, "note:alpha:my-coder-2:20270115T080000250000Z")
        self.assertEqual(notes.outcomes([f"2026-12-16T14:05:00Z NOTIFY {key} sent"]), {key: "sent"})
        self.assertEqual(notes.sender_slug("captain_1.a-b"), "captain_1.a-b")
        self.assertEqual(notes.sender_slug("★★"), "")

    def test_context_holds_body_then_level_link_and_captain_line(self) -> None:
        self.assertEqual(notes.card_context("b", "fyi", "", ""), "b\n\nLevel: fyi")
        self.assertEqual(notes.card_context("b", "urgent", "https://x", "Captain: captain is missing"),
                         "b\n\nLevel: urgent\nLink: https://x\nCaptain: captain is missing")

    def test_a_card_reads_back_as_the_note_it_holds(self) -> None:
        recorded = notes.read_card(self.card(), "alpha", {"note:alpha:coder:20261216T140500000000Z": "sent"},
                                   {"note:alpha:coder:20261216T140500000000Z": 1_797_429_960.0})
        self.assertEqual(recorded, notes.Recorded(
            key="note:alpha:coder:20261216T140500000000Z", at=1_797_429_900.0, level="urgent", sender="coder",
            title="alpha: push blocked", body="CI fails.\n\nPlease approve.", link="https://ci.example/1",
            captain_line="Captain: captain is hung", outcome="sent", outcome_at=1_797_429_960.0))
        self.assertEqual(recorded.past(), notes.Past(1_797_429_960.0, "urgent", "coder", shown=True, held=False))

    def test_legacy_captain_label_reads_with_canonical_output(self) -> None:
        card = self.card()
        card["context"] = card["context"].replace("Captain: ", "Lead: ")
        recorded = notes.read_card(card, "alpha", {})
        self.assertEqual(recorded.captain_line, "Captain: captain is hung")

    def test_held_outcomes_count_as_held_and_others_do_not(self) -> None:
        for outcome, held in (("skipped: quiet hours", True), ("skipped: rate limit", True),
                              ("skipped: quiet hours, dropped", False), ("failed: x", False), ("", False)):
            with self.subTest(outcome=outcome):
                past = notes.read_card(self.card(), "alpha", {self.card()["key"]: outcome}).past()
                self.assertEqual((past.shown, past.held), (False, held))

    def test_a_note_s_time_is_its_card_s_created_and_a_shown_note_s_is_its_sent_line(self) -> None:
        card = self.card(created="2026-12-16T15:00:00Z")
        recorded = notes.read_card(card, "alpha", {card["key"]: "failed: x"})
        self.assertEqual(recorded.at, 1_797_433_200.0)
        self.assertEqual(recorded.past().at, 1_797_433_200.0)
        shown = notes.read_card(card, "alpha", {card["key"]: "sent"}, {card["key"]: 1_797_440_000.0})
        self.assertEqual(shown.past(), notes.Past(1_797_440_000.0, "urgent", "coder", shown=True, held=False))
        self.assertIsNone(notes.read_card(self.card(created="yesterday"), "alpha", {}))

    def test_outcome_times_are_each_note_s_last_notify_line(self) -> None:
        lines = ["2026-12-16T14:05:00Z NOTIFY note:alpha:captain:1 sent",
                 "2026-12-16T15:00:00Z NOTIFY note:alpha:captain:1 sent",
                 "2026-12-16T15:30:00Z NOTIFY note:alpha:captain:2 skipped: rate limit",
                 "history survives"]
        expected = {"note:alpha:captain:1": 1_797_433_200.0, "note:alpha:captain:2": 1_797_435_000.0}
        self.assertEqual(notes.outcome_times(lines), expected)

    def test_a_damaged_card_is_not_read_as_a_note(self) -> None:
        damaged = [self.card(key="note:alpha:manual"), self.card(key="note:alpha:captain:yesterday"),
                   self.card(context="no level here"), self.card(context=notes.card_context("b", "loud", "", ""))]
        for card in damaged:
            with self.subTest(key=card["key"], context=card["context"]):
                self.assertIsNone(notes.read_card(card, "alpha", {}))

    def test_other_cards_are_not_notes(self) -> None:
        for key in ("note:beta:coder:1", "no-idle:captain", ""):
            self.assertIsNone(notes.read_card(self.card(key=key), "alpha", {}))

    def test_outcomes_keep_the_last_notify_line_of_each_note(self) -> None:
        lines = ["2026-12-16T14:05:00Z NOTIFY note:alpha:captain:1 skipped: quiet hours",
                 "2026-12-16T14:06:00Z NOTIFY no-idle:captain sent",
                 "2026-12-16T14:07:00Z NOTIFY note:alpha:captain:2 failed: notify-send exited 1: x y",
                 "2026-12-16T22:00:00Z NOTIFY note:alpha:captain:1 sent"]
        self.assertEqual(notes.outcomes(lines), {"note:alpha:captain:1": "sent",
                                                 "note:alpha:captain:2": "failed: notify-send exited 1: x y"})

    def test_counts_take_each_note_s_last_line_in_the_last_24_hours(self) -> None:
        now = 1_797_429_900.0  # 2026-12-16T14:05:00Z
        lines = ["2026-12-15T14:04:59Z NOTIFY note:alpha:captain:1 sent",
                 "2026-12-15T14:05:01Z NOTIFY note:alpha:captain:2 skipped: quiet hours",
                 "2026-12-15T22:00:00Z NOTIFY note:alpha:captain:3 skipped: rate limit",
                 "2026-12-16T07:00:00Z NOTIFY note:alpha:captain:2 sent",
                 "2026-12-16T08:00:00Z NOTIFY note:alpha:captain:4 skipped: quiet hours, dropped",
                 "2026-12-16T09:00:00Z NOTIFY note:alpha:captain:5 failed: notify-send exited 1: x",
                 "2026-12-16T10:00:00Z NOTIFY no-idle:captain sent"]
        self.assertEqual(notes.counts(lines, now), {"sent": 1, "held": 1})
        self.assertEqual(notes.counts([], now), {"sent": 0, "held": 0})
        unstamped = ["history survives", "NOTIFY note:alpha:captain:9 sent"]
        self.assertEqual(notes.counts(unstamped, now), {"sent": 0, "held": 0})

    def test_log_cards_reads_open_and_archived_cards(self) -> None:
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "decisions.yaml"
            self.assertEqual(notes.log_cards(path), [])
            path.write_text("meta:\n  id: x\nopen:\n  - letter: A\nanswered:\n  - letter: B\n", encoding="utf-8")
            self.assertEqual([card["letter"] for card in notes.log_cards(path)], ["A", "B"])


if __name__ == "__main__":
    unittest.main()

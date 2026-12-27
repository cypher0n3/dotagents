#!/usr/bin/env python3
"""Tests for the shared rg-style matcher, skills/_lib/text_search (docs/specs/fleet-search.md)."""

from __future__ import annotations

import argparse
import importlib
import sys
import unittest
from pathlib import Path

LIB = Path(__file__).resolve().parent.parent / "skills" / "_lib"
if str(LIB) not in sys.path:
    sys.path.insert(0, str(LIB))

text_search = importlib.import_module("text_search")
Options = text_search.Options
TEXT = "Rate limit\nrate card\nthe crater\nBATCH"


def matcher(*patterns: str, **options: object) -> text_search.Matcher:
    return text_search.Matcher(Options(tuple(patterns), **options))


def found(*patterns: str, **options: object) -> list[int]:
    """Return the first line of each match in TEXT."""
    return [hit.first for hit in matcher(*patterns, **options).find(TEXT)]


class PatternTests(unittest.TestCase):
    def test_regex_is_the_default(self) -> None:
        self.assertEqual(found("lim.t"), [1])
        self.assertEqual(found("rate|batch"), [1, 2, 3, 4])

    def test_fixed_strings_take_the_pattern_literally(self) -> None:
        self.assertEqual(found("lim.t", fixed=True), [])
        self.assertEqual(found("limit|", fixed=True), [])
        self.assertEqual(found("(", fixed=True), [])

    def test_any_of_several_patterns_matches(self) -> None:
        self.assertEqual(found("card", "BATCH"), [2, 4])
        self.assertEqual(found("card", "limit", fixed=True), [1, 2])

    def test_invalid_regex_is_a_pattern_error_naming_it(self) -> None:
        with self.assertRaisesRegex(text_search.PatternError, r"invalid pattern '\(': "):
            matcher("ok", "(")
        with self.assertRaisesRegex(text_search.PatternError, "invalid pattern '\\)\\('"):
            matcher(")(")

    def test_no_pattern_and_an_unknown_case_mode_are_refused(self) -> None:
        with self.assertRaisesRegex(text_search.PatternError, "no pattern"):
            matcher()
        with self.assertRaisesRegex(text_search.PatternError, "unknown case mode"):
            matcher("a", case="loud")


class CaseTests(unittest.TestCase):
    def test_smart_case_is_the_default(self) -> None:
        self.assertEqual(found("rate"), [1, 2, 3])
        self.assertEqual(found("Rate"), [1])
        self.assertEqual(found("batch"), [4])

    def test_one_capital_in_any_pattern_makes_all_of_them_case_sensitive(self) -> None:
        self.assertEqual(found("rate", "BATCH"), [2, 3, 4])

    def test_an_escape_is_no_capital(self) -> None:
        self.assertEqual(found(r"rate\W"), [1, 2])
        self.assertEqual(found(r"\Brate", case="smart"), [3])

    def test_ignore_and_sensitive_override_smart_case(self) -> None:
        self.assertEqual(found("Rate", case="ignore"), [1, 2, 3])
        self.assertEqual(found("rate", case="sensitive"), [2, 3])

    def test_fixed_strings_follow_smart_case_too(self) -> None:
        self.assertEqual(found("Rate", fixed=True), [1])
        self.assertEqual(found("rate", fixed=True), [1, 2, 3])


class ShapeTests(unittest.TestCase):
    def test_word_matches_whole_words_only(self) -> None:
        self.assertEqual(found("rate", word=True), [1, 2])
        self.assertEqual(found("rate|crater", word=True), [1, 2, 3])
        self.assertEqual(found("ate", word=True), [])

    def test_line_matches_whole_lines_only(self) -> None:
        self.assertEqual(found("rate card", line=True), [2])
        self.assertEqual(found("rate", line=True), [])
        self.assertEqual(found("rate", "rate card", line=True), [2])

    def test_invert_selects_texts_with_no_match(self) -> None:
        self.assertTrue(matcher("zebra", invert=True).accepts(TEXT))
        self.assertFalse(matcher("batch", invert=True).accepts(TEXT))
        self.assertTrue(matcher("batch").accepts(TEXT))
        self.assertFalse(matcher("zebra").accepts(TEXT))

    def test_invert_shows_no_matched_lines(self) -> None:
        self.assertEqual(matcher("zebra", invert=True).lines(TEXT, 2), [])

    def test_a_match_spans_lines_only_with_multiline(self) -> None:
        self.assertFalse(matcher(r"limit\nrate").accepts(TEXT))
        spanning = matcher(r"limit\nrate", multiline=True)
        self.assertTrue(spanning.accepts(TEXT))
        self.assertEqual([(hit.first, hit.last) for hit in spanning.find(TEXT)], [(1, 2)])

    def test_multiline_keeps_anchors_per_line(self) -> None:
        self.assertEqual([hit.first for hit in matcher("^rate", multiline=True, case="sensitive").find(TEXT)], [2])
        self.assertEqual([hit.first for hit in matcher("card$", multiline=True).find(TEXT)], [2])

    def test_a_multiline_match_ending_on_a_line_break_stays_on_its_line(self) -> None:
        self.assertEqual([(hit.first, hit.last) for hit in matcher(r"card\n", multiline=True).find(TEXT)], [(2, 2)])


class LineTests(unittest.TestCase):
    def test_lines_carry_their_numbers(self) -> None:
        self.assertEqual(matcher("card").lines(TEXT), [text_search.Line(2, "rate card", True)])

    def test_context_adds_lines_each_side_marked_unmatched(self) -> None:
        shown = matcher("card").lines(TEXT, 1)
        self.assertEqual([(line.number, line.matched) for line in shown], [(1, False), (2, True), (3, False)])

    def test_context_stops_at_the_text(self) -> None:
        shown = matcher("Rate limit").lines(TEXT, 9)
        self.assertEqual([line.number for line in shown], [1, 2, 3, 4])

    def test_overlapping_context_is_listed_once(self) -> None:
        shown = matcher("limit", "crater").lines(TEXT, 1)
        self.assertEqual([line.number for line in shown], [1, 2, 3, 4])

    def test_a_multiline_match_marks_every_line_it_covers(self) -> None:
        shown = matcher(r"limit\nrate", multiline=True).lines(TEXT)
        self.assertEqual([(line.number, line.matched) for line in shown], [(1, True), (2, True)])


class SwitchTests(unittest.TestCase):
    def parse(self, *argv: str) -> argparse.Namespace:
        parser = argparse.ArgumentParser()
        text_search.add_arguments(parser)
        return parser.parse_args(argv)

    def test_every_switch_builds_the_options(self) -> None:
        args = self.parse("--search", "a.c", "-e", "b", "--regexp", "c", "-F", "-w", "-x", "-v", "-U", "-s")
        built = text_search.from_args(args)
        self.assertEqual(built.options, Options(("a.c", "b", "c"), True, "sensitive", True, True, True, True))

    def test_the_last_case_switch_wins(self) -> None:
        self.assertEqual(text_search.from_args(self.parse("-e", "a", "-i", "-S")).options.case, "smart")
        self.assertEqual(text_search.from_args(self.parse("-e", "a", "-s", "-i")).options.case, "ignore")

    def test_no_pattern_gives_no_matcher_and_extra_patterns_count(self) -> None:
        self.assertIsNone(text_search.from_args(self.parse("-v")))
        built = text_search.from_args(self.parse("-e", "b"), ("a",))
        self.assertEqual(built.options.patterns, ("a", "b"))

    def test_the_default_is_smart_case(self) -> None:
        self.assertEqual(text_search.from_args(self.parse("-e", "a")).options.case, "smart")


if __name__ == "__main__":
    unittest.main()

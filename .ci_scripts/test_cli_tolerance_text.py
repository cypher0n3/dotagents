#!/usr/bin/env python3
"""Offline tests for the shared free-text and date repairs (docs/specs/cli-tolerance.md, Free-Text Characters and
Timestamps)."""

from __future__ import annotations

import argparse
import contextlib
import io
import unittest

from yaml_lite_test_support import import_lib

cli_tolerance = import_lib("cli_tolerance")


class NormaliseDateTests(unittest.TestCase):
    def test_a_bare_date_is_the_start_of_that_utc_day_with_a_note(self) -> None:
        args = argparse.Namespace(evidence_when=" 2026-12-11 ")
        err = io.StringIO()
        with contextlib.redirect_stderr(err):
            cli_tolerance.normalise_timestamp(None, args, "--evidence-when")
        self.assertEqual(args.evidence_when, "2026-12-11T00:00:00Z")
        self.assertEqual(err.getvalue(), "Note: defaulted --evidence-when to 2026-12-11T00:00:00Z\n")

    def test_an_impossible_date_is_still_a_usage_error(self) -> None:
        class Parser:
            @staticmethod
            def error(message: str, code: int) -> None:
                raise SystemExit(code)

        with self.assertRaises(SystemExit) as stop:
            cli_tolerance.normalise_timestamp(Parser(), argparse.Namespace(at="2026-13-45"), "--at")
        self.assertEqual(stop.exception.code, 1)


class CleanTextTests(unittest.TestCase):
    def clean(self, value: str) -> tuple[str, str]:
        err = io.StringIO()
        return cli_tolerance.clean_text(value, err, "TEXT"), err.getvalue()

    def test_plain_text_tabs_and_line_breaks_pass_without_a_note(self) -> None:
        self.assertEqual(self.clean("a b\tc\nd\r\ne"), ("a b\tc\nd\r\ne", ""))

    def test_space_separators_read_as_spaces(self) -> None:
        for char in ("\u00a0", "\u2003", "\u202f", "\u3000"):
            with self.subTest(char=hex(ord(char))):
                self.assertEqual(self.clean(f"a{char}b"),
                                 ("a b", "Note: read non-breaking and other space characters in TEXT as spaces\n"))

    def test_invisible_marks_and_fillers_are_dropped(self) -> None:
        for char in ("\u200e", "\u200f", "\u00ad", "\u2060", "\u034f", "\u115f", "\u3164"):
            with self.subTest(char=hex(ord(char))):
                self.assertEqual(self.clean(f"a{char}b"), ("ab", "Note: dropped invisible characters from TEXT\n"))

    def test_bidi_overrides_are_refused(self) -> None:
        for char in ("\u202a", "\u202e", "\u2066", "\u2069"):
            with self.subTest(char=hex(ord(char))), self.assertRaises(ValueError) as ctx:
                self.clean(f"ab{char}")
            self.assertIn(f"U+{ord(char):04X}", str(ctx.exception))

    def test_zero_width_characters_are_dropped(self) -> None:
        self.assertEqual(self.clean("\ufeffa\u200bb\u200cc\u200dd"),
                         ("abcd", "Note: dropped invisible characters from TEXT\n"))

    def test_line_and_paragraph_separators_become_line_feeds(self) -> None:
        self.assertEqual(self.clean("a\u2028b\u2029c"),
                         ("a\nb\nc", "Note: read line and paragraph separators in TEXT as line breaks\n"))

    def test_each_kind_of_fix_is_noted_once(self) -> None:
        _, err = self.clean("a\u00a0b\u00a0c\u200bd\u200be")
        self.assertEqual(err.count("Note:"), 2)

    def test_control_characters_and_escape_are_refused_naming_character_and_offset(self) -> None:
        for char, name in (("\x00", "U+0000"), ("\x1b", "U+001B"), ("\x85", "U+0085"), ("\x7f", "U+007F")):
            with self.subTest(name=name), self.assertRaises(ValueError) as ctx:
                self.clean(f"ab{char}cd")
            self.assertIn(name, str(ctx.exception))
            self.assertIn("offset 2", str(ctx.exception))
            self.assertIn("remove it", str(ctx.exception))

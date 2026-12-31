#!/usr/bin/env python3
"""Tests for the five-word cap on task IDs (R-TODOS-114)."""

from __future__ import annotations

import unittest

from todos_test_support import CliTestCase
from todos_lib import models


class GeneratedIdTest(unittest.TestCase):
    """Test that generated IDs keep whole words."""

    def test_keeps_first_five_whole_words(self) -> None:
        title = "Refactor the configuration loader for extremely long names"
        self.assertEqual(models.generate_id(title, set()), "refactor-the-configuration-loader-for")

    def test_short_title_is_unchanged(self) -> None:
        self.assertEqual(models.generate_id("Fix critical bug", set()), "fix-critical-bug")

    def test_long_word_is_never_split(self) -> None:
        word = "a" * 40
        self.assertEqual(models.generate_id(f"{word} b", set()), f"{word}-b")


class CustomIdTest(CliTestCase):
    """Test that add --id and update --new-id cut a long ID and say so."""

    LONG = "one-two-three-four-five-six-seven"
    CUT = "one-two-three-four-five"

    def test_add_id_is_cut_with_note(self) -> None:
        code, _, err = self.cli("add", "Title", "--id", self.LONG)
        self.assertEqual(code, 0, err)
        self.assertIn(f"Note: cut ID '{self.LONG}' to '{self.CUT}'", err)
        self.assertEqual(self.data()["todos"][-1]["id"], self.CUT)

    def test_add_short_id_has_no_note(self) -> None:
        code, _, err = self.cli("add", "Title", "--id", "one_two.three")
        self.assertEqual(code, 0, err)
        self.assertNotIn("Note:", err)
        self.assertEqual(self.data()["todos"][-1]["id"], "one_two.three")

    def test_rename_is_cut_with_note(self) -> None:
        task = self.data()["todos"][0]["id"]
        code, _, err = self.cli("update", task, "--new-id", self.LONG)
        self.assertEqual(code, 0, err)
        self.assertIn("Note: cut ID", err)
        self.assertEqual(self.data()["todos"][0]["id"], self.CUT)


if __name__ == "__main__":
    unittest.main()

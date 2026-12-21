#!/usr/bin/env python3
"""Tests for a hung captain's pane excerpt (R-FLEET-170)."""

from __future__ import annotations

import unittest

from agent_fleet_test_support import RULE, lib

excerpt = lib("excerpt")


class ExcerptTests(unittest.TestCase):
    def test_chrome_lines_are_skipped_and_the_last_two_real_lines_kept(self) -> None:
        lines = ["earlier", "running tests", RULE, "│  ╭──╮  │", "> ", "❯", "  ", "waiting on approval", RULE, ">"]
        self.assertEqual(excerpt.excerpt(lines), "running tests / waiting on approval")

    def test_a_long_excerpt_is_cut_to_120_characters_with_an_ellipsis(self) -> None:
        text = excerpt.excerpt(["a " * 50, "b " * 50])
        self.assertEqual(len(text), excerpt.EXCERPT_MAX)
        self.assertTrue(text.endswith("…"))
        self.assertTrue(text.startswith("a " * 49 + "a / b"))
        self.assertEqual(excerpt.excerpt(["x " * 59 + "xx"]), "x " * 59 + "xx")

    def test_only_chrome_gives_nothing(self) -> None:
        self.assertEqual(excerpt.excerpt([RULE, "> ", ""]), "")
        self.assertEqual(excerpt.excerpt([]), "")

    def test_a_line_with_text_beside_a_prompt_is_kept(self) -> None:
        self.assertEqual(excerpt.excerpt(["> npm test"]), "> npm test")


class RedactTests(unittest.TestCase):
    """Every sample below is an obviously fake placeholder, never a live secret."""

    def test_token_and_key_forms_are_masked(self) -> None:
        samples = ["sk-FAKEFAKEFAKE0000", "ghp_FAKE0000FAKE0000", "gho_FAKE0000FAKE0000", "github_pat_FAKE_0000_FAKE",
                   "glpat-FAKE-0000-FAKE", "xoxb-0000-FAKE-FAKE", "xoxp-0000-FAKE-FAKE", "AKIAFAKEFAKEFAKE0000",
                   "-----BEGIN FAKE PRIVATE KEY-----"]
        for sample in samples:
            with self.subTest(sample=sample):
                self.assertEqual(excerpt.redact(f"got {sample} here"), "got [masked] here")

    def test_bearer_tokens_and_long_runs_are_masked(self) -> None:
        self.assertEqual(excerpt.redact("Authorization: Bearer FAKE.TOKEN.0000"), "Authorization: Bearer [masked]")
        self.assertEqual(excerpt.redact("sha 0123456789abcdef0123456789abcdef ok"), "sha [masked] ok")
        self.assertEqual(excerpt.redact("b64 RkFLRUZBS0VGQUtFRkFLRUZBS0VGQUtF0000 ok"), "b64 [masked] ok")
        path = "/home/someone/projects/github/dotagents_fleet"
        self.assertEqual(excerpt.redact(f"cd {path}"), f"cd {path}")

    def test_long_encodings_without_digits_are_masked(self) -> None:
        samples = ["abcdef" * 6, "ABCDEF" * 6, "RkFLRUZBS0VGQUtFRkFLRUZBS0VGQUtF",
                   "Ab+/" * 8, "Ab_-" * 8, "A" * 31 + "="]
        for sample in samples:
            with self.subTest(sample=sample):
                self.assertEqual(excerpt.redact(f"got {sample} here"), "got [masked] here")
        self.assertEqual(excerpt.redact("a" * 31), "a" * 31)
        self.assertEqual(excerpt.redact("/home/operator/" + "a" * 32), "[masked]")
        self.assertEqual(excerpt.redact("/Users/operator/project42/source"), "/Users/operator/project42/source")

    def test_named_values_keep_the_name_and_lose_the_value(self) -> None:
        cases = {"API_KEY=fake-value-0": "API_KEY=[masked]", "db_password: fake-hunter": "db_password: [masked]",
                 "export GH_TOKEN='fake token'": "export GH_TOKEN=[masked]", "SECRET = fake": "SECRET = [masked]",
                 "PASSWD=fake": "PASSWD=[masked]"}
        for given, masked in cases.items():
            with self.subTest(given=given):
                self.assertEqual(excerpt.redact(given), masked)

    def test_a_name_that_only_contains_key_is_masked_too(self) -> None:
        """Over-masking is kept on purpose: a name holding "key" anywhere loses its value, never more is shown."""
        self.assertEqual(excerpt.redact("monkey: x"), "monkey: [masked]")

    def test_the_excerpt_is_redacted_before_it_is_cut(self) -> None:
        self.assertEqual(excerpt.excerpt(["deploy with ghp_FAKE0000FAKE0000", "API_KEY=fake-value-0"]),
                         "deploy with [masked] / API_KEY=[masked]")


if __name__ == "__main__":
    unittest.main()

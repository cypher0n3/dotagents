#!/usr/bin/env python3
"""`list --search` of decision_log.py, work_log.py, and todos.py reads a regular expression with the rg switches."""

from __future__ import annotations

import unittest
from datetime import timedelta

from decision_log_test_support import LogTestCase
from todos_ref_test_support import RefCase
from work_log_test_support import NOW, WorkLogTestCase


class DecisionSearchTests(LogTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.ok("init")
        self.add("Rate limit for the Batch API?")
        self.add("Coverage minimum?", "--context", "Batch jobs are slow")
        self.add("Old question?")

    def letters(self, *argv: str) -> list[str]:
        return [card["letter"] for card in self.cards("list", "--status", "all", *argv)]

    def test_plain_words_work_as_before(self) -> None:
        self.assertEqual(self.letters("--search", "coverage"), ["B"])
        self.assertEqual(self.letters("--query", "coverage"), ["B"])

    def test_regex_and_repeated_patterns(self) -> None:
        self.assertEqual(self.letters("--search", "^rate.*api"), ["A"])
        self.assertEqual(self.letters("--search", "coverage|old"), ["B", "C"])
        self.assertEqual(self.letters("-e", "coverage", "-e", "old"), ["B", "C"])

    def test_smart_case_and_the_case_switches(self) -> None:
        self.assertEqual(self.letters("--search", "batch"), ["A", "B"])
        self.assertEqual(self.letters("--search", "Batch"), ["A", "B"])
        self.assertEqual(self.letters("--search", "BATCH"), [])
        self.assertEqual(self.letters("--search", "BATCH", "-i"), ["A", "B"])
        self.assertEqual(self.letters("--search", "batch", "-s"), [])
        self.assertEqual(self.letters("--search", "Batch", "-s"), ["A", "B"])

    def test_fixed_word_line_and_invert(self) -> None:
        self.assertEqual(self.letters("--search", "limit?", "-F"), [])
        self.assertEqual(self.letters("--search", "api?", "-F"), ["A"])
        self.assertEqual(self.letters("--search", "rat", "-w"), [])
        self.assertEqual(self.letters("--search", "coverage minimum\\?", "-x"), ["B"])
        self.assertEqual(self.letters("--search", "batch", "-v"), ["C"])

    def test_an_invalid_pattern_is_an_argument_error(self) -> None:
        self.arg_fails("list", "--search", "(", message="invalid pattern '('")


class WorkLogSearchTests(WorkLogTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.ok("add", "Built the parser", "--kind", "done", "--agent", "coder",
                "--body", "Uses a Table.\\nSecond line.")
        self.ok("add", "Found a leak", "--kind", "finding", "--agent", "reviewer", now=NOW + timedelta(minutes=1))
        self.ok("append", "2", "--text", "Fixed in abc.", "--kind", "result", "--agent", "coder",
                now=NOW + timedelta(minutes=2))

    def titles(self, *argv: str, command: str = "list") -> list[str]:
        return [entry["title"] for entry in self.ok(command, *argv, now=NOW + timedelta(minutes=3))["entries"]]

    def test_plain_words_work_as_before(self) -> None:
        self.assertEqual(self.titles("--search", "leak"), ["Found a leak"])
        self.assertEqual(self.titles("--query", "table"), ["Built the parser"])

    def test_regex_and_repeated_patterns(self) -> None:
        self.assertEqual(self.titles("--search", "^found .* leak$"), ["Found a leak"])
        self.assertEqual(self.titles("--search", "parser|abc"), ["Built the parser", "Found a leak"])
        self.assertEqual(self.titles("-e", "parser", "-e", "abc"), ["Built the parser", "Found a leak"])

    def test_smart_case_and_the_case_switches(self) -> None:
        self.assertEqual(self.titles("--search", "table"), ["Built the parser"])
        self.assertEqual(self.titles("--search", "Table"), ["Built the parser"])
        self.assertEqual(self.titles("--search", "TABLE"), [])
        self.assertEqual(self.titles("--search", "TABLE", "-i"), ["Built the parser"])
        self.assertEqual(self.titles("--search", "table", "-s"), [])

    def test_fixed_word_line_invert_and_multiline(self) -> None:
        self.assertEqual(self.titles("--search", "a.c", "-F"), [])
        self.assertEqual(self.titles("--search", "a.c"), ["Found a leak"])
        self.assertEqual(self.titles("--search", "pars", "-w"), [])
        self.assertEqual(self.titles("--search", "second line.", "-x"), ["Built the parser"])
        self.assertEqual(self.titles("--search", "leak", "-v"), ["Built the parser"])
        self.assertEqual(self.titles("--search", r"table\.\nsecond"), [])
        self.assertEqual(self.titles("--search", r"table\.\nsecond", "-U"), ["Built the parser"])

    def test_export_takes_the_same_switches(self) -> None:
        code, out, err = self.run_cli("export", "-e", "leak|parser", "-v")
        self.assertEqual(code, 0, err)
        self.assertNotIn("leak", out)
        self.assertNotIn("parser", out)

    def test_an_invalid_pattern_is_an_argument_error(self) -> None:
        self.fails("list", "--search", "(", message="invalid pattern '('")


class TodosSearchTests(RefCase):
    def test_plain_words_work_as_before(self) -> None:
        self.assertEqual(self.listed("--search", "blank page"), ["fix"])
        self.assertEqual(self.listed("--search", "core-12"), ["fix"])

    def test_regex_and_repeated_patterns(self) -> None:
        self.assertEqual(self.listed("--search", "^draft .* three$"), ["ch3"])
        self.assertEqual(self.listed("--search", "core-\\d+"), ["fix"])
        self.assertEqual(sorted(self.listed("-e", "unrelated", "-e", "login")), ["fix", "other"])

    def test_smart_case_and_the_case_switches(self) -> None:
        self.assertEqual(self.listed("--search", "login"), ["fix"])
        self.assertEqual(self.listed("--search", "Login"), [])
        self.assertEqual(self.listed("--search", "Fix login bug"), ["fix"])
        self.assertEqual(self.listed("--search", "LOGIN", "-i"), ["fix"])
        self.assertEqual(self.listed("--search", "fix login", "-s"), [])
        self.assertEqual(self.listed("--search", "Fix login", "-s"), ["fix"])

    def test_fixed_word_line_and_invert(self) -> None:
        self.assertEqual(self.listed("--search", "core-1.34", "-F"), [])
        self.assertEqual(self.listed("--search", "core-1.34"), ["fix"])
        self.assertEqual(self.listed("--search", "log", "-w"), [])
        self.assertEqual(self.listed("--search", "unrelated", "-x"), ["other"])
        self.assertEqual(self.listed("--search", "unrelated", "-v", "--ref", "issue"), ["fix"])

    def test_the_heading_names_the_patterns(self) -> None:
        _, out, _ = self.cli("list", "-e", "login", "-e", "unrelated")
        self.assertIn("search=login | unrelated", out)

    def test_an_invalid_pattern_is_an_error(self) -> None:
        code, _, err = self.cli("list", "--search", "(")
        self.assertEqual(code, 1)
        self.assertIn("invalid pattern '('", err)
        self.assert_unchanged(code)


if __name__ == "__main__":
    unittest.main()

#!/usr/bin/env python3
"""Offline tests for choice slips and mapping-valued switches in cli_tolerance (docs/specs/cli-tolerance.md,
Choice Slips and Document Shape)."""

from __future__ import annotations

import argparse
import contextlib
import io
import json
import unittest

from yaml_lite_test_support import import_lib
from scratch_env import make_temp_dir

cli_tolerance = import_lib("cli_tolerance")
KINDS = ["epic", "story", "spec", "scene", "chapter"]


class CorrectChoiceTest(unittest.TestCase):
    """correct_choice returns the choice a value names, notes each fix, and refuses a tie."""

    def correct(self, value: str, choices: list[str] = KINDS) -> tuple[str | None, str]:
        err = io.StringIO()
        return cli_tolerance.correct_choice(value, choices, err, "kind"), err.getvalue()

    def test_exact_value_is_returned_silently(self) -> None:
        self.assertEqual(self.correct("epic"), ("epic", ""))

    def test_case_is_folded_with_a_note(self) -> None:
        self.assertEqual(self.correct("EPIC"), ("epic", "Note: read EPIC as epic\n"))

    def test_clear_misspelling_is_fixed_with_a_note(self) -> None:
        self.assertEqual(self.correct("epci"), ("epic", "Note: read epci as epic\n"))
        self.assertEqual(self.correct("chaptr")[0], "chapter")

    def test_nothing_close_is_none(self) -> None:
        self.assertEqual(self.correct("zebra"), (None, ""))
        self.assertEqual(self.correct("pr", ["epic"]), (None, ""))

    def test_a_tie_is_ambiguous(self) -> None:
        with self.assertRaisesRegex(ValueError, r"ambiguous kind 'abcx': could be abcd or abce"):
            self.correct("abcx", ["abcd", "abce"])


def tool() -> cli_tolerance.TolerantParser:
    root = cli_tolerance.TolerantParser(prog="tool.py")
    commands = root.add_subparsers(dest="command", required=True)
    add = commands.add_parser("add")
    add.add_argument("--item", nargs="+", type=cli_tolerance.takes_mapping(json.loads))
    add.add_argument("--plain", nargs="+")
    return root


class MappingSwitchTest(unittest.TestCase):
    """A switch whose type is wrapped with takes_mapping takes mappings from a document."""

    def run_document(self, text: str) -> tuple[int, list[argparse.Namespace], str]:
        folder = make_temp_dir(self)
        document = folder / "input.yaml"
        document.write_text(text, encoding="utf-8")
        seen: list[argparse.Namespace] = []

        def main(argv: list[str]) -> int:
            seen.append(cli_tolerance.parse(tool(), argv))
            cli_tolerance.arguments_checked()
            return 0

        err = io.StringIO()
        with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(err):
            code = cli_tolerance.run_with_input(main, ["--input", str(document)])
        return code, seen, err.getvalue()

    def test_mappings_reach_the_type(self) -> None:
        code, seen, err = self.run_document("add:\n  item:\n    - {a: 1}\n    - {b: 2}\n")
        self.assertEqual(code, 0, err)
        self.assertEqual(seen[-1].item, [{"a": 1}, {"b": 2}])

    def test_other_switches_still_refuse_a_mapping(self) -> None:
        code, _, err = self.run_document("add:\n  plain:\n    - {a: 1}\n")
        self.assertNotEqual(code, 0)
        self.assertIn("a mapping", err)

    def test_wrapped_type_keeps_its_name_and_behaviour(self) -> None:
        parse = cli_tolerance.takes_mapping(json.loads)
        self.assertEqual(parse('{"a": 2}'), {"a": 2})
        self.assertTrue(getattr(parse, "takes_mapping", False))


if __name__ == "__main__":
    unittest.main()

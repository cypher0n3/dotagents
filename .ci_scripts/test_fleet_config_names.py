#!/usr/bin/env python3
"""Name repairs of the shared fleet_config library (docs/specs/cli-tolerance.md, Names and Choice Slips)."""

from __future__ import annotations

import io
import unittest
import unittest.mock

from fleet_config_test_support import ReaderCase
from yaml_lite_test_support import import_lib

fleet_config = import_lib("fleet_config")
identity = import_lib("fleet_config.identity")
lanes = import_lib("fleet_config.lanes")
names = fleet_config.names

CONFIG = ("agents:\n  coder:\n    purpose: Writes code.\n    kind: codex\n"
          "  reviewer:\n    purpose: Reviews.\n    kind: codex\n  tester:\n    purpose: Tests.\n    kind: codex\n")


class TidyNameTests(unittest.TestCase):
    def test_surrounding_whitespace_is_stripped_with_a_note(self) -> None:
        err = io.StringIO()
        self.assertEqual(names.tidy_name(" coder\n", err), "coder")
        self.assertEqual(err.getvalue(), "Note: read name ' coder\\n' as 'coder'\n")

    def test_a_clean_name_is_kept_without_a_note(self) -> None:
        err = io.StringIO()
        self.assertEqual(names.tidy_name("coder", err), "coder")
        self.assertEqual(err.getvalue(), "")

    def test_a_sender_with_surrounding_whitespace_parses(self) -> None:
        err = io.StringIO()
        with unittest.mock.patch("sys.stderr", err):
            self.assertEqual(identity._parts(" coder @ Fleet "), ("coder", "fleet"))
        self.assertIn("Note: read name", err.getvalue())

    def test_a_name_with_inner_whitespace_is_still_refused(self) -> None:
        with self.assertRaises(fleet_config.FleetConfigError):
            names.require_name("co der")


class MessageAgentTests(ReaderCase):
    def setUp(self) -> None:
        super().setUp()
        self.write(self.work / "agents" / "fleet-config.yaml", CONFIG)

    def test_one_close_match_is_read_with_a_note(self) -> None:
        err = io.StringIO()
        with unittest.mock.patch("sys.stderr", err):
            self.assertEqual(lanes.message_agent(self.load(), "reviwer"), "reviewer")
        self.assertEqual(err.getvalue(), "Note: read reviwer as reviewer\n")

    def test_no_close_match_names_no_roster(self) -> None:
        with self.assertRaises(fleet_config.FleetConfigError) as caught:
            lanes.message_agent(self.load(), "ghost")
        self.assertIn("unknown agent 'ghost'", str(caught.exception))
        for known in ("coder", "reviewer", "tester"):
            self.assertNotIn(known, str(caught.exception))

    def test_a_poor_match_names_the_nearest_candidates_only(self) -> None:
        with self.assertRaises(fleet_config.FleetConfigError) as caught:
            lanes.message_agent(self.load(), "revi")
        self.assertIn("nearest: reviewer", str(caught.exception))
        self.assertNotIn("coder", str(caught.exception))


if __name__ == "__main__":
    unittest.main()

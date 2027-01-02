#!/usr/bin/env python3
"""Tests for the tolerant entry commands (spec: docs/specs/fleet-config.md, Agent Tool)."""

from __future__ import annotations

import unittest

from test_fleet_agents import EntryCase, yaml_lite


MAP_WITH_ROLE_AND_LANE = """\
agents:
  Implementer:
    purpose: Writes code.
    kind: pi
    role: captain
    lane: builders
"""


class PositionalArgsTests(EntryCase):
    def test_positional_values_keep_their_command_line_order_among_arg_flags(self) -> None:
        self.write_config()
        code, _out, err = self.command("entry", "set", "Implementer", "args", "a", "--arg", "b", "c")
        self.assertEqual(code, 0, err)
        self.assertEqual(list(yaml_lite.load(self.path)["agents"]["Implementer"]["args"]), ["a", "b", "c"])

    def test_a_key_in_any_case_takes_positional_dash_values(self) -> None:
        self.write_config()
        code, _out, err = self.command("entry", "set", "Implementer", "ARGS", "--one", "--two", "three")
        self.assertEqual(code, 0, err)
        self.assertEqual(list(yaml_lite.load(self.path)["agents"]["Implementer"]["args"]),
                         ["--one", "--two", "three"])

    def test_the_singular_key_is_refused_by_the_key_check_not_by_argparse(self) -> None:
        self.write_config()
        code, _out, err = self.command("entry", "set", "Implementer", "arg", "--one", "--two")
        self.assertEqual(code, 1)
        self.assertIn("did you mean 'args'", err)

    def test_positional_values_after_args_read_as_arg_flags(self) -> None:
        self.write_config()
        code, _out, err = self.command("entry", "set", "Implementer", "args", "--example-flag", "two words")
        self.assertEqual(code, 0, err)
        self.assertIn("Note: read the values after args as --arg", err)
        written = yaml_lite.load(self.path)
        self.assertEqual(list(written["agents"]["Implementer"]["args"]), ["--example-flag", "two words"])

    def test_one_positional_value_reads_as_one_arg(self) -> None:
        self.write_config()
        code, _out, err = self.command("entry", "set", "Implementer", "args", "example-flag")
        self.assertEqual(code, 0, err)
        self.assertIn("Note:", err)
        written = yaml_lite.load(self.path)
        self.assertEqual(list(written["agents"]["Implementer"]["args"]), ["example-flag"])

    def test_positional_value_with_a_folded_key(self) -> None:
        self.write_config()
        code, _out, err = self.command("entry", "set", "Implementer", "ARGS", "x")
        self.assertEqual(code, 0, err)
        self.assertEqual(list(yaml_lite.load(self.path)["agents"]["Implementer"]["args"]), ["x"])

    def test_args_with_no_value_still_refuses(self) -> None:
        self.write_config()
        code, _out, err = self.command("entry", "set", "Implementer", "args")
        self.assertEqual(code, 2)
        self.assertIn("--arg", err)


class IdempotentEntryTests(EntryCase):
    ADD = ("entry", "add", "FleetCaptain", "--purpose", "Dispatches the fleet.", "--kind", "pi")

    def test_identical_add_is_a_no_op_with_a_note(self) -> None:
        self.write_config()
        before = self.path.read_bytes()
        code, out, err = self.command(*self.ADD)
        self.assertEqual(code, 0, err)
        self.assertIn("Note:", err)
        self.assertIn("unchanged", out)
        self.assertEqual(self.path.read_bytes(), before)
        self.assertEqual(self.log_lines(), [])

    def test_add_with_other_values_names_the_differing_keys(self) -> None:
        self.write_config()
        before = self.path.read_bytes()
        code, _out, err = self.command("entry", "add", "FleetCaptain", "--purpose", "Other.", "--kind", "pi",
                                       "--model", "m1")
        self.assertEqual(code, 1)
        self.assertIn("already exists", err)
        self.assertIn("purpose", err)
        self.assertIn("model", err)
        self.assertNotIn("kind,", err)
        self.assertEqual(self.path.read_bytes(), before)

    def test_unset_of_an_absent_key_is_a_no_op_with_a_note(self) -> None:
        self.write_config()
        before = self.path.read_bytes()
        code, out, err = self.command("entry", "unset", "Implementer", "role")
        self.assertEqual(code, 0, err)
        self.assertIn("Note: Implementer has no role; nothing to remove", err)
        self.assertIn("unchanged", out)
        self.assertEqual(self.path.read_bytes(), before)
        self.assertEqual(self.log_lines(), [])

    def test_unset_of_a_required_key_still_refuses(self) -> None:
        self.write_config()
        code, _out, err = self.command("entry", "unset", "Implementer", "purpose")
        self.assertEqual(code, 1)
        self.assertIn("required property", err)


class UnknownKeyTests(EntryCase):
    def test_a_key_in_another_case_is_read_with_a_note(self) -> None:
        self.write_config()
        code, _out, err = self.command("entry", "set", "Implementer", "PURPOSE", "Writes more.")
        self.assertEqual(code, 0, err)
        self.assertIn("Note: read PURPOSE as purpose", err)
        self.assertEqual(yaml_lite.load(self.path)["agents"]["Implementer"]["purpose"], "Writes more.")

    def test_a_guessed_key_is_never_written_or_deleted(self) -> None:
        self.write_config(MAP_WITH_ROLE_AND_LANE)
        before = self.path.read_bytes()
        cases = (("set", "purpse", "purpose"), ("set", "mode", "model"), ("unset", "rol", "role"),
                 ("unset", "lanes", "lane"), ("set", "arg", "args"))
        for verb, given, nearest in cases:
            with self.subTest(verb=verb, given=given):
                argv = ("entry", verb, "Implementer", given) + (("x",) if verb == "set" else ())
                code, _out, err = self.command(*argv)
                self.assertEqual(code, 1)
                self.assertIn(f"unknown key {given!r}", err)
                self.assertIn(f"did you mean {nearest!r}", err)
                self.assertIn("valid keys: purpose, kind, model", err)
                self.assertNotIn("Note:", err)
                self.assertEqual(self.path.read_bytes(), before)
                self.assertEqual(self.log_lines(), [])

    def test_an_unknown_key_with_no_near_key_lists_the_valid_keys(self) -> None:
        self.write_config()
        before = self.path.read_bytes()
        code, _out, err = self.command("entry", "set", "Implementer", "home", "x")
        self.assertEqual(code, 1)
        self.assertIn("unknown key 'home'; valid keys: purpose, kind, model", err)
        self.assertNotIn("did you mean", err)
        self.assertEqual(self.path.read_bytes(), before)


if __name__ == "__main__":
    unittest.main()

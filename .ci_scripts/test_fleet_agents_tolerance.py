#!/usr/bin/env python3
"""Tests for the tolerant entry commands (spec: docs/specs/fleet-config.md, Agent Tool)."""

from __future__ import annotations

import unittest

from test_fleet_agents import EntryCase, yaml_lite


class PositionalArgsTests(EntryCase):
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
    def test_a_slip_of_a_key_is_corrected_with_a_note(self) -> None:
        self.write_config()
        code, _out, err = self.command("entry", "set", "Implementer", "purpse", "Writes more.")
        self.assertEqual(code, 0, err)
        self.assertIn("Note: read purpse as purpose", err)
        self.assertEqual(yaml_lite.load(self.path)["agents"]["Implementer"]["purpose"], "Writes more.")

    def test_a_slip_of_a_key_on_unset(self) -> None:
        self.write_config("agents:\n  FleetCaptain:\n    purpose: P.\n    kind: pi\n    role: captain\n")
        code, _out, err = self.command("entry", "unset", "FleetCaptain", "rol")
        self.assertEqual(code, 0, err)
        self.assertIn("Note: read rol as role", err)

    def test_an_unknown_key_lists_the_valid_keys(self) -> None:
        self.write_config()
        before = self.path.read_bytes()
        for verb in ("set", "unset"):
            with self.subTest(verb=verb):
                argv = ("entry", verb, "Implementer", "home") + (("x",) if verb == "set" else ())
                code, _out, err = self.command(*argv)
                self.assertEqual(code, 1)
                self.assertIn("unknown key 'home'", err)
                self.assertIn("valid keys: purpose, kind, model", err)
                self.assertEqual(self.path.read_bytes(), before)


if __name__ == "__main__":
    unittest.main()

#!/usr/bin/env python3
"""Tests for fleet_agents.py agent commands (spec: docs/specs/fleet-config.md, Agent Tool)."""

from __future__ import annotations

import importlib
import json
import unittest
from unittest import mock

from agent_fleet_test_support import lib
from fleet_agent_real_support import MAP, XORC, RealRunCase
from fleet_query_test_support import UNVERIFIED_GROK

fleet_agents = lib("fleet_agents")
command_gen = lib("command_gen")
errors = lib("errors")
herdr = lib("herdr")
yaml_lite = importlib.import_module("yaml_lite")


def flag(argv: list[str], name: str) -> str:
    """Return the value after name, or empty when the flag is absent."""
    return argv[argv.index(name) + 1] if name in argv else ""


class LaunchTests(RealRunCase):
    def test_launch_quotes_settings_omits_session_and_names_the_thread(self) -> None:
        self.write_config()
        code, out, err = self.command("agent", "launch", "implementer", "--dry-run")
        self.assertEqual((code, err), (0, ""))
        start = next(line for line in self.shown(out)["commands"] if "agent start" in line)
        self.assertNotIn("--resume", start)
        self.assertIn("'example model'", start)
        self.assertIn("'two words'", start)
        self.assertEqual(self.starts(), [])
        self.assertEqual(self.sends, [])
        code, out, err = self.command("agent", "launch", "Implementer")
        self.assertEqual((code, err), (0, ""))
        self.assertEqual(self.shown(out)["action"], "launch")
        started = self.starts()[-1]
        self.assertEqual(started[2], "implementer")
        self.assertIn("example model", started)
        self.assertIn("two words", started)
        self.assertNotIn("--resume", started)
        self.assertIn("--thinking", started)
        self.assertIn("/name Implementer", [row["text"] for row in self.sends])
        self.assertNotIn("/quit", [row["text"] for row in self.sends])
        self.assertTrue(any(call[:2] == ["tab", "create"] and "--no-focus" in call
                            and self.home_path in call and "Implementer" in call for call in self.calls()))

    def test_a_given_shell_pane_is_used_and_a_busy_pane_is_refused(self) -> None:
        self.write_config()
        busy = self.start(name="FleetCaptain")
        code, _out, err = self.command("agent", "launch", "Implementer", busy)
        self.assertEqual(code, 1)
        self.assertIn("not at a shell prompt", err)
        before = {row["pane_id"] for row in self.rows("pane")}
        self.session.command(["tab", "create", "--workspace", self.session.workspace])
        shell = next(row["pane_id"] for row in self.rows("pane") if row["pane_id"] not in before)
        created = len([call for call in self.calls() if call[:2] == ["tab", "create"]])
        code, _out, err = self.command("agent", "launch", "Implementer", shell)
        self.assertEqual((code, err), (0, ""))
        self.assertEqual(flag(self.starts()[-1], "--pane"), shell)
        self.assertEqual(len([call for call in self.calls() if call[:2] == ["tab", "create"]]), created)

    def test_an_existing_tab_is_reused_and_a_running_agent_is_refused(self) -> None:
        self.write_config()
        self.session.command(["tab", "create", "--workspace", self.session.workspace, "--label", "Implementer"])
        created = len([call for call in self.calls() if call[:2] == ["tab", "create"]])
        code, _out, err = self.command("agent", "launch", "Implementer")
        self.assertEqual((code, err), (0, ""))
        self.assertEqual(len([call for call in self.calls() if call[:2] == ["tab", "create"]]), created)
        code, _out, err = self.command("agent", "launch", "Implementer")
        self.assertEqual(code, 1)
        self.assertRegex(err, r"Implementer is already running in pane \S+; use agent relaunch Implementer or "
                              r"agent stop Implementer")

    def test_verified_false_is_a_dry_run_without_the_flag(self) -> None:
        self.write_config("root: agents\nagents:\n  GrokSeat:\n    purpose: Tries grok.\n    kind: grok\n"
                          + UNVERIFIED_GROK)
        code, out, err = self.command("agent", "launch", "GrokSeat")
        self.assertEqual((code, err), (0, ""))
        self.assertEqual((self.shown(out)["dry_run"], self.shown(out)["verified"]), (True, False))
        self.assertTrue(any("agent start" in line for line in self.shown(out)["commands"]))
        self.assertTrue(any(line.endswith("--kind grok -- --trust") for line in self.shown(out)["commands"]))
        self.assertEqual(self.starts(), [])
        self.assertEqual(self.sends, [])

    def test_start_args_lead_the_arguments_and_the_start_echoes(self) -> None:
        spec = {"start_args": ["--trust"], "session_args": ["--resume", "{session_uuid}"],
                "setting_args": {"model": ["--model", "{model}"]}}
        entry = {"model": "m", "args": ["--x"]}
        gen = command_gen.Gen(name="G", herdr_name="g", kind="grok", pane="p1", home="/h", entry=entry,
                              spec=spec, session="0123abcd-0000", fresh=False)
        self.assertEqual(command_gen.start_lines(gen), (
            "herdr agent start g --pane p1 --kind grok -- --trust --resume 0123abcd-0000 --model m --x",))
        fresh, resume = command_gen.start_echoes("grok", spec, entry)
        self.assertEqual(fresh, "grok --trust --model m --x")
        self.assertIsNotNone(resume.fullmatch("grok --trust --resume 0123abcd-0000 --model m --x"))

    def test_a_missing_template_and_an_unknown_placeholder_are_errors(self) -> None:
        self.write_config("root: agents\nagents:\n  Painter:\n    purpose: Draws.\n"
                          "    kind: cursor\n    effort: high\n")
        code, _out, err = self.command("agent", "launch", "Painter")
        self.assertEqual(code, 1)
        self.assertIn("cursor", err)
        self.assertIn("no template for effort", err)
        self.write_config(MAP.replace('["--model", "{model}"]', '["--model", "{nope}"]'))
        code, _out, err = self.command("agent", "launch", "Implementer")
        self.assertEqual(code, 1)
        self.assertIn("setting_args.model", err)
        self.assertIn("{nope}", err)
        self.assertEqual(self.starts(), [])

    def test_a_missing_seat_directory_is_an_error(self) -> None:
        text = XORC.replace("    seat_dir: /work/seat\n", "").replace("    backend: example-backend\n", "")
        self.write_config(text)
        code, _out, err = self.command("agent", "launch", "Worker")
        self.assertEqual(code, 1)
        self.assertIn("seat_dir", err)
        self.assertEqual(self.starts(), [])


class MalformedTabTests(RealRunCase):
    def test_tab_create_that_yields_no_pane_stops(self) -> None:
        self.write_config()
        real = herdr.subprocess_runner

        def malformed(argv):
            # Real herdr cannot acknowledge tab creation without creating its promised pane.
            if argv[:2] == ["tab", "create"]:
                return json.dumps({"result": {}})
            return real(argv)

        with mock.patch.object(herdr, "subprocess_runner", malformed):
            code, _out, err = self.command("agent", "launch", "Implementer")
        self.assertEqual(code, 1)
        self.assertIn("did not yield one new pane", err)
        self.assertEqual(self.starts(), [])

    def test_a_template_refuses_a_herdr_without_the_rename_command(self) -> None:
        self.write_config(XORC)
        self.write_registry()
        real = herdr.subprocess_runner

        def missing(argv):
            # This installed herdr always provides rename; inject only the unsupported-version reply.
            if argv[:3] == ["agent", "rename", "--help"]:
                raise herdr.HerdrUnavailable("no rename")
            return real(argv)

        with mock.patch.object(herdr, "subprocess_runner", missing):
            code, _out, err = self.command("agent", "launch", "Worker")
        self.assertEqual(code, 1)
        self.assertIn("herdr agent rename is not available", err)


if __name__ == "__main__":
    unittest.main()

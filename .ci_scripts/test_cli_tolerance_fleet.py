#!/usr/bin/env python3
"""Tolerant-CLI tables and derived defaults of the agent-fleet tools (docs/specs/cli-tolerance.md, Tool Sections)."""

from __future__ import annotations

import argparse
import contextlib
import io
import tempfile
import unittest
from collections.abc import Callable
from datetime import datetime
from pathlib import Path

from agent_fleet_test_support import NO_XDG_ENV, FakeHerdrRun, call_main, lib
from yaml_lite_test_support import import_lib
from scratch_env import make_temp_dir

cli_tolerance = import_lib("cli_tolerance")
event_log_cli = lib("event_log_cli")
herdr = lib("herdr")
hygiene = lib("hygiene")
kickoff = lib("kickoff")
fleet_monitor = lib("fleet_monitor")
meter_cli = lib("meter_cli")
policy_cli = lib("policy_cli")
repo_hygiene = lib("repo_hygiene")
seat_watch = lib("seat_watch")
watchdog = lib("watchdog")

BAD_NAME = "fleet 'Bad' must match"


def parsed(parser: argparse.ArgumentParser, argv: list[str]) -> argparse.Namespace:
    with contextlib.redirect_stderr(io.StringIO()):
        return cli_tolerance.parse(parser, argv)


class TableTests(unittest.TestCase):
    def check(self, build: Callable[[], argparse.ArgumentParser], cases: list[tuple[list[str], str, object]]) -> None:
        for argv, dest, value in cases:
            with self.subTest(argv=argv):
                self.assertEqual(getattr(parsed(build(), argv), dest), value)

    def test_kickoff(self) -> None:
        self.check(kickoff.build_parser, [(["--fleet-config", "f.yaml"], "config", "f.yaml"),
                                          (["--fleet-name", "alpha"], "fleet", "alpha")])
        for option in ("--as", "--agent", "--name"):
            with self.subTest(option=option), self.assertRaises(SystemExit):
                parsed(kickoff.build_parser(), [option, "coder"])

    def test_fleet_monitor_policy(self) -> None:
        self.check(policy_cli.build_parser, [
            (["show", "--fleet", "alpha"], "fleet", "alpha"), (["--fleet-name", "alpha", "show"], "fleet", "alpha"),
            (["get", "k", "--fleet-name", "alpha"], "fleet", "alpha"),
            (["set", "k", "--from-file", "v.txt"], "file", Path("v.txt")),
            (["notional-gate", "s", "--kind", "pi", "--model", "m", "--reasoning-effort", "high"], "effort", "high"),
            (["notional-gate", "s", "--kind", "pi", "--model", "m", "--effort", "e", "--budget-pool", "p"], "pool",
             "p"),
            (["WATCH", "Show"], "watch_command", "show")])

    def test_fleet_monitor(self) -> None:
        self.check(fleet_monitor.build_parser, [(["--fleet-name", "alpha"], "fleet", "alpha"),
                                                (["--agents-dir", "/a"], "agents_root", Path("/a")),
                                                (["STATUS"], "command", "status")])

    def test_repo_hygiene(self) -> None:
        cases = [(["--fleet-name", "alpha"], "fleet", "alpha"), (["--max-branches", "3"], "branch_cap", 3),
                 (["--max-worktrees", "4"], "worktree_cap", 4), (["--output", "r.yaml"], "result", "r.yaml")]
        for argv, dest, value in cases:
            with self.subTest(argv=argv):
                self.assertEqual(getattr(repo_hygiene.parse_args(argv), dest), value)


class EventTextRepairTests(unittest.TestCase):
    """The event text reads odd spaces, zero-width characters, and line separators; a control character is refused."""

    def append(self, text: str) -> tuple[int, str]:
        home = make_temp_dir(self)
        code, _, err = call_main(event_log_cli.main, ["--fleet", "alpha", "append", text],
                                 lambda out, err: event_log_cli.Io(env=dict(NO_XDG_ENV), home=home,
                                                                   now=lambda: 0.0, out=out, err=err))
        return code, err

    def test_odd_characters_are_repaired_with_notes(self) -> None:
        code, err = self.append("a\u00a0b\u200bc\u2028d")
        self.assertEqual(code, 0, err)
        self.assertIn("Note: read non-breaking and other space characters in TEXT as spaces", err)
        self.assertIn("Note: dropped zero-width characters from TEXT", err)
        self.assertIn('Note: folded line breaks in TEXT into " / "', err)

    def test_escape_is_refused_naming_the_character(self) -> None:
        code, err = self.append("a\x1b[0mb")
        self.assertEqual(code, 1)
        self.assertIn("U+001B", err)
        self.assertIn("offset 1", err)


class FleetDefaultTests(unittest.TestCase):
    """--fleet-name resolves, --fleet moves, and $FLEET_MONITOR_FLEET is reported; a bad name proves which was used."""

    def setUp(self) -> None:
        self.home = make_temp_dir(self)

    def tools(self) -> dict[str, tuple[Callable, Callable, list[str]]]:
        """Each tool's main, Io factory taking (env, out, err), and the arguments after the fleet."""
        home = self.home
        return {
            "event_log": (event_log_cli.main, lambda env, out, err: event_log_cli.Io(
                env=env, home=home, now=lambda: 0.0, out=out, err=err), ["append", "x"]),
            "meter_reader": (meter_cli.meter_main, lambda env, out, err: meter_cli.Io(
                env=env, home=home, cwd=home, now=datetime.now, out=out, err=err), ["pool"]),
            "fleet_monitor_watchdog": (watchdog.main, lambda env, out, err: watchdog.Io(
                env=env, home=home, now=lambda: 0.0, system="Linux", units=None, proc=None, notify_host=None,
                out=out, err=err), []),
            "seat_watch": (seat_watch.main, lambda env, out, err: seat_watch.Io(
                env=env, home=home, herdr_run=None, now=lambda: 0.0, sleep=None, out=out, err=err, subscribe=None), []),
            "fleet_monitor status": (fleet_monitor.main, lambda env, out, err: fleet_monitor.Io(
                env=env, home=home, herdr_run=None, proc=None, now=lambda: 0.0, sleep=None, err=err), ["status"]),
            "fleet_monitor_policy": (policy_cli.main, lambda env, out, err: policy_cli.Io(
                env=env, home=home, now=datetime.now, out=out, err=err), ["show"]),
        }

    def run_tool(self, name: str, argv: list[str], env: dict[str, str]) -> tuple[int, str]:
        main, make_io, _ = self.tools()[name]
        code, _, err = call_main(main, argv, lambda out, err: make_io(env, out, err))
        return code, err

    def test_fleet_name_synonym_and_relocated_fleet(self) -> None:
        for name, (_, _, rest) in self.tools().items():
            for argv in (["--fleet-name", "Bad", *rest], [*rest, "--fleet-name", "Bad"], ["--fleet", "Bad", *rest],
                         [*rest, "--fleet", "Bad"]):
                with self.subTest(tool=name, argv=argv):
                    code, err = self.run_tool(name, argv, dict(NO_XDG_ENV))
                    self.assertEqual(code, 1, err)
                    self.assertIn(BAD_NAME, err)
                    self.assertNotIn("Note: defaulted", err)

    def test_fleet_from_the_environment_is_reported(self) -> None:
        for name, (_, _, rest) in self.tools().items():
            with self.subTest(tool=name):
                code, err = self.run_tool(name, rest, {**NO_XDG_ENV, "FLEET_MONITOR_FLEET": "Bad"})
                self.assertEqual(code, 1, err)
                self.assertTrue(err.startswith("Note: defaulted --fleet to Bad\n"), err)
                self.assertIn(BAD_NAME, err)

    def test_missing_fleet_is_a_usage_error_with_the_old_exit_code(self) -> None:
        for name, (_, _, rest) in self.tools().items():
            with self.subTest(tool=name):
                code, err = self.run_tool(name, rest, dict(NO_XDG_ENV))
                self.assertEqual(code, 1, err)
                self.assertIn("error: the following arguments are required: --fleet\nExample: ", err)
                self.assertIn(" --fleet <FLEET>\n", err)
        main, make_io, _ = self.tools()["fleet_monitor status"]
        code, _, err = call_main(main, [], lambda out, err: make_io(dict(NO_XDG_ENV), out, err))
        self.assertEqual(code, 78, err)


class KickoffDefaultTests(unittest.TestCase):
    def test_fleet_and_config_from_the_environment_are_reported(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            env = {**NO_XDG_ENV, "HOME": tmp, "FLEET_MONITOR_FLEET": "alpha",
                   "AGENT_FLEET_CONFIG": str(Path(tmp) / "missing.yaml")}
            code, _, err = call_main(kickoff.main, [], lambda out, err: kickoff.Io(
                env=env, cwd=Path(tmp), herdr=herdr.Herdr(FakeHerdrRun()), git=hygiene.git_runner,
                now=datetime.now, out=out, err=err))
        self.assertEqual(code, 1)
        self.assertTrue(err.startswith(
            f"Note: defaulted --fleet to alpha\nNote: defaulted --config to {tmp}/missing.yaml\n"), err)


class PolicyUsageTests(unittest.TestCase):
    def test_local_command_is_not_recognized(self) -> None:
        env = {**NO_XDG_ENV, "FLEET_MONITOR_FLEET": "alpha"}
        code, _, err = call_main(policy_cli.main, ["local", "add", "--backend", "gpu", "--pattern", "x"],
                                 lambda out, err: policy_cli.Io(env=env, home=Path("/nonexistent"),
                                                                now=datetime.now, out=out, err=err))
        self.assertNotEqual(code, 0)
        self.assertIn("local", err)
        self.assertNotIn("seats.local", err)

    def test_notional_gate_word_errors_keep_exit_1(self) -> None:
        env = {**NO_XDG_ENV, "FLEET_MONITOR_FLEET": "alpha"}
        for argv, label in ((["two words", "--kind", "pi", "--model", "m", "--effort", "e"], "seat name"),
                            (["s", "--kind", "pi", "--model", "", "--effort", "e"], "--model"),
                            (["s", "--kind", "pi", "--model", "m", "--reasoning-effort", "a\tb"], "--effort")):
            with self.subTest(argv=argv):
                code, _, err = call_main(policy_cli.main, ["notional-gate", *argv],
                                         lambda out, err: policy_cli.Io(env=env, home=Path("/nonexistent"),
                                                                        now=datetime.now, out=out, err=err))
                self.assertEqual(code, 1)
                self.assertIn(f"{label} must be one word of printable characters\nExample: ", err)


if __name__ == "__main__":
    unittest.main()

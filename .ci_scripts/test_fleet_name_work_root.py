"""Fleet name from the work root's fleet configuration (R-FLEET-218)."""

import copy
import io
import os
import unittest
from datetime import datetime, timezone
from pathlib import Path

from agent_fleet_test_support import NO_XDG_ENV, call_main, lib
from fleet_config_test_support import ReaderCase

NOW = datetime(2026, 12, 11, 9, 30, tzinfo=timezone.utc)


class FleetNameWorkRootTests(ReaderCase):
    def setUp(self) -> None:
        super().setUp()
        self.names = lib("names")
        self.config = self.write(self.work / "agents" / "fleet-config.yaml", "fleet: alpha\n")

    def test_require_fleet_order_flag_then_variable_then_work_root(self):
        cases = [("beta", {}, "beta"), (None, {"FLEET_MONITOR_FLEET": "gamma"}, "gamma"), (None, {}, "alpha")]
        for flag, extra, expected in cases:
            with self.subTest(flag=flag, extra=extra):
                self.assertEqual(self.names.require_fleet(flag, {**self.env, **extra}, self.work), expected)

    def test_require_fleet_reads_agent_work_root(self):
        env = {**self.env, "AGENT_WORK_ROOT": str(self.work)}
        self.assertEqual(self.names.require_fleet(None, env, self.base), "alpha")

    def test_require_fleet_without_any_source_fails_as_before(self):
        self.config.write_text("{}\n", encoding="utf-8")
        for cwd in (self.work, self.base):
            with self.subTest(cwd=cwd), self.assertRaises(lib("errors").FleetError) as caught:
                self.names.require_fleet(None, self.env, cwd)
            self.assertIn("pass --fleet or set FLEET_MONITOR_FLEET", str(caught.exception))

    def test_require_fleet_multi_fleet_file_without_key_names_no_fleet(self):
        self.config.unlink()
        self.write(self.work / "agents" / "fleets.yaml", "fleets:\n  one: {}\n  two: {}\n")
        with self.assertRaises(lib("errors").FleetError) as caught:
            self.names.require_fleet(None, self.env, self.work)
        self.assertIn("pass --fleet or set FLEET_MONITOR_FLEET", str(caught.exception))

    def test_require_fleet_reports_a_broken_configuration(self):
        self.config.write_text("fleet: [\n", encoding="utf-8")
        with self.assertRaises(lib("errors").FleetError) as caught:
            self.names.require_fleet(None, self.env, self.work)
        self.assertIn(str(self.config), str(caught.exception))

    def test_default_fleet_notes_the_configuration_file(self):
        parser = lib("names").cli_tolerance.TolerantParser(prog="tool")
        parser.add_argument("--fleet")
        args = parser.parse_args([])
        err = io.StringIO()
        self.names.default_fleet(parser, args, self.env, err, 1, cwd=self.work)
        self.assertEqual(args.fleet, "alpha")
        self.assertIn("defaulted --fleet to alpha", err.getvalue())
        self.assertIn(str(self.config), err.getvalue())

    def test_default_fleet_variable_wins_over_work_root(self):
        parser = lib("names").cli_tolerance.TolerantParser(prog="tool")
        parser.add_argument("--fleet")
        args = parser.parse_args([])
        err = io.StringIO()
        self.names.default_fleet(parser, args, {**self.env, "FLEET_MONITOR_FLEET": "gamma"}, err, 1, cwd=self.work)
        self.assertEqual(args.fleet, "gamma")
        self.assertEqual(err.getvalue(), "Note: defaulted --fleet to gamma\n")

    def test_event_log_append_from_work_root(self):
        env = {**self.env, "AGENT_WORK_ROOT": str(self.work)}
        out, err = io.StringIO(), io.StringIO()
        edges = lib("event_log_cli").Io(env, Path(self.env["HOME"]), lambda: 1_700_000_000.0, out, err)
        self.assertEqual(lib("event_log_cli").main(["append", "Checked in."], edges), 0, err.getvalue())
        self.assertIn("defaulted --fleet to alpha", err.getvalue())
        self.assertIn("Checked in.", out.getvalue())


class FleetNameCallerFolderTests(ReaderCase):
    def setUp(self) -> None:
        super().setUp()
        self.write(self.work / "agents" / "fleet-config.yaml",
                   "fleet: alpha\nagents:\n  coder:\n    purpose: Works.\n    kind: pi\n")

    def test_deleted_process_folder_names_no_fleet(self):
        gone = self.base / "gone"
        gone.mkdir()
        here = os.getcwd()
        self.addCleanup(os.chdir, here)
        os.chdir(gone)
        gone.rmdir()
        with self.assertRaises(lib("errors").FleetError) as caught:
            lib("names").require_fleet(None, self.env)
        self.assertIn("pass --fleet or set FLEET_MONITOR_FLEET", str(caught.exception))

    def test_fleet_agents_reads_the_fleet_from_its_own_folder(self):
        module = lib("fleet_agents")
        out, err = io.StringIO(), io.StringIO()
        edges = module.Io(self.env, self.work, Path(self.env["HOME"]), lambda: 1_700_000_000.0, out, err)
        self.assertEqual(module.main(["entry", "list"], edges), 0, err.getvalue())
        self.assertIn("coder", out.getvalue())

    def test_policy_cli_reads_the_fleet_from_its_own_folder(self):
        self.write_policy()
        module = lib("policy_cli")
        code, out, err = call_main(module.main, ["get", "tick_seconds"], lambda out, err: module.Io(
            env=self.env, home=Path(self.env["HOME"]), cwd=self.work, now=lambda: NOW, out=out, err=err))
        self.assertEqual((code, out), (0, "600\n"), err)
        self.assertIn("defaulted --fleet to alpha", err)

    def test_meter_cli_reads_the_fleet_from_its_own_folder(self):
        self.write_policy()
        module = lib("meter_cli")
        code, _out, err = call_main(module.meter_main, ["zz"], lambda out, err: module.Io(
            env=self.env, home=Path(self.env["HOME"]), cwd=self.work, now=lambda: NOW, out=out, err=err))
        self.assertEqual(code, 1)
        self.assertIn("defaulted --fleet to alpha", err)
        self.assertIn("no budget pool", err)

    def test_meter_cli_load_fleet_finds_the_fleet_from_its_own_folder(self):
        self.write_policy()
        module = lib("meter_cli")
        edges = module.Io(env=self.env, home=Path(self.env["HOME"]), cwd=self.work, now=lambda: NOW,
                          out=io.StringIO(), err=io.StringIO())
        self.assertEqual(module.load_fleet(None, edges).fleet, "alpha")

    def write_policy(self) -> None:
        """Write a valid policy for alpha, the fleet only the work root's configuration names."""
        policy = lib("policy")
        data = copy.deepcopy(policy.DEFAULT_POLICY)
        data["captains"] = [policy.new_captain("work_area", str(self.work), NO_XDG_ENV)]
        data["quartermaster"] = {"name": data["captains"][0]["name"], "inbox": "/q", "operator_inbox": "/o",
                                 "hygiene": {"branch_cap": 3, "worktree_cap": 3}}
        self.write(self.xdg / "agent-fleet" / "fleets" / "alpha" / "policy.yaml", lib("yamlio").dump_yaml(data))


if __name__ == "__main__":
    unittest.main()

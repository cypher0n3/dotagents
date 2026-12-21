"""Fleet Budget: Meter Commands and retirement of policy grants (R-FLEET-117)."""

import unittest
from unittest import mock

from agent_fleet_test_support import call_main, lib
from fleet_budget_test_support import CheckinCase, NOW, yamlio

cli = lib("policy_cli")
policy = lib("policy")


class MeterCommandTests(CheckinCase):
    def setUp(self):
        super().setUp()
        self.allowlist = self.home / "allowlist.yaml"
        switches = {"--pool": "pool", "--timeout": "number", "--format": ["yaml"], "--brief": "none"}
        self.allowlist.write_text(yamlio.dump_yaml({"readers": {"reader": {"switches": switches}}}),
                                  encoding="utf-8")
        self.bin = self.home / "bin"
        self.bin.mkdir()
        executable = self.bin / "reader"
        executable.write_text("#!/bin/sh\nexit 0\n", encoding="utf-8")
        executable.chmod(0o755)
        self.env["PATH"] = str(self.bin)

    def change(self, value, pane=None, key="budget.pools.0.meter.command"):
        env = {**self.env, **({"HERDR_PANE_ID": pane} if pane else {})}
        return call_main(cli.main, ["--fleet", "alpha", "set", key, value],
                         lambda out, err: cli.Io(env, self.home, lambda: NOW, out, err,
                                                 self.home, self.herdr))

    def test_worker_refused_and_file_unchanged(self):
        before = self.policy_path.read_bytes()
        code, _, err = self.change("sh,-c,id", "w1:p5")
        self.assertEqual(code, 1)
        self.assertIn("budget decisions belong", err)
        self.assertEqual(self.policy_path.read_bytes(), before)

    def test_operator_sets_arbitrary_command_and_audits(self):
        code, _, err = self.change("sh,-c,echo hello")
        self.assertEqual(code, 0, err)
        self.assertIn("METER-COMMAND pro by operator", self.log.read_text(encoding="utf-8"))
        self.assertIn("-> sh -c 'echo hello'", self.log.read_text(encoding="utf-8"))

    def test_quartermaster_allowlist_exact_switches_and_path_resolution(self):
        with mock.patch.object(cli, "METER_ALLOWLIST", self.allowlist, create=True):
            code, _, err = self.change("/untrusted/reader,--pool,pro,--timeout,5,--format,yaml,--brief", "w9:p1")
            self.assertEqual(code, 0, err)
            command = yamlio.load_yaml(self.policy_path)["budget"]["pools"][0]["meter"]["command"]
            self.assertEqual(command[0], str(self.bin / "reader"))
            self.assertIn("METER-COMMAND pro by boss", self.log.read_text(encoding="utf-8"))
            for command, word in (("sh,-c,id", "sh"), ("reader,--po,pro", "--po"),
                                  ("reader,--pool,absent", "absent"), ("reader,--timeout,nan", "nan"),
                                  ("reader,--format,json", "json"), ("reader,--timeout", "--timeout"),
                                  ("reader,extra", "extra")):
                with self.subTest(command=command):
                    before = self.policy_path.read_bytes()
                    code, _, err = self.change(command, "w9:p1")
                    self.assertEqual(code, 1)
                    self.assertIn(f"the meter command {word} is not on the allowlist; the operator sets it", err)
                    self.assertEqual(before, self.policy_path.read_bytes())

    def test_quartermaster_must_check_each_write_even_if_command_is_unchanged(self):
        self.assertEqual(self.change("sh,-c,id")[0], 0)
        before = self.policy_path.read_bytes()
        code, _, err = self.change("sh,-c,id", "w9:p1")
        self.assertEqual(code, 1)
        self.assertIn("the meter command sh is not on the allowlist", err)
        self.assertEqual(self.policy_path.read_bytes(), before)

    def test_new_pool_command_is_guarded_and_audited(self):
        argv = ["--fleet", "alpha", "set", "budget.pools.2.name", "other",
                "budget.pools.2.meter.command", "reader,--pool,other"]
        with mock.patch.object(cli, "METER_ALLOWLIST", self.allowlist):
            code, _, err = call_main(cli.main, argv, lambda out, err: cli.Io(
                {**self.env, "HERDR_PANE_ID": "w9:p1"}, self.home, lambda: NOW, out, err,
                self.home, self.herdr))
        self.assertEqual(code, 0, err)
        self.assertIn("METER-COMMAND other by boss", self.log.read_text(encoding="utf-8"))

    def test_worker_cannot_change_holder_and_command_together(self):
        before = self.policy_path.read_bytes()
        argv = ["--fleet", "alpha", "set", "quartermaster.name", "worker",
                "budget.pools.0.meter.command", "reader"]
        code, _, err = call_main(cli.main, argv, lambda out, err: cli.Io(
            {**self.env, "HERDR_PANE_ID": "w1:p5"}, self.home, lambda: NOW, out, err,
            self.home, self.herdr))
        self.assertEqual(code, 1)
        self.assertIn("budget decisions belong", err)
        self.assertEqual(self.policy_path.read_bytes(), before)

    def test_removing_pool_audits_command_removal(self):
        code, _, err = call_main(cli.main, ["--fleet", "alpha", "unset", "budget.pools.0"],
                                 lambda out, err: cli.Io(self.env, self.home, lambda: NOW, out, err,
                                                         self.home, self.herdr))
        self.assertEqual(code, 0, err)
        self.assertIn("METER-COMMAND pro by operator meter ->", self.log.read_text(encoding="utf-8"))

    def test_unrelated_set_still_repairs_unambiguous_policy_drift(self):
        data = yamlio.load_yaml(self.policy_path)
        data["budget"]["pools"][0]["unit"] = "PERCENT"
        self.policy_path.write_text(yamlio.dump_yaml(data), encoding="utf-8")
        code, _, err = self.change("30", key="tick_seconds")
        self.assertEqual(code, 0, err)
        self.assertEqual(yamlio.load_yaml(self.policy_path)["budget"]["pools"][0]["unit"], "percent")

    def test_file_assignment_cannot_bypass_meter_command_validation(self):
        value = self.home / "command.txt"
        value.write_text("sh", encoding="utf-8")
        before = self.policy_path.read_bytes()
        argv = ["--fleet", "alpha", "set", "budget.pools.0.meter.command.0", "--file", str(value)]
        for pane in ("w1:p5", "w9:p1"):
            code, _, _ = call_main(cli.main, argv, lambda out, err: cli.Io(
                {**self.env, "HERDR_PANE_ID": pane}, self.home, lambda: NOW, out, err,
                self.home, self.herdr))
            self.assertEqual(code, 1)
            self.assertEqual(self.policy_path.read_bytes(), before)
        code, _, err = call_main(cli.main, argv, lambda out, err: cli.Io(
            self.env, self.home, lambda: NOW, out, err, self.home, self.herdr))
        self.assertEqual(code, 1, err)
        self.assertEqual(self.policy_path.read_bytes(), before)
        self.assertFalse(self.log.exists())

    def test_policy_grants_are_refused_with_record_remedy(self):
        data = yamlio.load_yaml(self.policy_path)
        data["budget"]["grants"] = []
        self.assertTrue(any("fleet-budget add grant" in error for error in policy.policy_errors(data)))
        code, _, err = self.change("5", key="budget.grants.0.amount")
        self.assertEqual(code, 1)
        self.assertIn("fleet-budget add grant", err)


if __name__ == "__main__":
    unittest.main()

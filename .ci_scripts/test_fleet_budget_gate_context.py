"""Fleet Budget: captain gate and meter use the quartermaster's policy and event log."""

from dataclasses import replace
import io
import unittest
from unittest import mock

from agent_fleet_test_support import call_main, lib
from fleet_budget_test_support import CheckinCase, NOW, yamlio
from test_agent_fleet_budget import reading, local_policy, local_registry

meter_cli = lib("meter_cli")
meter = lib("meter")
policy_cli = lib("policy_cli")


class GateContextTests(CheckinCase):
    def setUp(self):
        super().setUp()
        self.work = self.home / "work"
        self.work.mkdir()
        (self.work / "agents").mkdir()
        (self.work / "t.yaml").write_text("todos: []\n", encoding="utf-8")
        captain = yamlio.load_yaml(self.policy_path)
        captain.pop("quartermaster")
        captain["budget"]["pools"] = []
        captain["captains"][0]["work_area"] = str(self.work)
        destination = self.policy_path.parent.parent / "beta" / "policy.yaml"
        destination.parent.mkdir()
        destination.write_text(yamlio.dump_yaml(captain), encoding="utf-8")
        self.env.update(AGENT_WORK_ROOT=str(self.work), FLEET_MONITOR_FLEET="beta")

    def reference(self, name="pro", **keys):
        path = self.policy_path.parent.parent / "beta" / "policy.yaml"
        data = yamlio.load_yaml(path)
        data["budget"]["pools"] = [{"name": name, **keys}]
        path.write_text(yamlio.dump_yaml(data), encoding="utf-8")

    def test_name_only_reference_uses_shared_settings_and_lower_override(self):
        self.reference(fleet_override={"reserve_percent": 30})
        edges = meter_cli.Io(self.env, self.home, self.work, lambda: NOW, io.StringIO(), io.StringIO())
        fleet = meter_cli.load_fleet("beta", edges)
        source = yamlio.load_yaml(self.policy_path)["budget"]["pools"][0]
        resolved = fleet.policy["budget"]["pools"][0]
        self.assertEqual(resolved["meter"], source["meter"])
        self.assertEqual(resolved["allowance"], source["allowance"])
        self.assertEqual(resolved["fleet_override"], {"reserve_percent": 30})
        self.assertEqual(fleet.log, self.log)
        with mock.patch.object(meter, "read", return_value=reading(80)) as reader:
            self.assertEqual(meter_cli.meter_main(["pro"], edges), 0, edges.err.getvalue())
        self.assertEqual(reader.call_args.args[0], source["meter"]["command"])

    def test_unknown_reference_and_raised_override_are_refused(self):
        for name, override, message in (("missing", {}, "missing"),
                                        ("pro", {"reserve_percent": 0}, "may only lower")):
            with self.subTest(name=name, override=override):
                self.reference(name, fleet_override=override)
                edges = meter_cli.Io(self.env, self.home, self.work, lambda: NOW, io.StringIO(), io.StringIO())
                with mock.patch.object(meter, "read") as reader:
                    self.assertEqual(meter_cli.meter_main(["pro"], edges), 1)
                self.assertIn(message, edges.err.getvalue())
                reader.assert_not_called()

    def test_resource_policy_must_declare_its_pool(self):
        data = yamlio.load_yaml(self.policy_path)
        data["budget"]["pools"] = [{"name": "pro"}]
        self.policy_path.write_text(yamlio.dump_yaml(data), encoding="utf-8")
        edges = meter_cli.Io(self.env, self.home, self.work, lambda: NOW, io.StringIO(), io.StringIO())
        self.assertEqual(meter_cli.meter_main(["pro"], edges), 1)
        self.assertIn("meter", edges.err.getvalue())

    def test_reference_is_not_a_meter_command_change(self):
        code, _, err = call_main(policy_cli.main,
                                 ["--fleet", "beta", "set", "budget.pools.0.name", "pro",
                                  "budget.pools.0.fleet_override.reserve_percent", "30"],
                                 lambda out, err: policy_cli.Io(
                                     self.env, self.home, lambda: NOW, out, err, self.work))
        self.assertEqual(code, 0, err)
        data = yamlio.load_yaml(self.policy_path.parent.parent / "beta" / "policy.yaml")
        self.assertEqual(data["budget"]["pools"],
                         [{"name": "pro", "fleet_override": {"reserve_percent": 30}}])
        self.assertFalse(self.log.exists())

    def test_meter_and_gate_share_resource_history(self):
        self.reference()
        code, _, err = self.command("add", "grant", "pro", "10", "--until", "1h")
        self.assertEqual(code, 0, err)
        edges = meter_cli.Io(self.env, self.home, self.work, lambda: NOW, io.StringIO(), io.StringIO())
        with mock.patch.object(meter, "read", return_value=reading(80)):
            self.assertEqual(meter_cli.meter_main(["pro"], edges), 0, edges.err.getvalue())
            code, out, err = call_main(policy_cli.main,
                                       ["notional-gate", "worker", "--kind", "pi", "--model", "small",
                                        "--effort", "low", "--pool", "pro"],
                                       lambda stdout, stderr: policy_cli.Io(
                                           self.env, self.home, lambda: NOW, stdout, stderr, self.work))
        self.assertEqual(code, 0, err + out)
        self.assertIn("cost_hint: null", out)
        history = self.log.read_text(encoding="utf-8")
        for kind in ("METER", "GRANT-START", "NOTIONAL-START"):
            self.assertIn(kind + " pro", history)
        self.assertFalse((self.log.parent.parent / "beta" / self.log.name).exists())

    def test_local_gate_needs_no_resource_policy_or_record_store(self):
        path = self.policy_path.parent.parent / "beta" / "policy.yaml"
        data = local_policy(yamlio.load_yaml(path), {"worker"}, self.work)
        data["backends"]["registry"] = str(local_registry(self.work))
        path.write_text(yamlio.dump_yaml(data), encoding="utf-8")
        self.policy_path.unlink()
        self.state.mkdir(parents=True)
        (self.state / "budget-records.yaml").write_text("not records", encoding="utf-8")
        code, out, err = call_main(policy_cli.main,
                                   ["notional-gate", "worker", "--kind", "pi", "--model", "small", "--effort", "low"],
                                   lambda stdout, stderr: policy_cli.Io(
                                       self.env, self.home, lambda: NOW, stdout, stderr, self.work))
        self.assertEqual(code, 0, err + out)
        self.assertIn("reason: local seat", out)

    def test_missing_or_ambiguous_holder_is_error(self):
        edges = meter_cli.Io(self.env, self.home, self.work, lambda: NOW, io.StringIO(), io.StringIO())
        self.policy_path.unlink()
        self.assertEqual(meter_cli.meter_main(["pro"], edges), 1)
        self.assertIn("candidates: none", edges.err.getvalue())
        self.assertEqual(meter_cli.meter_main(["pro"], replace(edges, out=io.StringIO())), 1)


if __name__ == "__main__":
    unittest.main()

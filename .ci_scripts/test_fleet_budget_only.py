"""Fleet Budget: Budget-Only Policies run records, check-in, and watch on a host with no fleet."""

from datetime import timedelta
import unittest

from agent_fleet_test_support import call_main
from fleet_budget_test_support import NOW, WatchCase, base_policy, lib, policy, policy_cli, yamlio

budget_context = lib("budget_context")


class BudgetOnlyTests(WatchCase):
    def setUp(self):
        super().setUp()
        data = yamlio.load_yaml(self.policy_path)
        self.policy_path.write_text(yamlio.dump_yaml({key: data[key] for key in ("quartermaster", "budget")}),
                                    encoding="utf-8")

    def test_a_policy_with_only_the_quartermaster_and_budget_is_valid(self):
        loaded = policy.PolicyStore(self.policy_path.parent).load_valid()
        self.assertEqual(loaded["captains"], [])
        self.assertEqual(loaded["stall"], policy.DEFAULT_POLICY["stall"])
        for data in ({"budget": {"pools": []}}, {"quartermaster": loaded["quartermaster"], "admiral": {}}):
            with self.subTest(keys=sorted(data)):
                self.assertIn("captains", " ".join(policy.policy_errors(data)))

    def test_watch_and_check_in_run_from_it(self):
        self.assertEqual(self.tick()[0], 0)
        self.now += timedelta(minutes=5)
        self.used = 50
        self.assertEqual(self.tick()[0], 0)
        self.assertCountEqual(self.names(), ["worker", "captain", "coord", "boss"])
        code, out, err = self.command("check-in")
        self.assertEqual(code, 0, err)
        self.assertEqual(yamlio.yaml_lite.loads(out)["pools"][0]["used"], 50)

    def test_a_captain_fleet_refers_to_its_pools_by_name(self):
        data = base_policy({"name": "pro"})
        data["captains"][0].update(quartermaster="boss", quartermaster_inbox="/w/q")
        beta = self.policy_path.parent.parent / "beta" / "policy.yaml"
        beta.parent.mkdir()
        beta.write_text(yamlio.dump_yaml(data), encoding="utf-8")
        context = budget_context.resolve("beta", self.env, self.home)
        self.assertEqual((context.fleet, [pool["meter"]["command"] for pool in context.pools]),
                         ("alpha", [["fake-meter"]]))

    def test_the_policy_tool_creates_one_from_nothing(self):
        def run(*words):
            return call_main(policy_cli.main, ["--fleet", "host", *words], lambda out, err: policy_cli.Io(
                env=self.env, home=self.home, now=lambda: NOW, out=out, err=err, cwd=self.home,
                herdr_run=self.herdr))

        code, _, err = run("set", "quartermaster.name", "qm", "quartermaster.inbox", "/q",
                           "quartermaster.operator_inbox", "/o", "quartermaster.hygiene.branch_cap", "3",
                           "quartermaster.hygiene.worktree_cap", "3")
        self.assertEqual(code, 0, err)
        code, out, err = run("check")
        self.assertEqual(code, 0, err + out)


if __name__ == "__main__":
    unittest.main()

"""Fleet Budget: Spills to Paid Use alerts when a model-scoped limit runs out (Pools in Policy)."""

from datetime import timedelta
import unittest

from fleet_budget_test_support import WatchCase, base_policy, pool_entry, policy


class SpillTests(WatchCase):
    def setUp(self):
        super().setUp()
        work = self.home / "work"
        (work / "agents").mkdir(parents=True)
        (work / "agents" / "fleet-config.yaml").write_text(
            "agents:\n  worker:\n    purpose: Builds.\n    kind: codex\n    model: big\n"
            "  helper:\n    purpose: Helps.\n    kind: codex\n    model: small\n", encoding="utf-8")
        self.rows.append({"name": "helper", "pane_id": "w1:p5", "workspace_id": "w1", "agent": "codex",
                          "agent_status": "working"})

        def spill(data):
            data["budget"]["pools"][0].update(spills_to="extra", models=["big"])
            data["budget"]["pools"].append({"name": "extra", "unit": "amount", "money": True,
                                            "meter": {"command": ["fake-meter"]}})
        self.change_policy(spill)
        self.add_record("day-target", "200")

    def spills(self):
        return [(name, text) for name, text in self.sent if text.startswith("SPILL ")]

    def test_sub_pool_at_100_tells_the_captain_of_a_seat_still_on_its_model(self):
        self.used = 99
        self.tick()
        self.assertEqual(self.spills(), [])
        self.advance(100)
        self.tick()
        self.advance(101)
        self.tick()
        self.assertCountEqual([name for name, _ in self.spills()], ["boss", "captain"])
        self.assertTrue(all("spills_to=extra" in text and "charges" in text for _, text in self.spills()))
        self.start, self.reset = self.now, self.now + timedelta(days=7)
        self.advance(100)
        self.tick()
        self.assertEqual(len(self.spills()), 4)

    def test_idle_seats_on_the_model_tell_only_the_quartermaster(self):
        self.rows[0]["agent_status"] = "idle"
        self.used = 100
        self.tick()
        self.assertEqual([name for name, _ in self.spills()], ["boss"])


class SpillPolicyTests(unittest.TestCase):
    def test_spills_to_needs_a_declared_amount_pool_and_models(self):
        extra = pool_entry(name="extra", unit="amount", money=True)
        self.assertEqual(policy.policy_errors(base_policy(pool_entry(spills_to="extra", models=["big"]), extra)), [])
        for pool in (pool_entry(spills_to="extra"), pool_entry(spills_to="extra", models=[]),
                     pool_entry(models=["big"]), pool_entry(spills_to="nope", models=["big"]),
                     pool_entry(spills_to="pro", models=["big"])):
            with self.subTest(pool=pool):
                self.assertTrue(policy.policy_errors(base_policy(pool, extra)))


if __name__ == "__main__":
    unittest.main()

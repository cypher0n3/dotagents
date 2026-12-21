"""Fleet Budget: a pool shared with users outside the fleet (Pools in Policy, Jumps, Cost Hints)."""

import unittest

from agent_fleet_test_support import lib
from fleet_budget_test_support import NOW, WatchCase, yamlio

checkin = lib("budget_checkin")
OUTSIDE = "includes use outside the fleet"


class SharedPoolTests(WatchCase):
    def share(self):
        self.change_policy(lambda data: data["budget"]["pools"][0].update(shared=True))

    def test_a_rise_with_no_member_working_goes_to_the_quartermaster_only(self):
        self.share()
        self.tick()
        self.rows[0]["agent_status"] = "idle"
        self.advance(47)
        self.tick()
        self.assertEqual(self.names("JUMP"), ["boss"])

    def test_a_rise_with_a_member_working_reaches_its_captain(self):
        self.share()
        self.tick()
        self.advance(47)
        self.tick()
        self.assertCountEqual(self.names("JUMP"), ["boss", "captain"])

    def test_stop_and_check_in_say_usage_includes_outside_use(self):
        self.share()
        self.tick()
        self.advance(50)
        self.tick()
        stops = [text for _, text in self.sent if text.startswith("STOP ")]
        self.assertTrue(stops and all(OUTSIDE in text for text in stops))
        code, out, err = self.command("check-in")
        self.assertEqual(code, 0, err)
        pool = yamlio.yaml_lite.loads(out)["pools"][0]
        self.assertTrue(pool["shared"])
        self.assertIn(OUTSIDE, pool["note"])

    def test_an_unshared_pool_says_nothing_of_outside_use(self):
        self.tick()
        self.advance(50)
        self.tick()
        self.assertFalse(any(OUTSIDE in text for _, text in self.sent))


class SharedHintTests(unittest.TestCase):
    def test_shared_pool_learns_no_cost_hint_but_keeps_records(self):
        pool = {"name": "pro", "shared": True, "allowance": {"cheap_models": [{"model": "small", "effort": "low"}]}}
        entries = [f"2026-12-12T10:00:00Z BURN pro small low {value}" for value in range(5)]
        self.assertEqual(checkin.hints(pool, [], entries, NOW)[0]["value"], None)
        record = {"id": "hint", "pool": "pro", "kind": "cost-hint", "value": 2,
                  "scope": {"model": ["small"], "effort": "low"}}
        self.assertEqual(checkin.hints(pool, [record], entries, NOW)[0]["source"], "record")


if __name__ == "__main__":
    unittest.main()

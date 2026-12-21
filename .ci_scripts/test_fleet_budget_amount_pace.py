"""Fleet Budget: an amount pool to be spent in full gets a pace line (Amount Pools, Check-In)."""

from datetime import timedelta
import unittest

from fleet_budget_test_support import WatchCase, yamlio


class AmountPaceTests(WatchCase):
    def setUp(self):
        super().setUp()
        self.change_policy(lambda data: data["budget"]["pools"][0].update(unit="amount", money=True))
        self.kind = "used_amount"
        self.add_record("target", "1000")
        self.add_record("cap", "1050")
        self.assertEqual(self.command("end", "pro", "day-target")[0], 0)
        self.now -= timedelta(hours=12)

    def report(self):
        code, out, err = self.command("check-in")
        self.assertEqual(code, 0, err + out)
        return yamlio.yaml_lite.loads(out)["pools"][0]

    def test_a_pool_behind_its_line_is_flagged(self):
        self.used = 90
        self.tick()
        self.now += timedelta(hours=12)
        self.used = 100
        self.tick()
        pool = self.report()
        self.assertEqual((pool["unit"], pool["target"], pool["day_target"], pool["mark"]), ("amount", 1000, 1000, 545))
        self.assertEqual(pool["pace"], "behind")
        self.assertIn("behind_pace", pool["flags"])
        self.assertEqual(pool["budget"], 1050)

    def test_a_pool_on_track_below_its_cap(self):
        self.used = 100
        self.tick()
        self.now += timedelta(hours=9)
        self.used = 437.5
        self.tick()
        self.now += timedelta(hours=3)
        self.used = 550
        self.tick()
        pool = self.report()
        self.assertEqual((pool["pace"], pool["flags"], pool["mark"]), ("on the mark", [], 550))
        self.assertAlmostEqual(pool["rate_per_hour"]["low"], 111.5 / 3)
        self.assertAlmostEqual(pool["window_projected"]["high"], 551 + 113.5 * 4)
        self.assertEqual(pool["window_projection"], "on_track")
        self.assertIsNone(pool["exhausts_at"])
        self.assertEqual(self.names("AMOUNT-STOP"), [])

    def test_an_amount_pool_with_only_a_cap_has_no_line(self):
        self.command("end", "pro", "target")
        self.used = 100
        self.tick()
        pool = self.report()
        self.assertNotIn("day_target", pool)
        self.assertNotIn("pace", pool)


if __name__ == "__main__":
    unittest.main()

"""Fleet Budget: paid overage stops, warn amounts, and expiry at another pool's reset (Amount Pools)."""

from datetime import timedelta
import unittest

from agent_fleet_test_support import lib
from fleet_budget_test_support import WatchCase, yamlio

meter = lib("meter")
QUIET = "landings, failures, and operator items"
FINISH = "finish your current unit (commit, gate, push, report), take nothing new, then close"


class OverageTests(WatchCase):
    def amount_pool(self, **extra):
        self.change_policy(lambda data: data["budget"]["pools"][0].update(unit="amount", money=True, **extra))
        self.kind = "used_amount"
        self.used = 0

    def records(self):
        code, out, err = self.command("list")
        self.assertEqual(code, 0, err)
        return yamlio.yaml_lite.loads(out)["records"]

    def test_warn_amount_on_a_cap_warns_once_per_window(self):
        self.amount_pool()
        self.add_record_args("cap", "30", "--warn", "25")
        warn = [row for row in self.records() if row["kind"] == "warn"]
        self.assertEqual([row["value"] for row in warn], [25])
        self.assertEqual(sum(line.split(" ", 1)[1].startswith("BUDGET-ADD") for line in self.events()), 4)
        self.tick()
        for used in (24, 25, 26):
            self.advance(used)
            self.tick()
        self.assertEqual(self.names("AMOUNT-WARN"), ["boss"])
        self.assertTrue(any(text.startswith("AMOUNT-WARN pro warn=25 spent=25") for _, text in self.sent))
        self.start, self.reset = self.now, self.now + timedelta(days=1)
        self.advance(26)
        self.tick()
        self.assertEqual(self.names("AMOUNT-WARN"), ["boss", "boss"])

    def test_quiet_mode_stop_from_a_cap_reaches_coordinators(self):
        self.amount_pool()
        self.add_record_args("cap", "30", "--stop-scope", "all")
        self.tick()
        self.advance(30)
        self.tick()
        stops = [(name, text) for name, text in self.sent if text.startswith("AMOUNT-STOP ")]
        self.assertCountEqual([name for name, _ in stops], ["worker", "captain", "coord", "boss"])
        leads = [text for name, text in stops if name != "worker"]
        self.assertTrue(all(QUIET in text and "keep coordinating" not in text for text in leads))

    def test_pool_stop_scope_all_quiets_a_percent_stop(self):
        self.change_policy(lambda data: data["budget"]["pools"][0].update(stop_scope="all"))
        self.tick()
        self.advance(50)
        self.tick()
        stops = [text for name, text in self.sent if text.startswith("STOP ") and name != "worker"]
        self.assertTrue(stops and all(QUIET in text for text in stops))

    def test_ordinary_stop_keeps_coordination(self):
        self.amount_pool()
        self.add_record_args("cap", "30")
        self.advance(30)
        self.tick()
        stops = [text for name, text in self.sent if text.startswith("AMOUNT-STOP ") and name != "worker"]
        self.assertTrue(stops and all(QUIET not in text and "keep coordinating" in text for text in stops))

    def stop_texts(self, prefix: str) -> dict:
        return {name: text for name, text in self.sent if text.startswith(prefix)}

    def test_default_stop_tells_workers_to_finish_their_unit(self):
        """R-FLEET-217: workers get the finish text; captains, coordinators, and the quartermaster get STOP."""
        self.tick()
        self.advance(50)
        self.tick()
        stops = self.stop_texts("STOP ")
        self.assertIn("worker", stops)
        self.assertIn(FINISH, stops["worker"])
        self.assertNotIn("keep coordinating", stops["worker"])
        leads = {name: text for name, text in stops.items() if name != "worker"}
        self.assertTrue({"captain", "boss"} <= set(leads))
        self.assertTrue(all("keep coordinating" in text and FINISH not in text for text in leads.values()))

    def test_hard_stop_mode_stops_workers_now(self):
        self.change_policy(lambda data: data["budget"]["pools"][0].update(stop_mode="hard"))
        self.tick()
        self.advance(50)
        self.tick()
        stops = self.stop_texts("STOP ")
        self.assertIn("worker", stops)
        self.assertTrue(all("keep coordinating" in text and FINISH not in text for text in stops.values()))

    def test_default_amount_stop_tells_workers_to_finish_their_unit(self):
        self.amount_pool()
        self.add_record_args("cap", "30")
        self.advance(30)
        self.tick()
        stops = self.stop_texts("AMOUNT-STOP ")
        self.assertIn(FINISH, stops["worker"])
        self.assertNotIn(FINISH, stops["captain"])

    def test_pool_alert_percents_replace_the_shared_ones(self):
        self.amount_pool(amount_alert_percents=[80])
        self.add_record_args("cap", "100")
        for used in (50, 90):
            self.advance(used)
            self.tick()
        self.assertTrue(any(text.startswith("AMOUNT pro 80 ") for _, text in self.sent))
        self.assertFalse(any(text.startswith(("AMOUNT pro 50 ", "AMOUNT pro 90 ")) for _, text in self.sent))

    def test_until_reset_of_another_pool(self):
        self.change_policy(lambda data: data["budget"]["pools"].append(
            {"name": "extra", "unit": "amount", "money": True, "meter": {"command": ["fake-meter"]}}))
        self.tick()
        code, _, err = self.command("add", "cap", "extra", "30", "--until", "reset:pro")
        self.assertEqual(code, 0, err)
        cap = [row for row in self.records() if row["pool"] == "extra"][0]
        self.assertEqual(cap["until"], meter.fmt(self.reset))
        code, _, err = self.command("add", "cap", "extra", "30", "--until", "reset:nope")
        self.assertEqual(code, 1)
        self.assertIn("nope", err)
        self.now = self.reset + timedelta(minutes=1)
        self.assertFalse([row for row in self.records() if row["pool"] == "extra"])

    def test_misplaced_overage_options_are_refused(self):
        for words in (("cap", "pro", "30", "--warn", "25"), ("target", "pro", "30", "--stop-scope", "all"),
                      ("warn", "pro", "25"), ("cap", "pro", "30", "--stop-scope", "some")):
            with self.subTest(words=words):
                code, _, _ = self.command("add", *words)
                self.assertNotEqual(code, 0)

    def add_record_args(self, *words):
        code, _, err = self.command("add", words[0], "pro", *words[1:])
        self.assertEqual(code, 0, err)


if __name__ == "__main__":
    unittest.main()

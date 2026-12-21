"""Fleet Budget: Shortfall Lines record each window's and day's unused share, shown in the check-in."""

from datetime import timedelta
import unittest

from fleet_budget_test_support import WatchCase, yamlio


class ShortfallTests(WatchCase):
    def lines(self, kind):
        return [entry.split(" ", 1)[1] for entry in self.events() if entry.split(" ", 2)[1] == kind]

    def reset_now(self, early=False):
        if not early:
            self.now = self.reset + timedelta(hours=1)
            self.start = self.reset
        else:
            self.start = self.now
        self.reset = self.start + timedelta(days=7)
        self.used = 1

    def test_normal_reset_logs_the_window_shortfall_and_check_in_shows_it(self):
        self.used = 80
        self.tick()
        self.advance(80)
        self.tick()
        self.assertEqual(self.lines("WINDOW-END"), [])
        self.reset_now()
        self.tick()
        self.tick()
        self.assertEqual(self.lines("WINDOW-END"), ["WINDOW-END pro used=80 target=100 short=20"])
        code, out, err = self.command("check-in")
        self.assertEqual(code, 0, err)
        last = yamlio.yaml_lite.loads(out)["pools"][0]["last_window"]
        self.assertEqual((last["used"], last["target"], last["short"]), (80, 100, 20))

    def test_early_reset_logs_the_window_shortfall(self):
        self.add_record("target", "101")
        self.used = 30
        self.tick()
        self.advance(30)
        self.reset_now(early=True)
        self.tick()
        self.assertEqual(self.lines("WINDOW-END"), ["WINDOW-END pro used=30 target=101 short=71"])

    def test_a_window_past_its_target_has_no_shortfall(self):
        self.used = 102
        self.tick()
        self.reset_now()
        self.tick()
        self.assertEqual(self.lines("WINDOW-END"), ["WINDOW-END pro used=102 target=100 short=0"])

    def test_day_end_is_logged_at_the_first_tick_after_midnight(self):
        self.reset += timedelta(days=3)
        self.now = self.now.replace(hour=23, minute=55)
        self.used = 45
        self.tick()
        self.assertEqual(self.lines("DAY-END"), [])
        self.advance(45)
        self.tick()
        self.advance(46)
        self.tick()
        self.assertEqual(self.lines("DAY-END"), ["DAY-END pro used=45 day_target=50"])

    def test_dry_run_logs_neither_and_a_pending_window_ends_nothing(self):
        self.used = 40
        self.tick()
        self.reset_now()
        self.tick(dry=True)
        self.assertEqual(self.lines("WINDOW-END"), [])
        self.start, self.used = self.now, 0
        self.tick()
        self.advance(0)
        self.start = self.now
        self.reset = self.now + timedelta(days=7)
        self.tick()
        self.assertEqual(len(self.lines("WINDOW-END")), 1)


if __name__ == "__main__":
    unittest.main()

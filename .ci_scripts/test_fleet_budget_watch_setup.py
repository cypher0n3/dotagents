"""Fleet Budget: Timers and Setup contract tests, with no scheduler mutations."""

import os
import plistlib
import unittest

from agent_fleet_test_support import SKILL, lib
from fleet_budget_test_support import GrantCase, yamlio


class WatchSetupTests(GrantCase):
    def check(self, system="Linux", active=False, enabled=True):
        report = lib("setup_report").Report()
        calls = []

        def run(argv):
            calls.append(argv)
            if argv[0] == "systemctl":
                return 0, ("enabled" if enabled else "disabled") if argv[2] == "is-enabled" else (
                    "active" if active else "inactive"), ""
            if argv[1] == "print-disabled":
                return 0, 'disabled services = {\n "quartermaster-budget-watch.alpha" => ' + (
                    "false" if enabled else "true") + '\n}', ""
            target = argv[-1]
            return (0, f"{target} = {{\n\tstate = not running\n}}", "") if active else (
                113, "", 'Could not find service "quartermaster-budget-watch.alpha"')

        lib("budget_watch_setup").check(system, run, "alpha", env=self.env, home=self.home, report=report)
        self.assertTrue(all(argv[1] in ("--user", "print", "print-disabled") for argv in calls))
        return report

    def test_declared_pool_without_active_timer_is_a_finding(self):
        report = self.check()
        self.assertTrue(report.has_findings())
        self.assertEqual(report.items[0]["id"], "budget-watch")
        self.assertIn("alpha", report.items[0]["detail"])
        self.assertFalse(self.check(active=True).has_findings())

    def test_loaded_idle_launchd_job_is_active_unless_disabled(self):
        self.assertFalse(self.check("Darwin", active=True).has_findings())
        self.assertTrue(self.check("Darwin").has_findings())
        self.assertTrue(self.check("Darwin", active=True, enabled=False).has_findings())

    def test_no_pool_needs_no_timer_and_queries_no_scheduler(self):
        data = yamlio.load_yaml(self.policy_path)
        data["budget"]["pools"] = []
        self.policy_path.write_text(yamlio.dump_yaml(data), encoding="utf-8")
        self.assertEqual(self.check().items, [])

    def test_templates_run_the_budget_commands_at_the_required_intervals(self):
        cases = (("quartermaster-budget-watch", "watch", 300),
                 ("quartermaster-budget-check-in", "check-in", 3600))
        for job, command, interval in cases:
            root = SKILL / "references"
            service = (root / "systemd" / f"{job}@.service").read_text()
            self.assertIn(f"fleet_budget.py --fleet %i {command}", service)
            self.assertIn("SuccessExitStatus=3", service)
            timer = (root / "systemd" / f"{job}@.timer").read_text()
            self.assertIn("OnCalendar=*-*-* *:0/5:00" if interval == 300 else "OnCalendar=hourly", timer)
            text = (root / "launchd" / f"{job}.plist").read_text()
            data = plistlib.loads(text.replace("@HOME@", "/home/example").replace("@FLEET@", "alpha").encode())
            self.assertEqual(data["ProgramArguments"][-1], command)
            self.assertEqual(data["StartInterval"], interval)
            self.assertNotIn("HERDR_ENV", data["EnvironmentVariables"])
            self.assertEqual(data["Label"], f"{job}.alpha")
        self.assertIsInstance(os.getuid(), int)


if __name__ == "__main__":
    unittest.main()

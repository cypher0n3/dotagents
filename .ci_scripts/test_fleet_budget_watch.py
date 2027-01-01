"""Fleet Budget: The Watch acceptance tests with fake process boundaries and a fixed clock."""

import unittest
from dataclasses import replace
from unittest import mock

from agent_fleet_test_support import lib
from fleet_budget_test_support import WatchCase, yamlio

recipients = lib("budget_watch_recipients")


class WatchTests(WatchCase):
    def test_help_example_demonstrates_a_watch_dry_run(self):
        code, output, err = self.command("--help")
        self.assertEqual(code, 0, err)
        example = output.split("Input example (YAML):\n", 1)[1].strip()
        document = yamlio.yaml_lite.loads(example)
        self.assertEqual(document["watch"], {"fleet": "example", "dry-run": True})
        self.assertIn('fleet: "example"', example)

    def test_an_audience_note_prints_when_it_first_appears_and_not_on_every_tick(self):
        read = recipients.read

        def noted(*args, **kwargs):
            return replace(read(*args, **kwargs), notes=["captain captain: a worker workspace label is not listed"])

        with mock.patch.object(recipients, "read", noted):
            first = self.tick()[2]
            self.advance(5)
            second = self.tick()[2]
        self.assertEqual(first.count("Warning: captain captain: a worker workspace label is not listed"), 1)
        self.assertNotIn("a worker workspace label is not listed", second)

    def test_stop_once_per_day_target_and_retry_blocked(self):
        self.assertEqual(self.tick()[0], 0)
        self.outcomes["worker"] = 12
        self.advance(50)
        self.assertEqual(self.tick()[0], 0)
        self.assertCountEqual(self.names(), ["worker", "captain", "coord", "boss"])
        self.advance(50)
        self.tick()
        self.assertEqual(self.names().count("worker"), 2)
        self.assertEqual(self.names().count("captain"), 1)
        self.outcomes["worker"] = 0
        self.advance(50)
        self.tick()
        self.advance(50)
        self.tick()
        self.assertEqual(self.names().count("worker"), 3)
        self.add_record("day-target", "55")
        self.advance(55)
        self.tick()
        self.assertEqual(self.names().count("captain"), 2)
        self.assertTrue(any("DELIVERY pro STOP worker blocked" in line for line in self.events()))

    def test_day_begins_past_stop_and_breach(self):
        self.used = 60
        self.tick()
        self.assertEqual(self.sent, [])
        self.assertTrue(any("CARRIED pro" in line for line in self.events()))
        self.advance(60)
        self.tick()
        self.assertEqual(self.sent, [])

    def test_dry_run_at_line_leaves_state_and_next_live_stop(self):
        self.tick()
        before = self.state_path.read_bytes()
        self.advance(50)
        code, output, err = self.tick(dry=True)
        self.assertEqual(code, 0, err)
        self.assertIn("STOP", output)
        self.assertEqual(self.sent, [])
        self.assertEqual(self.state_path.read_bytes(), before)
        self.assertFalse((self.home / "operator").exists())
        self.tick()
        self.tick()
        self.assertEqual(self.names().count("worker"), 1)
        self.assertIn("already_sent: true", self.tick(dry=True)[1])

    def test_jump_first_seen_by_dry_run(self):
        self.tick()
        self.advance(47)
        self.assertIn("JUMP", self.tick(dry=True)[1])
        self.assertEqual(self.sent, [])
        self.tick()
        self.assertCountEqual(self.names("JUMP"), ["captain", "boss"])

    def test_coordinator_without_working_member(self):
        self.tick()
        self.rows[0]["agent_status"] = "idle"
        self.advance(50)
        self.tick()
        self.assertCountEqual(self.names(), ["coord", "boss"])

    def test_breach_inbox_and_failed_urgent_push_retry(self):
        self.change_policy(lambda data: data["quartermaster"].update(urgent_push=["fake-push", "arg"]))
        self.tick()
        self.push_code = 1
        self.advance(52)
        self.tick()
        self.assertEqual(len(self.pushes), 1)
        self.assertEqual(len(list((self.home / "operator").glob("*.md"))), 1)
        self.assertEqual(self.pushes[0][:2], ["fake-push", "arg"])
        self.push_code = 0
        self.advance(52)
        self.tick()
        self.advance(52)
        self.tick()
        self.assertEqual(len(self.pushes), 2)
        self.assertEqual(self.names("BREACH"), ["boss"])


if __name__ == "__main__":
    unittest.main()

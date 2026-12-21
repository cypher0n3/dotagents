"""Fleet Budget: Notional Work Gate Changes, Cost Hints, and Event Log Rotation."""

from datetime import timedelta
import unittest

from fleet_budget_test_support import NOW, record_entry, base_policy, pool_entry, CHEAP
from test_agent_fleet_budget import FakeGate, task, start_lines
from agent_fleet_test_support import lib

gate = lib("notional_gate")
meter = lib("meter")


def record(kind, value=10, **extra):
    return record_entry(kind, value, **{"id": kind, "set_at": "2026-12-12T09:00:00Z", **extra})


class GateRecordsTests(unittest.TestCase):
    def fake(self, *records, **kwargs):
        fake = FakeGate(kwargs.pop("policy", base_policy()), **kwargs)
        fake.io.records = list(records)
        fake.io.fleet = "alpha"
        return fake

    def test_hold_precedes_grant_and_names_expiry(self):
        expiry = "2026-12-13T00:00:00Z"
        fake = self.fake(record("grant", until=expiry), record("hold", until=expiry))
        answer = fake.decide()
        self.assertFalse(answer.allowed)
        self.assertIn("hold", answer.reason)
        self.assertIn(expiry, answer.reason)
        self.assertEqual(fake.log, [])

    def test_standing_hold_and_disallowed_model_deny(self):
        answer = self.fake(record("hold")).decide()
        self.assertFalse(answer.allowed)
        self.assertIn("standing", answer.reason)
        policy = base_policy(pool_entry(allowed_models=[{"model": "big"}]))
        answer = self.fake(policy=policy).decide()
        self.assertFalse(answer.allowed)
        self.assertIn("allows only big", answer.reason)

    def test_scopes_expiry_and_supersession(self):
        for scope in ({"agent": "other"}, {"model": ["big"]}, {"effort": "high"}, {"fleet": "beta"}):
            with self.subTest(scope=scope):
                fake = self.fake(record("hold", scope=scope, until="2026-12-13T00:00:00Z"))
                self.assertTrue(fake.decide().allowed)
        self.assertTrue(self.fake(record("hold", until=meter.fmt(NOW))).decide().allowed)
        old = record("hold", until="2026-12-13T00:00:00Z")
        ended = record("hold", id="ended", until=meter.fmt(NOW), supersedes="hold")
        self.assertTrue(self.fake(old, ended).decide().allowed)

    def test_oldest_matching_grant_and_models(self):
        expiry = "2026-12-13T00:00:00Z"
        records = [record("grant", id="later", until=expiry, set_at=meter.fmt(NOW)),
                   record("grant", id="first", until=expiry, scope={"model": ["big"]})]
        fake = self.fake(*records, used=110)
        self.assertEqual(fake.decide(model="big").reason, "under grant first")
        self.assertTrue(any("GRANT-START pro first" in text for text in fake.log))

    def test_target_and_ceiling_change_mark_and_reset_eve(self):
        policy = base_policy(pool_entry(allowance={"cheap_models": CHEAP, "reset_eve_hours": 80}))
        self.assertTrue(self.fake(record("target", 120), policy=policy, used=60).decide().allowed)
        self.assertIn("over pace", self.fake(record("target", 120), record("ceiling", 100),
                                             policy=policy, used=60).decide().reason)
        late = meter.Reading(NOW, 105, NOW - timedelta(hours=119), NOW + timedelta(hours=1))
        self.assertTrue(self.fake(record("target", 125), policy=policy, reading=late).decide().allowed)
        self.assertFalse(self.fake(record("target", 119), policy=policy, reading=late).decide().allowed)

    def test_carried_grant_and_start_survive_rotation(self):
        history = start_lines("w2", NOW - timedelta(minutes=20), 10)
        history.append("s GRANT-START pro grant 2026-12-12T09:00:00Z used=10")
        fake = self.fake(record("grant", until="2026-12-13T00:00:00Z"), used=12,
                         log=[line + " carried-from log.bak" for line in history], tasks=[task()])
        self.assertTrue(fake.decide().allowed)
        self.assertFalse(any("GRANT-START" in text for text in fake.log[len(history):]))

    def test_hints_manual_scopes_then_median_and_missing(self):
        self.assertIsNone(self.fake().decide().cost_hint)
        hint = record("cost-hint", 3, scope={"model": ["small"]})
        other = record("cost-hint", 99, id="other", scope={"model": ["small"], "agent": "other"})
        self.assertEqual(self.fake(hint, other).decide().cost_hint, 3)
        history = [f"s BURN pro small low {value}" for value in range(12)]
        self.assertEqual(self.fake(log=history).decide().cost_hint, 6.5)

    def test_burn_logs_running_model_per_seat_per_hour(self):
        fake = self.fake(used=12, tasks=[task()], log=start_lines("w2", NOW - timedelta(minutes=20), 10))
        self.assertTrue(fake.decide(model="small").allowed)
        self.assertTrue(any(text.endswith("BURN pro small low 6") for text in fake.log), fake.log)
        self.assertEqual(fake.decide().cost_hint, 6)

    def test_grant_request_names_record_command(self):
        answer = self.fake(policy=base_policy(pool_entry(money=True))).decide()
        self.assertEqual(answer.grant_command,
                         "fleet-budget add grant pro <AMOUNT> --until <TIME> --quartermaster-call")


if __name__ == "__main__":
    unittest.main()

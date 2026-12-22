"""Fleet Budget, Pools in Policy: schema defaults and semantic validation."""

import unittest

from agent_fleet_test_support import lib
from fleet_budget_test_support import base_policy, pool_entry

policy = lib("policy")


class PolicyTests(unittest.TestCase):
    def test_captain_pool_references(self):
        for reference in ({"name": "pro"}, {"name": "pro", "fleet_override": {"reserve_percent": 30}}):
            self.assertEqual(policy.policy_errors(base_policy(reference)), [])
        for reference in ({"name": "pro", "unit": "amount"},
                          {"name": "pro", "allowance": {"cheap_models": [{"model": "small"}]}},
                          {"name": "pro", "fleet_override": {"reserve_percent": 101}},
                          {"name": "pro", "fleet_override": {"cheap_models": []}}):
            with self.subTest(reference=reference):
                self.assertTrue(policy.policy_errors(base_policy(reference)))

    def test_new_keys_and_defaults(self):
        pool = pool_entry(unit="amount", window_hours=1.5, meter={"command": ["meter"], "step": 0},
                          members=[{"name_pattern": "task-.*", "agent_kind": "pi"}],
                          coordinators=["Lead"], coordination_only=True)
        data = base_policy(pool, quiet_days=["2026-12-12"], restop_points=0.25)
        self.assertEqual(policy.policy_errors(data), [])
        defaults = base_policy()["budget"]
        self.assertEqual([defaults[key] for key in ("breach_margin_points", "jump_points", "restop_points",
                                                    "amount_alert_percents", "meter_down_reads")],
                         [1, 5, 0.5, [50, 90], 3])

    def test_semantic_member_and_name_errors(self):
        for entry in ({"members": [{}]}, {"members": [{"name_pattern": "["}]},
                      {"members": [{"agent_kind": "bad kind"}]}, {"coordinators": ["bad name"]}):
            with self.subTest(entry=entry):
                self.assertTrue(policy.policy_errors(base_policy(pool_entry(**entry))))

    def test_money_unit_and_dates(self):
        for unit in ("amount", "percent"):
            with self.subTest(unit=unit):
                self.assertEqual(policy.policy_errors(base_policy(pool_entry(money=True, unit=unit))), [])
        self.assertTrue(policy.policy_errors(base_policy(pool_entry(), quiet_days=["2026-02-30"])))

    def test_schema_bounds(self):
        for entry, keys in ((pool_entry(window_hours=0.5), {}), (pool_entry(unit="tokens"), {}),
                            (pool_entry(meter={"command": ["m"], "step": -1}), {}),
                            (pool_entry(), {"restop_points": -1}), (pool_entry(), {"jump_points": -1}),
                            (pool_entry(), {"breach_margin_points": -1}),
                            (pool_entry(), {"meter_down_reads": 0}), (pool_entry(), {"meter_down_reads": 1.5}),
                            (pool_entry(), {"amount_alert_percents": ["bad"]})):
            with self.subTest(entry=entry, keys=keys):
                self.assertTrue(policy.policy_errors(base_policy(entry, **keys)))

    def test_stop_mode_accepts_finish_or_hard_only(self):
        """R-FLEET-217: the policy check refuses any other stop_mode."""
        for mode in ("finish", "hard"):
            with self.subTest(mode=mode):
                self.assertEqual(policy.policy_errors(base_policy(pool_entry(stop_mode=mode))), [])
        self.assertTrue(policy.policy_errors(base_policy(pool_entry(stop_mode="soft"))))

    def test_urgent_push_optional_for_both_roles(self):
        data = base_policy()
        data["admiral"] = {"name": "boss", "inbox": "/i", "operator_inbox": "/o"}
        data["quartermaster"] = {"name": "coord", "inbox": "/c", "operator_inbox": "/o",
                                 "hygiene": {"branch_cap": 3, "worktree_cap": 3}}
        self.assertEqual(policy.policy_errors(data), [])
        for value in ([], ["notify", "urgent"]):
            for role in ("admiral", "quartermaster"):
                data[role]["urgent_push"] = value
            self.assertEqual(policy.policy_errors(data), [])
        data["quartermaster"]["urgent_push"] = "notify"
        self.assertTrue(policy.policy_errors(data))

    def test_calendar_dates_and_member_variants(self):
        for day in ("20261212", "yesterday", "2026-12-32"):
            self.assertTrue(policy.policy_errors(base_policy(quiet_days=[day])))
        for members in ([{"name_pattern": "task-.*"}], [{"agent_kind": "pi"}]):
            self.assertEqual(policy.policy_errors(base_policy(pool_entry(members=members))), [])

    def test_numeric_alert_thresholds_are_settable_from_the_policy_cli(self):
        values = policy.parse_value("budget.amount_alert_percents", "25, 75.5")
        self.assertEqual(policy.policy_errors(base_policy(amount_alert_percents=values)), [])
        self.assertEqual(values, [25, 75.5])

    def test_numeric_array_parsing_keeps_schema_validation(self):
        values = policy.parse_value("budget.amount_alert_percents", "25, bad")
        self.assertTrue(policy.policy_errors(base_policy(amount_alert_percents=values)))

    def test_string_arrays_keep_numeric_and_boolean_text(self):
        self.assertEqual(policy.parse_value("admiral.urgent_push", "25, false"), ["25", "false"])

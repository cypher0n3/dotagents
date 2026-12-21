#!/usr/bin/env python3
"""Fleet Budget: retired policy grant commands cannot change policy."""

import unittest

from fleet_budget_test_support import GrantCase


class RetiredGrantTests(GrantCase):
    def test_policy_grant_actions_are_retired(self):
        before = self.policy_path.read_bytes()
        for action in (("list",), ("add", "pro", "5", "--until", "1h"), ("remove", "old")):
            code, _, err = self.run_cli(*action)
            self.assertNotEqual(code, 0)
            self.assertIn("grant", err)
            self.assertEqual(before, self.policy_path.read_bytes())
        self.assertEqual(self.events(), [])


if __name__ == "__main__":
    unittest.main()

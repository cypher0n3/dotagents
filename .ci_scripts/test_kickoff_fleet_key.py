"""Kickoff finds the fleet from the work root's fleet key, as every other tool does (R-FLEET-218)."""

import unittest

import test_agent_fleet_kickoff as kickoff_tests


class KickoffFleetKeyTests(kickoff_tests.KickoffCase):
    def test_fleet_named_only_by_the_work_root_fleet_key_gives_policy_settings(self) -> None:
        agents = self.root / "agents"
        (agents / "_data" / "todos.yaml").rename(agents / "board.yaml")
        kickoff_tests.KickoffTests.fleet_policy(self, todos="agents/board.yaml")
        del self.env["FLEET_MONITOR_FLEET"]
        path = agents / "fleet-config.yaml"
        data = kickoff_tests.yamlio.yaml_lite.load(path)
        data["fleet"] = "alpha"
        path.write_text(kickoff_tests.yamlio.dump_yaml(data), encoding="utf-8")
        (agents / "boss" / "_inbox" / "read").mkdir(parents=True)
        (agents / "boss" / "_inbox" / ".gitignore").write_text("*\n", encoding="utf-8")
        code, out, err = self.kick([], cwd=agents / "boss")
        self.assertEqual(code, 0, err)
        self.assertEqual(self.parsed(out)["todos"]["source"], "agents/board.yaml")


if __name__ == "__main__":
    unittest.main()

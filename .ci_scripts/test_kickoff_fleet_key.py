"""Kickoff finds the fleet from the work root's fleet key, as every other tool does (R-FLEET-218)."""

import unittest
from pathlib import Path

import test_agent_fleet_kickoff as kickoff_tests
from agent_fleet_test_support import lib


class KickoffFleetKeyTests(kickoff_tests.KickoffCase):
    def name_fleet_by_key(self) -> Path:
        """Give the fleet a policy, name it only by the work root's fleet key, and return the captain's home."""
        agents = self.root / "agents"
        kickoff_tests.KickoffTests.fleet_policy(self)
        del self.env["FLEET_MONITOR_FLEET"]
        path = agents / "fleet-config.yaml"
        data = kickoff_tests.yamlio.yaml_lite.load(path)
        data["fleet"] = "alpha"
        path.write_text(kickoff_tests.yamlio.dump_yaml(data), encoding="utf-8")
        (agents / "boss" / "_inbox" / "read").mkdir(parents=True)
        (agents / "boss" / "_inbox" / ".gitignore").write_text("*\n", encoding="utf-8")
        return agents / "boss"

    def test_event_log_of_a_fleet_named_by_the_fleet_key_documents_exceptions(self) -> None:
        home = self.name_fleet_by_key()
        self.document_exception(home)
        code, out, err = self.kick([], cwd=home)
        self.assertEqual(code, 0, err)
        found = self.parsed(out)["evergreen"]["audit"]
        self.assertEqual([hit.get("id") for hit in found["documented_exceptions"]], ["x1"], found)

    def document_exception(self, home: Path) -> None:
        """Put a marked raw herdr call in home and its final exception event in alpha's event log."""
        (home / "notes.md").write_text("herdr agent prompt captain hi # fleet-send-exception: x1\n", encoding="utf-8")
        log = lib("paths").state_dir(self.env, Path(self.env["HOME"]), "alpha") / lib("eventlog").EVENT_LOG
        log.parent.mkdir(parents=True)
        lib("eventlog").append(log, 'fleet-send-exception: "x1"; target: "captain"; wrapper_error: "down"; '
                               'result: "delivered"', 1_700_000_000.0, lib("eventlog").limits(None))

    def test_invalid_policy_keeps_the_event_log_of_a_fleet_named_by_the_fleet_key(self) -> None:
        home = self.name_fleet_by_key()
        policy = Path(self.env["XDG_CONFIG_HOME"]) / "agent-fleet" / "fleets" / "alpha" / "policy.yaml"
        policy.write_text("captains: nope\n", encoding="utf-8")
        self.document_exception(home)
        code, out, err = self.kick(["--captain-name", "boss"], cwd=home)
        self.assertEqual(code, 1, err)
        self.assertIn("Error: fleet policy unusable", err)
        found = self.parsed(out)["evergreen"]["audit"]
        self.assertEqual([hit.get("id") for hit in found["documented_exceptions"]], ["x1"], found)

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

    def other_config(self) -> str:
        """Name alpha in the work root's file, give beta a policy whose captain is coder, and return beta's file."""
        self.name_fleet_by_key()
        fleets = Path(self.env["XDG_CONFIG_HOME"]) / "agent-fleet" / "fleets"
        text = (fleets / "alpha" / "policy.yaml").read_text(encoding="utf-8")
        self.assertIn("name: boss", text)
        (fleets / "beta").mkdir()
        (fleets / "beta" / "policy.yaml").write_text(text.replace("name: boss", "name: coder"), encoding="utf-8")
        path = self.base / "other" / "fleet-config.yaml"
        path.parent.mkdir()
        path.write_text("fleet: beta\nagents:\n  coder:\n    purpose: Works.\n    kind: pi\n", encoding="utf-8")
        return str(path)

    def test_config_flag_and_variable_name_the_fleet_of_that_file(self) -> None:
        other = self.other_config()
        self.assertNotIn("evergreen", self.parsed(self.kick([])[1]))
        code, out, err = self.kick(["--config", other])
        self.assertEqual((code, err), (0, ""))
        self.assertIn("evergreen", self.parsed(out))
        self.env["AGENT_FLEET_CONFIG"] = other
        code, out, err = self.kick([])
        self.assertEqual(code, 0, err)
        self.assertIn("evergreen", self.parsed(out))

    def test_fleet_flag_and_variable_win_over_the_config_file(self) -> None:
        other = self.other_config()
        code, out, err = self.kick(["--config", other, "--fleet", "alpha"])
        self.assertEqual(code, 0, err)
        self.assertNotIn("evergreen", self.parsed(out))
        self.env["FLEET_MONITOR_FLEET"] = "alpha"
        code, out, err = self.kick(["--config", other])
        self.assertEqual(code, 0, err)
        self.assertNotIn("evergreen", self.parsed(out))

    def test_config_flag_ignores_a_broken_work_root_configuration(self) -> None:
        other = self.other_config()
        (self.root / "agents" / "fleet-config.yaml").write_text("fleet: [\n", encoding="utf-8")
        code, out, err = self.kick(["--config", other])
        self.assertEqual((code, err), (0, ""))
        self.assertIn("evergreen", self.parsed(out))

    def test_an_invalid_fleet_name_is_reported_and_the_defaults_apply(self) -> None:
        code, out, err = self.kick(["--fleet", "Alpha"])
        self.assertEqual(code, 1)
        self.assertIn("Error: fleet name or configuration unusable, using the defaults: fleet 'Alpha' must match", err)
        self.assertEqual(self.parsed(out)["todos"]["source"], "agents/_data/todos.yaml")


if __name__ == "__main__":
    unittest.main()

#!/usr/bin/env python3
"""The setup check lists only the fleet's seats on a shared herdr server (spec: fleet-setup-check.md, Seat Scope)."""

from __future__ import annotations

import copy
import json
import tempfile
import unittest
from pathlib import Path

from agent_fleet_test_support import agent, agent_list_json, lib
import agent_fleet_setup_support as setup_support

policy = lib("policy")
yamlio = lib("yamlio")

# Two workspaces on one server: w1 is labelled demo, w2 belongs to another fleet.
SEATS = agent_list_json(agent("w1:1", "captain", "claude"), agent("w1:2", "pi-u1"),
                        agent("w2:1", "pi-u2"), agent("w2:2", "codex-u3", "codex"))
LABELS = json.dumps({"result": {"workspaces": [{"workspace_id": "w1", "label": "demo"},
                                               {"workspace_id": "w2", "label": "other"}]}})


def seat_items(document: dict) -> dict[str, str]:
    """Return the herdr seat items, id to detail."""
    return {entry["id"]: entry["detail"] for entry in document["items"]
            if entry["area"] == "herdr" and entry["id"].startswith("seat-")}


class SeatScopeTests(unittest.TestCase):
    def setUp(self) -> None:
        self.temporary = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        self.world = setup_support.World(Path(self.temporary.name))
        self.world.herdr.answers[("agent", "list")] = SEATS

    def write_policy(self, worker_workspace: str) -> None:
        data = copy.deepcopy(policy.DEFAULT_POLICY)
        captain = policy.new_captain("work_area", str(self.world.root), self.world.env)
        captain.update(workspace_id=worker_workspace, worker_workspace_id=worker_workspace)
        data["captains"] = [captain]
        store = policy.PolicyStore(Path(self.world.env["XDG_CONFIG_HOME"]) / "agent-fleet" / "fleets" / "demo")
        store.directory.mkdir(parents=True, exist_ok=True)
        store.policy_path.write_text(yamlio.dump_yaml(data), encoding="utf-8")

    def test_resolved_fleet_lists_only_its_workspace_and_counts_the_rest(self) -> None:
        self.world.herdr.answers[("workspace", "list")] = LABELS
        _code, document, _lines, _err = self.world.run("--fleet", "demo")
        seats = seat_items(document)
        self.assertEqual(list(seats), ["seat-pi-u1"])
        self.assertIn("fleet demo", seats["seat-pi-u1"])
        other = setup_support.item(document, "herdr", "other-workspaces")
        self.assertEqual(other["status"], "info")
        self.assertEqual(other["detail"], "2 seats in other workspaces (w2) are not this fleet's")
        self.assertNotIn("herdr/fleet-workspace", setup_support.findings(document))

    def test_captain_worker_workspace_joins_the_scope(self) -> None:
        self.world.herdr.answers[("workspace", "list")] = LABELS
        self.write_policy("w2")
        _code, document, _lines, _err = self.world.run("--fleet", "demo")
        self.assertEqual(sorted(seat_items(document)), ["seat-codex-u3", "seat-pi-u1", "seat-pi-u2"])
        self.assertFalse(any(entry["id"] == "other-workspaces" for entry in document["items"]))

    def test_captain_worker_workspace_alone_scopes_without_a_label(self) -> None:
        self.write_policy("w2")
        _code, document, _lines, _err = self.world.run("--fleet", "demo")
        self.assertEqual(sorted(seat_items(document)), ["seat-codex-u3", "seat-pi-u2"])
        other = setup_support.item(document, "herdr", "other-workspaces")
        self.assertIn("1 seats in other workspaces (w1)", other["detail"])

    def test_unresolved_workspace_asks_which_is_the_fleets(self) -> None:
        code, document, _lines, _err = self.world.run("--fleet", "demo")
        self.assertEqual(code, 3)
        seats = seat_items(document)
        self.assertEqual(list(seats), ["seat-pi-u1", "seat-codex-u3", "seat-pi-u2"])
        for detail in seats.values():
            self.assertIn("fleet unresolved", detail)
            self.assertNotIn("fleet demo", detail)
        question = setup_support.item(document, "herdr", "fleet-workspace")
        self.assertEqual(question["status"], "missing")
        self.assertIn("which workspace", question["step"]["question"].lower())
        options = list(question["step"]["options"].values())
        self.assertTrue(options[0].startswith("w1") and "pi-u1" in options[0], options)
        self.assertTrue(options[1].startswith("w2") and "codex-u3, pi-u2" in options[1], options)

    def test_no_unregistered_seats_asks_nothing(self) -> None:
        self.world.herdr.answers[("agent", "list")] = agent_list_json(agent("w1:1", "captain", "claude"))
        _code, document, _lines, _err = self.world.run("--fleet", "demo")
        self.assertFalse(any(entry["id"] in ("fleet-workspace", "other-workspaces") for entry in document["items"]))


if __name__ == "__main__":
    unittest.main()

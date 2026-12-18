"""A missing captain during the startup sweep is a skip, not a daemon crash (spec: exit 13)."""

from __future__ import annotations

import os
from pathlib import Path

from agent_fleet_test_support import NO_XDG_ENV, agent, lib, make_work_root
from test_agent_fleet_daemon import DaemonCase

policy_mod = lib("policy")

EXPIRED = "20200101T000000000000Z-wake.md"


class MissingSweepTests(DaemonCase):
    def plant_expired(self, inbox: Path) -> None:
        inbox.mkdir(parents=True, exist_ok=True)
        path = inbox / EXPIRED
        path.write_text("old", encoding="utf-8")
        os.utime(path, (self.world.clock - 7200, self.world.clock - 7200))

    def add_second_captain(self) -> Path:
        root = make_work_root(Path(self.tmp.name) / "beta", ("captain2",))
        captain = policy_mod.new_captain("work_area", str(root), NO_XDG_ENV, self.policy["captains"])
        self.policy["captains"].append(captain)
        self.write_policy()
        self.board([])
        (root / "agents" / "_data" / "todos.yaml").write_text("todos: []\n", encoding="utf-8")
        return Path(captain["inbox"])

    def drops(self, target: str | None = None) -> list[list[str]]:
        found = [call for call in self.world.calls if call[2:4] == ["pending", "drop"]]
        if target is None:
            return found
        return [call for call in found if "--target" in call and call[call.index("--target") + 1] == target]

    def test_the_only_captain_missing_at_startup_skips_with_backoff(self) -> None:
        """Fleet Monitor Daemon / exit 13: one missing captain does not crash-loop the daemon."""
        self.world.agents = [agent("w1:p2", "coder", status="idle")]
        self.world.missing_targets.add("captain")
        self.world.saved_messages["captain"] = "old"
        self.plant_expired(self.inbox)
        daemon = self.live_daemon()
        daemon.tick()
        daemon.tick()
        reasons = [entry["skip_reason"] for entry in self.decisions()]
        self.assertTrue(reasons[0].startswith("captain-missing:"), reasons)
        self.assertEqual(reasons[1], "captain-missing (backoff)")
        self.assertEqual(len(self.drops("captain")), 1)
        self.assertEqual(self.world.prompts(), [])
        self.assertEqual(self.world.saved_messages.get("captain"), "old")
        self.assertTrue((self.inbox / "read" / EXPIRED).is_file())

    def test_one_of_two_captains_missing_still_sweeps_the_other(self) -> None:
        other = self.add_second_captain()
        self.world.agents = [agent("w2:p1", "captain2", status="idle")]
        self.world.tails["w2:p1"] = "captain2 output\n"
        self.world.missing_targets.add("captain")
        self.world.saved_messages.update(captain="old", captain2="old")
        self.plant_expired(self.inbox)
        self.plant_expired(other)
        code, err = self.run_ticks()
        self.assertEqual((code, err), (0, ""))
        self.assertEqual([call[3] for call in self.world.prompts()], ["captain2"])
        self.assertEqual(self.world.stale_prompts, [])
        self.assertEqual(self.world.saved_messages, {"captain": "old"})
        self.assertTrue((self.inbox / "read" / EXPIRED).is_file())
        self.assertTrue((other / "read" / EXPIRED).is_file())
        self.assertTrue(self.decisions()[0]["skip_reason"].startswith("captain-missing:"))

    def test_a_returning_captain_is_swept_before_any_wake(self) -> None:
        """A saved message stays until the captain is found, and that sweep happens before a wake."""
        self.world.agents = [agent("w1:p2", "coder", status="idle")]
        self.world.missing_targets.add("captain")
        self.world.saved_messages["captain"] = "old"
        daemon = self.live_daemon()
        daemon.tick()
        self.assertEqual(self.world.saved_messages.get("captain"), "old")
        self.assertEqual(self.world.prompts(), [])
        self.policy["prompting"]["cooldown_seconds"] = 3600
        self.write_policy()
        daemon.state["captains"]["captain"]["last_wake"] = self.world.clock
        self.world.missing_targets.discard("captain")
        self.world.agents = [agent("w1:p1", "captain", status="idle"), agent("w1:p2", "coder", status="idle")]
        self.world.calls.clear()
        daemon.tick()
        self.assertNotIn("captain", self.world.saved_messages)
        self.assertEqual(self.world.prompts(), [])
        self.assertEqual(self.last()["skip_reason"], "cooldown")
        self.world.advance(3600)
        daemon.tick()
        self.assertEqual(self.world.stale_prompts, [])
        self.assertEqual([call[3] for call in self.world.prompts()], ["captain"])

    def hold_quiet(self, daemon) -> None:
        """Keep the next tick from waking, so only a pending-sweep retry can drop the saved message."""
        self.policy["prompting"]["cooldown_seconds"] = 3600
        self.write_policy()
        daemon.state["captains"]["captain"]["last_wake"] = self.world.clock
        self.world.missing_targets.discard("captain")
        self.world.calls.clear()

    def list_captain(self, workspace: str) -> None:
        pane = f"{workspace}:p1"
        self.world.agents = [agent(pane, "captain", status="idle"), agent(f"{workspace}:p2", "coder", status="idle")]
        self.world.tails[pane] = "captain output\n"

    def test_a_labeled_captain_returning_in_its_new_workspace_is_swept_without_a_wake(self) -> None:
        """A stale workspace_id does not hide a captain herdr lists under the label's current workspace."""
        self.policy["captains"][0]["workspace_label"] = "proj"
        self.policy["captains"][0]["workspace_id"] = "w1"
        self.write_policy()
        self.world.workspaces = [{"workspace_id": "w1", "label": "proj"}]
        self.world.agents = [agent("w1:p2", "coder", status="idle")]
        self.world.missing_targets.add("captain")
        self.world.saved_messages["captain"] = "old"
        daemon = self.live_daemon()
        daemon.tick()
        self.assertIn("captain", daemon.unswept)
        self.assertEqual(self.world.saved_messages.get("captain"), "old")
        self.hold_quiet(daemon)
        self.world.workspaces = [{"workspace_id": "w2", "label": "proj"}]
        self.list_captain("w2")
        daemon.tick()
        self.assertNotIn("captain", daemon.unswept)
        self.assertNotIn("captain", self.world.saved_messages)
        self.assertEqual(self.world.prompts(), [])
        self.assertEqual(self.last()["skip_reason"], "cooldown")

    def test_a_captain_without_a_label_is_swept_by_workspace_id(self) -> None:
        """With no label, a same-named agent in another workspace is not the captain; its workspace_id is."""
        self.assertNotIn("workspace_label", self.policy["captains"][0])
        self.world.missing_targets.add("captain")
        self.world.saved_messages["captain"] = "old"
        self.list_captain("w9")
        daemon = self.live_daemon()
        daemon.tick()
        self.assertIn("captain", daemon.unswept)
        self.hold_quiet(daemon)
        self.list_captain("w9")
        daemon.tick()
        self.assertIn("captain", daemon.unswept)
        self.assertEqual(self.world.saved_messages.get("captain"), "old")
        self.assertEqual(self.world.prompts(), [])
        self.list_captain("w1")
        daemon.tick()
        self.assertNotIn("captain", daemon.unswept)
        self.assertNotIn("captain", self.world.saved_messages)
        self.assertEqual(self.world.prompts(), [])
        self.assertEqual(self.last()["skip_reason"], "cooldown")

    def test_an_unreadable_workspace_list_leaves_the_captain_unswept(self) -> None:
        """A workspace list that cannot be read does not treat a stale workspace_id as the captain returning."""
        self.policy["captains"][0]["workspace_label"] = "proj"
        self.write_policy()
        self.world.workspaces = [{"workspace_id": "w1", "label": "proj"}]
        self.world.agents = [agent("w1:p2", "coder", status="idle")]
        self.world.missing_targets.add("captain")
        self.world.saved_messages["captain"] = "old"
        daemon = self.live_daemon()
        daemon.tick()
        self.assertIn("captain", daemon.unswept)
        self.world.missing_targets.discard("captain")
        self.world.workspaces = None
        self.list_captain("w1")
        daemon.tick()
        self.assertIn("captain", daemon.unswept)
        self.assertEqual(self.world.saved_messages.get("captain"), "old")
        self.assertEqual(self.world.prompts(), [])

    def test_a_listed_captain_missing_at_pending_drop_skips_and_backs_off(self) -> None:
        """The captain is listed, then pending drop exits 13 before any prompt; the next tick backs off."""
        self.world.missing_targets.add("captain")
        self.world.saved_messages["captain"] = "old"
        daemon = self.live_daemon()
        daemon.tick()
        self.assertEqual(self.world.prompts(), [])
        self.assertEqual(self.last()["skip_reason"], "send-captain-missing: exit 13: Target not found")
        self.assertEqual(self.world.saved_messages.get("captain"), "old")
        daemon.tick()
        self.assertEqual(self.last()["skip_reason"], "send-captain-missing (backoff)")
        self.assertEqual(self.world.prompts(), [])

    def test_herdr_recovery_sweeps_while_a_captain_is_still_missing(self) -> None:
        other = self.add_second_captain()
        self.world.agents = [agent("w2:p1", "captain2", status="idle")]
        self.world.tails["w2:p1"] = "captain2 output\n"
        self.world.missing_targets.add("captain")
        self.world.saved_messages.update(captain="old", captain2="old")
        self.world.herdr_down = True
        self.plant_expired(other)
        daemon = self.live_daemon()
        daemon.tick()
        self.assertEqual(self.drops(), [])
        self.world.herdr_down = False
        daemon.tick()
        self.assertEqual([call[3] for call in self.world.prompts()], ["captain2"])
        self.assertEqual(self.world.saved_messages, {"captain": "old"})
        self.assertTrue((other / "read" / EXPIRED).is_file())
        self.assertTrue(self.decisions()[-1]["skip_reason"].startswith("captain-missing:"))

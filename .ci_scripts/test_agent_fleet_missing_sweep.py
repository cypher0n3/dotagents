"""A missing lead during the startup sweep is a skip, not a daemon crash (spec: exit 13)."""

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

    def add_second_lead(self) -> Path:
        root = make_work_root(Path(self.tmp.name) / "beta", ("lead2",))
        lead = policy_mod.new_lead("work_area", str(root), NO_XDG_ENV, self.policy["leads"])
        self.policy["leads"].append(lead)
        self.write_policy()
        self.board([])
        (root / "agent_files" / "_todos" / "todos.yaml").write_text("todos: []\n", encoding="utf-8")
        return Path(lead["inbox"])

    def drops(self, target: str | None = None) -> list[list[str]]:
        found = [call for call in self.world.calls if call[2:4] == ["pending", "drop"]]
        if target is None:
            return found
        return [call for call in found if "--target" in call and call[call.index("--target") + 1] == target]

    def test_the_only_lead_missing_at_startup_skips_with_backoff(self) -> None:
        """Fleet Monitor Daemon / exit 13: one missing lead does not crash-loop the daemon."""
        self.world.agents = [agent("w1:p2", "coder", status="idle")]
        self.world.missing_targets.add("lead")
        self.world.saved_messages["lead"] = "old"
        self.plant_expired(self.inbox)
        daemon = self.live_daemon()
        daemon.tick()
        daemon.tick()
        reasons = [entry["skip_reason"] for entry in self.decisions()]
        self.assertTrue(reasons[0].startswith("lead-missing:"), reasons)
        self.assertEqual(reasons[1], "lead-missing (backoff)")
        self.assertEqual(len(self.drops("lead")), 1)
        self.assertEqual(self.world.prompts(), [])
        self.assertEqual(self.world.saved_messages.get("lead"), "old")
        self.assertTrue((self.inbox / "read" / EXPIRED).is_file())

    def test_one_of_two_leads_missing_still_sweeps_the_other(self) -> None:
        other = self.add_second_lead()
        self.world.agents = [agent("w2:p1", "lead2", status="idle")]
        self.world.tails["w2:p1"] = "lead2 output\n"
        self.world.missing_targets.add("lead")
        self.world.saved_messages.update(lead="old", lead2="old")
        self.plant_expired(self.inbox)
        self.plant_expired(other)
        code, err = self.run_ticks()
        self.assertEqual((code, err), (0, ""))
        self.assertEqual([call[3] for call in self.world.prompts()], ["lead2"])
        self.assertEqual(self.world.stale_prompts, [])
        self.assertEqual(self.world.saved_messages, {"lead": "old"})
        self.assertTrue((self.inbox / "read" / EXPIRED).is_file())
        self.assertTrue((other / "read" / EXPIRED).is_file())
        self.assertTrue(self.decisions()[0]["skip_reason"].startswith("lead-missing:"))

    def test_a_returning_lead_is_swept_before_any_wake(self) -> None:
        """A saved message stays until the lead is found, and that sweep happens before a wake."""
        self.world.agents = [agent("w1:p2", "coder", status="idle")]
        self.world.missing_targets.add("lead")
        self.world.saved_messages["lead"] = "old"
        daemon = self.live_daemon()
        daemon.tick()
        self.assertEqual(self.world.saved_messages.get("lead"), "old")
        self.assertEqual(self.world.prompts(), [])
        self.policy["prompting"]["cooldown_seconds"] = 3600
        self.write_policy()
        daemon.state["leads"]["lead"]["last_wake"] = self.world.clock
        self.world.missing_targets.discard("lead")
        self.world.agents = [agent("w1:p1", "lead", status="idle"), agent("w1:p2", "coder", status="idle")]
        self.world.calls.clear()
        daemon.tick()
        self.assertNotIn("lead", self.world.saved_messages)
        self.assertEqual(self.world.prompts(), [])
        self.assertEqual(self.last()["skip_reason"], "cooldown")
        self.world.advance(3600)
        daemon.tick()
        self.assertEqual(self.world.stale_prompts, [])
        self.assertEqual([call[3] for call in self.world.prompts()], ["lead"])

    def hold_quiet(self, daemon) -> None:
        """Keep the next tick from waking, so only a pending-sweep retry can drop the saved message."""
        self.policy["prompting"]["cooldown_seconds"] = 3600
        self.write_policy()
        daemon.state["leads"]["lead"]["last_wake"] = self.world.clock
        self.world.missing_targets.discard("lead")
        self.world.calls.clear()

    def list_lead(self, workspace: str) -> None:
        pane = f"{workspace}:p1"
        self.world.agents = [agent(pane, "lead", status="idle"), agent(f"{workspace}:p2", "coder", status="idle")]
        self.world.tails[pane] = "lead output\n"

    def test_a_labeled_lead_returning_in_its_new_workspace_is_swept_without_a_wake(self) -> None:
        """A stale workspace_id does not hide a lead herdr lists under the label's current workspace."""
        self.policy["leads"][0]["workspace_label"] = "proj"
        self.policy["leads"][0]["workspace_id"] = "w1"
        self.write_policy()
        self.world.workspaces = [{"workspace_id": "w1", "label": "proj"}]
        self.world.agents = [agent("w1:p2", "coder", status="idle")]
        self.world.missing_targets.add("lead")
        self.world.saved_messages["lead"] = "old"
        daemon = self.live_daemon()
        daemon.tick()
        self.assertIn("lead", daemon.unswept)
        self.assertEqual(self.world.saved_messages.get("lead"), "old")
        self.hold_quiet(daemon)
        self.world.workspaces = [{"workspace_id": "w2", "label": "proj"}]
        self.list_lead("w2")
        daemon.tick()
        self.assertNotIn("lead", daemon.unswept)
        self.assertNotIn("lead", self.world.saved_messages)
        self.assertEqual(self.world.prompts(), [])
        self.assertEqual(self.last()["skip_reason"], "cooldown")

    def test_a_lead_without_a_label_is_swept_by_workspace_id(self) -> None:
        """With no label, a same-named agent in another workspace is not the lead; its workspace_id is."""
        self.assertNotIn("workspace_label", self.policy["leads"][0])
        self.world.missing_targets.add("lead")
        self.world.saved_messages["lead"] = "old"
        self.list_lead("w9")
        daemon = self.live_daemon()
        daemon.tick()
        self.assertIn("lead", daemon.unswept)
        self.hold_quiet(daemon)
        self.list_lead("w9")
        daemon.tick()
        self.assertIn("lead", daemon.unswept)
        self.assertEqual(self.world.saved_messages.get("lead"), "old")
        self.assertEqual(self.world.prompts(), [])
        self.list_lead("w1")
        daemon.tick()
        self.assertNotIn("lead", daemon.unswept)
        self.assertNotIn("lead", self.world.saved_messages)
        self.assertEqual(self.world.prompts(), [])
        self.assertEqual(self.last()["skip_reason"], "cooldown")

    def test_an_unreadable_workspace_list_leaves_the_lead_unswept(self) -> None:
        """A workspace list that cannot be read does not treat a stale workspace_id as the lead returning."""
        self.policy["leads"][0]["workspace_label"] = "proj"
        self.write_policy()
        self.world.workspaces = [{"workspace_id": "w1", "label": "proj"}]
        self.world.agents = [agent("w1:p2", "coder", status="idle")]
        self.world.missing_targets.add("lead")
        self.world.saved_messages["lead"] = "old"
        daemon = self.live_daemon()
        daemon.tick()
        self.assertIn("lead", daemon.unswept)
        self.world.missing_targets.discard("lead")
        self.world.workspaces = None
        self.list_lead("w1")
        daemon.tick()
        self.assertIn("lead", daemon.unswept)
        self.assertEqual(self.world.saved_messages.get("lead"), "old")
        self.assertEqual(self.world.prompts(), [])

    def test_a_listed_lead_missing_at_pending_drop_skips_and_backs_off(self) -> None:
        """The lead is listed, then pending drop exits 13 before any prompt; the next tick backs off."""
        self.world.missing_targets.add("lead")
        self.world.saved_messages["lead"] = "old"
        daemon = self.live_daemon()
        daemon.tick()
        self.assertEqual(self.world.prompts(), [])
        self.assertEqual(self.last()["skip_reason"], "send-lead-missing: exit 13: Target not found")
        self.assertEqual(self.world.saved_messages.get("lead"), "old")
        daemon.tick()
        self.assertEqual(self.last()["skip_reason"], "send-lead-missing (backoff)")
        self.assertEqual(self.world.prompts(), [])

    def test_herdr_recovery_sweeps_while_a_lead_is_still_missing(self) -> None:
        other = self.add_second_lead()
        self.world.agents = [agent("w2:p1", "lead2", status="idle")]
        self.world.tails["w2:p1"] = "lead2 output\n"
        self.world.missing_targets.add("lead")
        self.world.saved_messages.update(lead="old", lead2="old")
        self.world.herdr_down = True
        self.plant_expired(other)
        daemon = self.live_daemon()
        daemon.tick()
        self.assertEqual(self.drops(), [])
        self.world.herdr_down = False
        daemon.tick()
        self.assertEqual([call[3] for call in self.world.prompts()], ["lead2"])
        self.assertEqual(self.world.saved_messages, {"lead": "old"})
        self.assertTrue((other / "read" / EXPIRED).is_file())
        self.assertTrue(self.decisions()[-1]["skip_reason"].startswith("lead-missing:"))

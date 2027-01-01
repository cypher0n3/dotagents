"""Fleet Budget: member matching, cross-fleet leads, scoped rules, and hang watch attribution."""

import json
import unittest

from agent_fleet_test_support import lib
from fleet_budget_test_support import WatchCase, base_policy, yamlio


class RecipientTests(WatchCase):
    def foreign_fleet(self):
        policy = base_policy()
        policy["captains"][0].update(work_area=str(self.home / "beta-work"),
                                     name="other-lead", worker_workspace_id="w2", workspace_id="w2",
                                     quartermaster="boss", quartermaster_inbox=str(self.home / "q"))
        path = self.policy_path.parent.parent / "beta" / "policy.yaml"
        path.parent.mkdir()
        path.write_text(yamlio.dump_yaml(policy))
        self.rows.extend([{"name": "other-lead", "pane_id": "w2:p1", "agent": "codex", "agent_status": "working"},
                          {"name": "other-worker", "pane_id": "w2:p2", "agent": "codex", "agent_status": "working"}])
        return path

    def test_foreign_leads_are_not_members_and_members_get_their_captains(self):
        self.foreign_fleet()
        self.tick()
        self.advance(50)
        self.tick()
        self.assertCountEqual(self.names(), ["worker", "other-worker", "captain", "other-lead", "coord", "boss"])

    def label_only_audience(self, workspaces):
        """Read the audience with the captain's workers in w5, which it lists only by label."""
        self.change_policy(lambda data: data["captains"][0].update(
            worker_workspace_id=["w9"], worker_workspace_label=["Crew"]))
        self.rows[0]["workspace_id"] = "w5"
        self.rows[0]["pane_id"] = "w5:p1"

        def run(argv):
            if argv[:2] == ["workspace", "list"]:
                return workspaces()
            return json.dumps({"result": {"agents": self.rows}})

        policy = lib("policy").PolicyStore(self.policy_path.parent).load_valid()
        return lib("budget_watch_recipients").read(policy, self.env, self.home, lib("herdr").Herdr(run))

    def test_a_label_only_worker_workspace_attributes_its_members_to_the_captain(self):
        audience = self.label_only_audience(lambda: json.dumps({"result": {"workspaces": [
            {"workspace_id": "w5", "label": "crew"}]}}))
        self.assertEqual(audience.captains["worker"], ["captain"])
        self.assertEqual(audience.notes, [])

    def test_an_unreadable_workspace_list_is_noted_and_attributes_no_label_only_member(self):
        def down():
            raise lib("herdr").HerdrUnavailable("no workspace list")

        audience = self.label_only_audience(down)
        self.assertNotIn("worker", audience.captains)
        self.assertEqual(len(audience.notes), 1)
        self.assertIn("herdr workspace list unreadable", audience.notes[0])

    def test_name_and_kind_in_one_rule_both_must_match(self):
        self.change_policy(lambda data: data["budget"]["pools"][0].update(
            members=[{"name_pattern": "worker", "agent_kind": "pi"}, {"name_pattern": "other-.*"}]))
        self.tick()
        self.advance(50)
        self.tick()
        self.assertCountEqual(self.names(), ["coord", "boss"])

    def test_hang_watch_names_attribute_members_outside_worker_workspace(self):
        self.rows[0]["workspace_id"] = "w8"
        path = self.policy_path.parent / "hang_watch.yaml"
        path.write_text("captain:\n  - worker\n")
        self.tick()
        self.advance(50)
        self.tick()
        self.assertIn("captain", self.names())

    def test_configured_kind_state_field_and_delivery_profile_are_used(self):
        work = self.home / "work"
        (work / "agents").mkdir(parents=True)
        (work / "agents" / "fleet-config.yaml").write_text(
            "agents: {}\nkinds:\n  codex:\n    state_field: progress\n    delivery:\n"
            "      mode: run\n      tui: custom\n")
        self.change_policy(lambda data: data["captains"][0].update(work_area=str(work)))
        self.rows[0].update(agent_status="idle", progress="working")
        self.tick()
        self.advance(50)
        self.tick()
        self.assertIn("worker", self.names())
        sent = next(argv for argv in self.send_argv if "worker" in argv)
        self.assertEqual(sent[-2:], ["--tui", "custom"])

    def test_scoped_day_line_only_stops_that_fleets_members(self):
        self.foreign_fleet()
        self.assertEqual(self.command("add", "day-target", "pro", "45", "--scope-fleet", "beta")[0], 0)
        self.tick()
        self.advance(45)
        self.tick()
        self.assertCountEqual(self.names(), ["other-worker", "other-lead", "coord", "boss"])
        self.advance(50)
        self.tick()
        self.assertEqual(self.names().count("other-worker"), 1)
        self.assertEqual(self.names().count("worker"), 1)


if __name__ == "__main__":
    unittest.main()

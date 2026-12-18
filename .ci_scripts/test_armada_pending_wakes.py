#!/usr/bin/env python3
"""Pending wake IDs belong to an operational role and actor, including an admiral covering all three roles."""

from __future__ import annotations

import unittest
from pathlib import Path

from agent_fleet_test_support import agent, lib, make_work_root
from test_agent_fleet_noidle import QuartermasterCase
from test_agent_fleet_daemon import PENDING_TASK

sender = lib("sender")
yamlio = lib("yamlio")


class ArmadaPendingWakeTests(QuartermasterCase):
    """Use the live daemon and its saved state with ambiguous transport results."""

    def setUp(self) -> None:
        super().setUp()
        self.policy["admiral"] = {
            **self.policy["captains"][0], "name": "strategy", "inbox": str(self.root / "strategy_inbox"),
            "operator_inbox": str(self.operator_inbox), "urgent_push": []}
        self.policy["captains"] = []
        del self.policy["quartermaster"]
        self.policy["schedule"]["duties"].append({"name": "status-note", "every_minutes": 600,
                                                  "result_file": "status.yaml", "max_age_minutes": 9000})
        self.policy["gates"]["min_other_agents_working"] = 1
        self.world.agents[0]["name"] = "strategy"
        self.write_policy()

    def ambiguous(self) -> None:
        self.world.send_results = [(sender.TIMEOUT_EXIT, {})] * 3

    def sent_ids(self) -> dict[tuple[str, ...], list[str]]:
        by_reason: dict[tuple[str, ...], list[str]] = {}
        for prompt in self.world.prompts():
            if prompt[3] != "strategy":
                continue
            lines = self.world.prompt_text(prompt).splitlines()
            wake_id = next((line.removeprefix("Wake id: ") for line in lines if line.startswith("Wake id: ")), None)
            if wake_id:
                reasons = next(line.removeprefix("WAKE: ") for line in lines if line.startswith("WAKE: "))
                by_reason.setdefault(tuple(reasons.split(", ")), []).append(wake_id)
        return by_reason

    def test_simultaneous_role_retries_reuse_only_their_own_wake_ids(self) -> None:
        self.ambiguous()
        self.tick()
        initial = self.sent_ids()
        self.assertEqual(len(initial), 3)
        self.assertEqual(len({ids[0] for ids in initial.values()}), 3)
        self.tick(5)
        retried = self.sent_ids()
        self.assertEqual({reason: ids[1] for reason, ids in retried.items()},
                         {reason: ids[0] for reason, ids in initial.items()})
        self.assertEqual(self.daemon.state["unresolved_wakes"], [])
        self.assertEqual(self.daemon.state["pending_wake"], {})
        for role in ("quartermaster", "admiral"):
            self.assertEqual(self.daemon.state[role]["pending_wake"], {})
        log = (self.state / "event_log.yaml").read_text(encoding="utf-8")
        for ids in initial.values():
            self.assertEqual(log.count(f"REVIEW-RETRY strategy {ids[0]}"), 1)

    def test_restart_recovers_every_role_pending_id_and_first_attempt(self) -> None:
        self.ambiguous()
        self.tick()
        initial = self.sent_ids()
        original = yamlio.load_mapping(self.state / "state.yaml")
        original.pop("unresolved_wakes")
        (self.state / "state.yaml").write_text(yamlio.dump_yaml(original), encoding="utf-8")
        self.daemon = self.live_daemon()
        expected = {ids[0] for ids in initial.values()}
        self.assertEqual(set(self.daemon.state["unresolved_wakes"]), expected)
        self.ambiguous()
        self.tick(5)
        retried = self.sent_ids()
        self.assertEqual({reason: ids[1] for reason, ids in retried.items()},
                         {reason: ids[0] for reason, ids in initial.items()})
        for role in ("quartermaster", "admiral"):
            before = original[role]["pending_wake"]["strategy"]
            after = self.daemon.state[role]["pending_wake"]["strategy"]
            self.assertEqual(after["first_attempt"], before["first_attempt"])
        self.tick(5)
        self.assertEqual(self.daemon.state["unresolved_wakes"], [])

    def test_returning_role_holder_keeps_its_own_reason_metadata(self) -> None:
        self.ambiguous()
        self.tick()
        expected = self.sent_ids()[("duty:hygiene-count",)][0]
        self.policy["quartermaster"] = {
            "name": "stores", "inbox": str(self.root / "stores_inbox"),
            "operator_inbox": str(self.operator_inbox), "urgent_push": [],
            "hygiene": {"branch_cap": 20, "worktree_cap": 20}}
        self.policy["schedule"]["duties"].append({"name": "backend-count", "every_minutes": 600,
                                                  "result_file": "backend.yaml", "max_age_minutes": 9000})
        self.world.agents.append(agent("w0:p2", "stores"))
        self.world.tails["w0:p2"] = "resource output"
        self.write_policy()
        self.world.send_results = [(0, {}), (sender.TIMEOUT_EXIT, {}), (0, {})]
        self.tick(5)
        stores = self.daemon.state["quartermaster"]["pending_wake"]["stores"]
        self.assertEqual(stores["reasons"], ["duty:hygiene-count", "duty:backend-count"])
        del self.policy["quartermaster"]
        self.policy["schedule"]["duties"].pop()
        self.write_policy()
        self.tick(5)
        self.assertEqual(self.sent_ids()[("duty:hygiene-count",)][-1], expected)
        self.assertNotIn(expected, self.daemon.state["unresolved_wakes"])
        self.assertIn(stores["id"], self.daemon.state["unresolved_wakes"])
        self.assertEqual(self.daemon.state["quartermaster"]["pending_wake"]["stores"], stores)

    def test_captain_work_root_change_discards_only_its_pending_retry(self) -> None:
        self.ambiguous()
        self.tick()
        initial = self.sent_ids()
        captain_reasons = next(reason for reason in initial if reason[0] == "backlog-review")
        old_captain_id = initial[captain_reasons][0]
        other = make_work_root(Path(self.tmp.name) / "other", agents=("strategy", "coder"))
        self.policy["admiral"]["work_area"] = str(other)
        self.policy["admiral"]["inbox"] = str(other / "agents" / "strategy" / "_inbox")
        self.write_policy()
        self.tick(5)
        after = self.sent_ids()
        self.assertNotEqual(after[captain_reasons][-1], old_captain_id)
        for reason in (("duty:hygiene-count",), ("duty:status-note",)):
            self.assertEqual(after[reason][-1], initial[reason][0])
        self.assertEqual(self.daemon.state["unresolved_wakes"], [old_captain_id])

    def legacy_state(self, role: str, *, ambiguous: bool = False) -> str:
        wake_id = "20270115T080000000000Z-0123456789ab"
        record = {"id": wake_id, "ambiguous": True, "first_attempt": "2027-01-15T08:00:00Z",
                  "delivery_form": "inline"}
        state = {"pending_wake": {"strategy": record}, "captains": {
            "strategy": {"work_area": str(self.root), "clock": {"duty": self.world.now()}}}}
        reasons = {"captain": ["backlog-review"], "quartermaster": ["duty:hygiene-count"],
                   "admiral": ["duty:status-note"]}[role]
        target = state["captains"]["strategy"] if role == "captain" else state.setdefault(role, {})
        target["pending_reasons"] = reasons
        if ambiguous:
            state["captains"]["strategy"]["pending_reasons"] = ["backlog-review"]
        self.state.mkdir(parents=True, exist_ok=True)
        (self.state / "state.yaml").write_text(yamlio.dump_yaml(state), encoding="utf-8")
        return wake_id

    def test_unambiguous_legacy_resource_wake_migrates_with_its_reasons(self) -> None:
        wake_id = self.legacy_state("quartermaster")
        self.daemon = self.live_daemon()
        pending = self.daemon.state["quartermaster"]["pending_wake"]["strategy"]
        self.assertEqual((pending["id"], pending["reasons"]), (wake_id, ["duty:hygiene-count"]))
        self.assertNotIn("strategy", self.daemon.state["pending_wake"])
        self.tick()
        self.assertEqual(self.sent_ids()[("duty:hygiene-count",)][-1], wake_id)
        self.assertNotIn(wake_id, self.daemon.state["unresolved_wakes"])

    def test_unambiguous_legacy_strategic_wake_migrates_to_the_admiral(self) -> None:
        wake_id = self.legacy_state("admiral")
        self.daemon = self.live_daemon()
        self.assertEqual(self.daemon.state["admiral"]["pending_wake"]["strategy"]["id"], wake_id)
        self.tick()
        self.assertEqual(self.sent_ids()[("duty:status-note",)][-1], wake_id)
        self.assertNotIn(wake_id, self.daemon.state["unresolved_wakes"])

    def test_unambiguous_legacy_captain_wake_keeps_its_original_id(self) -> None:
        wake_id = self.legacy_state("captain")
        self.daemon = self.live_daemon()
        self.assertEqual(self.daemon.state["pending_wake"]["strategy"]["id"], wake_id)
        self.tick()
        self.assertEqual(self.sent_ids()[("backlog-review",)][-1], wake_id)
        self.assertNotIn(wake_id, self.daemon.state["unresolved_wakes"])

    def test_ambiguous_legacy_role_is_preserved_without_guessing_a_retry(self) -> None:
        wake_id = self.legacy_state("quartermaster", ambiguous=True)
        self.daemon = self.live_daemon()
        self.assertEqual(self.daemon.state["legacy_pending_wake"][wake_id]["actor"], "strategy")
        self.assertIn(wake_id, self.daemon.state["unresolved_wakes"])
        self.assertNotIn("strategy", self.daemon.state["pending_wake"])
        self.tick()
        self.assertNotIn(wake_id, {value for ids in self.sent_ids().values() for value in ids})
        self.assertIn(wake_id, self.daemon.state["unresolved_wakes"])

    def test_acknowledged_legacy_metadata_does_not_revive_on_restart(self) -> None:
        wake_id = self.legacy_state("quartermaster", ambiguous=True)
        self.daemon = self.live_daemon()
        self.tick()
        eventlog = lib("eventlog")
        eventlog.append(self.state / "event_log.yaml", f"ACK strategy wake={wake_id}",
                        self.world.now(), eventlog.Limits())
        self.board([PENDING_TASK])
        self.tick(305)
        self.assertNotIn(wake_id, self.daemon.state["unresolved_wakes"])
        self.assertIn(wake_id, self.daemon.state["legacy_pending_wake"])
        (self.state / "event_log.yaml").unlink()
        self.daemon = self.live_daemon()
        self.assertNotIn(wake_id, self.daemon.state["unresolved_wakes"])


if __name__ == "__main__":
    unittest.main()

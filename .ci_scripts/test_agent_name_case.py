"""Case-insensitive agent and lane names at fleet entry points (R-PEER-012)."""

import io
import os
import subprocess
import sys
import unittest
from types import SimpleNamespace
from unittest import mock

from agent_fleet_test_support import NEEDS_CASE_SENSITIVE, lib
from herdr_test_support import FakeHerdr, HerdrSendTestCase
from fleet_config_test_support import ReaderCase
from test_todos_lane_claims import TODOS
from yaml_lite_test_support import import_lib

fleet_config = import_lib("fleet_config")


class AgentNameCaseTests(ReaderCase):
    def setUp(self):
        super().setUp()
        self.peer = self.work / "agents" / "+BuIlDeRs" / "jUnIpEr"
        self.peer.mkdir(parents=True)
        self.captain = self.work / "agents" / "Captain"
        self.captain.mkdir()
        self.write(self.work / "agents" / "fleet-config.yaml",
                   "agents:\n  Juniper:\n    purpose: Builds.\n    kind: codex\n"
                   "    lane: BUILDERS\n    captain: CAPTAIN\n"
                   "  Captain:\n    purpose: Dispatches.\n    kind: codex\n")

    def entry(self, *argv):
        module = lib("fleet_agents")
        out, err = io.StringIO(), io.StringIO()
        edges = module.Io(self.env, self.work, self.base / "home", lambda: 0, out, err)
        code = module.main(["entry", *argv, "--fleet", "demo"], edges)
        return code, out.getvalue(), err.getvalue()

    def test_map_lookup_uses_configured_spelling_in_any_case(self):
        code, out, err = self.entry("show", "JUNIPER")
        self.assertEqual(code, 0, err)
        self.assertIn("Juniper:", out)

    def test_folder_matching_ignores_agent_and_lane_case(self):
        config = self.load(self.peer)
        self.assertEqual(config.home("JUNIPER"), self.peer)
        self.assertEqual(config.message_agent("jUnIpEr"), "Juniper")
        self.assertEqual(config.lane_problems(), [])

    def test_duplicate_map_names_name_both_spellings(self):
        path = self.work / "agents" / "fleet-config.yaml"
        path.write_text(path.read_text() + "  JUNIPER:\n    purpose: Builds.\n    kind: codex\n")
        with self.assertRaisesRegex(fleet_config.FleetConfigError, "Juniper.*JUNIPER"):
            self.load()

    @NEEDS_CASE_SENSITIVE
    def test_duplicate_folder_names_name_both_spellings(self):
        other = self.peer.parent / "JUNIPER"
        other.mkdir()
        with self.assertRaises(fleet_config.FleetConfigError) as caught:
            self.load()
        self.assertIn("jUnIpEr", str(caught.exception))
        self.assertIn("JUNIPER", str(caught.exception))

    def test_message_address_matches_herdr_name_ignoring_case(self):
        checks = import_lib("herdr_lib.checks")
        runner = mock.Mock()
        runner.run.return_value = {"result": {"agents": [
            {"pane_id": "w1:p1", "name": "jUNIPER", "agent": "codex"}]}}
        with (mock.patch.dict(os.environ, self.env, clear=True),
              mock.patch.object(checks.Path, "cwd", return_value=self.work)):
            self.assertEqual(checks.resolve_target(runner, "JUNIPER", None, None),
                             ("w1:p1", "jUNIPER", "codex"))

    def test_duplicate_herdr_names_are_rejected_with_both_spellings(self):
        checks = import_lib("herdr_lib.checks")
        runner = mock.Mock()
        runner.run.return_value = {"result": {"agents": [
            {"pane_id": f"w1:p{index}", "name": name, "agent": "codex"}
            for index, name in enumerate(("Juniper", "JUNIPER"), 1)]}}
        with (mock.patch.dict(os.environ, self.env, clear=True),
              mock.patch.object(checks.Path, "cwd", return_value=self.work)):
            with self.assertRaises(checks.SendError) as caught:
                checks.resolve_target(runner, "JUNIPER", None, None)
        self.assertIn("Juniper", str(caught.exception))
        self.assertIn("JUNIPER", str(caught.exception))

    def test_lane_address_error_lists_peers_regardless_of_lane_case(self):
        code, _, err = self.entry("show", "bUiLdErS")
        self.assertEqual(code, 1)
        self.assertIn("lane", err)
        self.assertIn("Juniper", err)

    def test_setup_folds_lane_names_and_dispatchers(self):
        oak = self.peer.parent / "Oak"
        oak.mkdir()
        path = self.work / "agents" / "fleet-config.yaml"
        path.write_text(path.read_text() + "  Oak:\n    purpose: Builds.\n    kind: codex\n    captain: Captain\n")
        config = self.load()
        layout = lib("setup_layout").layout_for(self.work, config)
        self.assertEqual(set(layout.lanes), {"builders"})
        report = lib("setup_report").Report()
        lib("setup_files").check_homes(layout, SimpleNamespace(agents=config.entries), report)
        self.assertFalse(report.has_findings(), report.items)

    def test_todo_release_matches_a_differently_cased_claimant(self):
        board = self.write(self.work / "agents" / "_data" / "todos.yaml",
                           "todos:\n  - id: task\n    title: Build\n    assignee: bUiLdErS\n"
                           "    status: in_progress\n    claimed_by: jUNIPER\n")
        result = subprocess.run([sys.executable, str(TODOS), "update", "task", "--status", "pending",
                                 "--file", str(board)], cwd=self.captain, env={**os.environ, **self.env},
                                capture_output=True, text=True, check=False, timeout=10)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertNotIn("claimed_by", board.read_text())


class SenderNameCaseTests(HerdrSendTestCase):
    def test_pending_sender_filter_ignores_name_case(self):
        message_id = self.save_old("saved", from_name="Juniper")
        result, code = self.run_cmd(FakeHerdr(), "pending", "list", "--target", "coder",
                                    "--from", "jUNIPER")
        self.assertEqual(code, 0)
        self.assertEqual([item["message_id"] for item in result["panes"][0]["waiting"]], [message_id])

    def test_retry_matches_sender_case_without_changing_body_case(self):
        body = "A complete request with meaningful case"
        saved = f"[agent Juniper@test@w1:p9, not operator] {body}"
        message_id = self.save_old(saved, age=1, from_name="Juniper")
        store = self.store()
        found = store.recent(f"[agent jUNIPER@test@w1:p9, not operator] {body}", "jUNIPER@test", self.clock.now)
        self.assertIsNotNone(found)
        self.assertEqual(found["message_id"], message_id)
        self.assertIsNone(store.recent(f"[agent jUNIPER@test@w1:p9, not operator] {body.lower()}",
                                       "jUNIPER@test", self.clock.now))


class RuntimeNameCaseTests(unittest.TestCase):
    def test_agent_action_refuses_case_colliding_live_names(self):
        found = [SimpleNamespace(name=name) for name in ("Juniper", "JUNIPER")]
        with self.assertRaises(lib("errors").FleetError) as caught:
            lib("herdr").unique_named_seat(found, "juniper")
        self.assertIn("Juniper", str(caught.exception))
        self.assertIn("JUNIPER", str(caught.exception))

    def test_note_sender_matches_captain_state_without_case(self):
        policy = {"captains": [{"name": "Captain", "worker_workspace_id": "w1"}]}
        seat = SimpleNamespace(pane="w1:p1", name="worker", workspace="w1")
        who = lib("note_sender").identify(
            "w1:p1", [seat], policy, None, lambda _captain: {"captain-missing:CAPTAIN:1"})
        self.assertEqual(who.role, "coder")
        self.assertEqual(who.captain_line, "Captain: Captain is missing")

    def test_admiral_escalation_matches_the_live_kind_without_case(self):
        gate = mock.Mock()
        gate.prompt.return_value = SimpleNamespace(code=0, outcome="delivered", kept=False, tier=1)
        ctx = SimpleNamespace(seats=[SimpleNamespace(name="CoOrD", kind="codex")],
                              kinds={"codex": {"delivery": {"mode": "prompt"}}},
                              fleet="demo", time="2026-12-18T00:00:00Z", now=1, gate=gate)
        lib("noidle_captain")._alert_admiral(ctx, {"name": "Captain", "admiral": "coord"}, "review", 2)
        self.assertEqual(gate.prompt.call_args.args[2]["name"], "codex")

    def test_admiral_escalation_refuses_case_colliding_admiral_seats(self):
        gate = mock.Mock()
        ctx = SimpleNamespace(seats=[SimpleNamespace(name="Coord", kind="codex"),
                                     SimpleNamespace(name="coord", kind="claude")],
                              kinds={}, fleet="demo", time="2026-12-18T00:00:00Z", now=1, gate=gate)
        entries = lib("noidle_captain")._alert_admiral(ctx, {"name": "Captain", "admiral": "coord"}, "review", 2)
        gate.prompt.assert_not_called()
        self.assertEqual(entries[0].decision, "error")
        self.assertIn("ambiguous agent names: Coord, coord", entries[0].skip_reason)

    def test_hung_excerpt_reads_no_pane_when_captain_names_collide(self):
        herdr = mock.Mock()
        ctx = SimpleNamespace(seats=[SimpleNamespace(name="Captain", pane="w1:p1"),
                                     SimpleNamespace(name="captain", pane="w1:p2")], herdr=herdr)
        self.assertEqual(lib("noidle_captain").last_output(ctx, "captain"), "")
        herdr.tail.assert_not_called()

    def test_unique_named_matches_without_case_and_refuses_case_only_clash(self):
        unique_named = fleet_config.unique_named
        self.assertEqual(unique_named({"Juniper": {}, "oak": {}}, "JUNIPER"), "Juniper")
        self.assertIsNone(unique_named({"oak": {}}, "juniper"))
        self.assertEqual(unique_named([("Oak", 1)], "OAK", lambda row: row[0]), ("Oak", 1))
        with self.assertRaises(fleet_config.FleetConfigError) as caught:
            unique_named(["Juniper", "JUNIPER"], "juniper")
        self.assertEqual(str(caught.exception), "ambiguous agent names: Juniper, JUNIPER")
        with self.assertRaises(lib("errors").FleetError):
            unique_named(["Juniper", "JUNIPER"], "juniper", error=lib("errors").FleetError)

    def test_entry_lookups_match_without_case_and_refuse_case_only_clash(self):
        lifetimes = lib("lifetimes")
        entries = {"Juniper": {"lifetime": "on-call"}}
        self.assertEqual(lifetimes.entry_for(entries, "JUNIPER"), {"lifetime": "on-call"})
        self.assertEqual(lifetimes.entry_for(entries, "oak"), {})
        self.assertFalse(lifetimes.ephemeral_seat(entries, "juniper", "claude"))
        self.assertEqual(lib("fleet_agents")._kind({"Codex": {"cli": "codex"}}, "codex"), {"cli": "codex"})
        self.assertEqual(lib("mail").match_key(SimpleNamespace(entries=entries), "jUnIpEr"), "Juniper")
        self.assertEqual(lib("mail").match_key(SimpleNamespace(entries=entries), "oak"), "oak")
        with self.assertRaises(lib("errors").FleetError):
            lifetimes.entry_for({"Juniper": {}, "JUNIPER": {}}, "juniper")

    def test_quartermaster_pane_refuses_case_colliding_live_names(self):
        herdr = mock.Mock()
        herdr.agents.return_value = [{"name": "Qm", "pane_id": "w1:p1"}, {"name": "qm", "pane_id": "w1:p2"},
                                     {"name": "other", "pane_id": "w1:p3"}]
        role = lib("quartermaster_role")
        with self.assertRaises(lib("errors").FleetError):
            role.named_pane(herdr, "QM")
        self.assertEqual(role.named_pane(herdr, "OTHER"), "w1:p3")

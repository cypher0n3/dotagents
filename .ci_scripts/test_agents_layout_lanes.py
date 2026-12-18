"""Folder-derived peers, lane validation, and message addressing."""

import io
import os
from datetime import datetime
from types import SimpleNamespace
from unittest import mock

from agent_fleet_test_support import lib
from fleet_config_test_support import ReaderCase
from yaml_lite_test_support import import_lib

fleet_config = import_lib("fleet_config")


class LaneTests(ReaderCase):
    def setUp(self):
        super().setUp()
        self.peer = self.work / "agents" / "+builders" / "juniper"
        self.peer.mkdir(parents=True)
        self.write(self.work / "agents" / "fleet-config.yaml",
                   "agents:\n  juniper:\n    purpose: Builds.\n    kind: codex\n    captain: captain\n"
                   "  captain:\n    purpose: Dispatches.\n    kind: codex\n")
        (self.work / "agents" / "captain").mkdir()

    def test_folder_derives_lane_and_identity(self):
        config = self.load(self.peer)
        self.assertEqual(config.entries["juniper"]["lane"], "builders")
        self.assertEqual(config.infer_agent(self.peer / "deep" / "notes"), "juniper")
        self.assertIsNone(config.infer_agent(self.peer.parent))
        self.assertEqual(config.home("JUNIPER"), self.peer)
        self.assertEqual(config.inbox_dir("juniper"), self.peer / "_inbox")
        self.assertEqual({name for name, _ in config.agents()}, {"juniper", "captain"})

    def test_lane_is_carried_past_directories_after_the_name(self):
        path = self.work / "agents" / "fleet-config.yaml"
        path.write_text(path.read_text() + 'layout:\n'
                        '  agents_file: "{root}/{name}/instructions/AGENTS.md"\n'
                        '  inbox: "{root}/{name}/messages/"\n')
        for home in (self.peer, self.work / "agents" / "captain"):
            (home / "instructions").mkdir()
        lane_file = self.write(self.peer.parent / "AGENTS.md", "lane rules\n")
        own_file = self.write(self.peer / "instructions" / "AGENTS.md", "own rules\n")
        for declared in (False, True):
            with self.subTest(declared=declared):
                if declared:
                    text = path.read_text().replace("    captain: captain", "    captain: captain\n    lane: builders")
                    path.write_text(text)
                config = self.load(self.peer / "instructions")
                self.assertEqual(config.entries["juniper"]["lane"], "builders")
                self.assertEqual(config.infer_agent(self.peer / "instructions" / "notes"), "juniper")
                self.assertEqual(config.lane_problems(), [])
                self.assertEqual(config.inbox_dir("juniper"), self.peer / "messages")
                self.assertEqual(config.instruction_paths("juniper", self.base / "absent"), [lane_file, own_file])
                self.assertEqual(lib("setup_layout").layout_for(self.work, config).folders["juniper"].lane,
                                 "builders")

    def test_lane_mismatch_names_agent_key_and_folder(self):
        config = self.load()
        entries = {**config.entries, "juniper": {**config.entries["juniper"], "lane": "reviewers"}}
        problems = config.lane_problems(entries)
        self.assertTrue(any(all(word in error for word in ("juniper", "reviewers", "+builders"))
                            for error in problems), problems)

    def test_lane_cannot_equal_an_agent_name(self):
        config = self.load()
        entries = {**config.entries, "builders": {"purpose": "Builds.", "kind": "codex"}}
        self.assertTrue(any("lane 'builders'" in error and "agent 'builders'" in error
                            for error in config.lane_problems(entries)))

    def test_lane_is_not_a_message_address(self):
        config = self.load()
        with self.assertRaisesRegex(fleet_config.FleetConfigError, "lane.*builders.*juniper"):
            config.message_agent("builders")
        self.assertEqual(config.message_agent("JUNIPER"), "juniper")
        notes = io.StringIO()
        self.assertEqual(config.ensure_inbox("juniper", notes), self.peer / "_inbox")
        self.assertFalse((self.peer.parent / "_inbox").exists())

    def test_schema_accepts_loader_sections_and_role(self):
        fleet_config.check_document(self.work / "agents" / "fleet-config.yaml", {
            "agents": {"juniper": {"purpose": "Builds.", "kind": "codex", "role": "builder",
                                    "lane": "builders"}}, "roles": {}, "setup": {}, "meta": {"path": "meta"}})

    def test_kickoff_identity_comes_only_from_folder(self):
        kickoff = lib("kickoff")
        parser = kickoff.build_parser()
        args = parser.parse_args([])
        io_edges = SimpleNamespace(env=self.env, cwd=self.peer, err=io.StringIO())
        config, name = kickoff._identify(args, io_edges)
        self.assertEqual(name, "juniper")
        self.assertEqual(config.home(name), self.peer)
        with self.assertRaises(SystemExit):
            parser.parse_args(["--as", "captain"])

    def test_instruction_paths_are_in_order(self):
        config = self.load()
        paths = [self.base / "home" / "AGENTS.md", self.work / "AGENTS.md",
                 config.root_dir() / "AGENTS.md", self.peer.parent / "AGENTS.md", self.peer / "AGENTS.md"]
        for path in paths:
            self.write(path, "instructions\n")
        self.assertEqual(config.instruction_paths("juniper", paths[0]), paths)

    def test_kickoff_shows_lane_tasks(self):
        config = self.load()
        ctx = lib("kickoff").Context(config, self.work, "juniper", "cwd", "captain", mock.Mock(),
                                     mock.Mock(), self.env, datetime.now, {}, "agents/_data/todos.yaml")
        tasks = [{"id": "lane", "assignee": "builders"}, {"id": "peer", "assignee": "juniper"},
                 {"id": "other", "assignee": "captain"}]
        section = lib("kickoff").todos_section(ctx, tasks)
        self.assertEqual([task["id"] for task in section["items"]], ["lane", "peer"])

    def test_native_send_rejects_lane_before_herdr_call(self):
        checks = import_lib("herdr_lib.checks")
        runner = mock.Mock()
        with (mock.patch.dict(os.environ, {**self.env, "AGENT_WORK_ROOT": str(self.work)}, clear=True),
              mock.patch.object(checks.Path, "cwd", return_value=self.peer)):
            with self.assertRaisesRegex(checks.SendError, "lane.*builders.*juniper"):
                checks.resolve_target(runner, "builders", None, None)
        runner.run.assert_not_called()

    def test_custom_inbox_template_keeps_the_peer_lane(self):
        path = self.work / "agents" / "fleet-config.yaml"
        path.write_text(path.read_text() + 'layout:\n  inbox: "{root}/{name}/messages/"\n')
        self.assertEqual(self.load().inbox_dir("juniper"), self.peer / "messages")

    def test_kickoff_prints_the_installed_user_instructions_first(self):
        user_root = self.base / "user-instructions"
        user_file = self.write(user_root / "AGENTS.md", "global instructions\n")
        own_file = self.write(self.peer / "AGENTS.md", "peer instructions\n")
        config = self.load()
        ctx = lib("kickoff").Context(config, self.work, "juniper", "cwd", "captain", mock.Mock(),
                                     mock.Mock(), {**self.env, "AGENTS_HOME": str(user_root)}, datetime.now,
                                     {}, "agents/_data/todos.yaml")
        self.assertEqual(lib("kickoff").identity_section(ctx)["instructions"], [str(user_file), str(own_file)])

    def test_scalar_lane_assignments_count_as_ready_work(self):
        task = {"id": "lane", "assignee": "builders", "tags": ["pool"]}
        board = lib("board")
        self.assertEqual(board.actionable([task], ["pending"], ["agent"]), [task])
        self.assertFalse(board.is_unstarted_pool(task))

    def test_running_lane_work_counts_the_claiming_peer(self):
        task = {"assignee": "builders", "claimed_by": "juniper", "status": "in_progress",
                "tags": ["notional", "budget:pi"]}
        edges = SimpleNamespace(tasks=lambda: [task])
        self.assertEqual(lib("notional_gate")._running(edges, "pi"), ["juniper"])

    def test_loader_refuses_a_declared_lane_that_disagrees_with_the_folder(self):
        path = self.work / "agents" / "fleet-config.yaml"
        path.write_text(path.read_text().replace("    captain: captain", "    captain: captain\n    lane: reviewers"))
        with self.assertRaisesRegex(fleet_config.FleetConfigError, "juniper.*reviewers.*builders"):
            self.load()

    def test_entry_view_includes_the_folder_derived_lane(self):
        config = self.load()
        shown = lib("fleet_agents")._view(config, "juniper", {"purpose": "Builds.", "kind": "codex"})
        self.assertEqual(shown["lane"], "builders")

    def test_nested_lane_folder_is_a_configuration_error(self):
        nested = self.peer.parent / "+nested" / "hidden"
        nested.mkdir(parents=True)
        self.assertTrue(any("nested lane" in error for error in self.load().lane_problems()))

    def test_dispatcher_names_match_case_insensitively_within_a_lane(self):
        (self.peer.parent / "oak").mkdir()
        path = self.work / "agents" / "fleet-config.yaml"
        path.write_text(path.read_text() + "  oak:\n    purpose: Builds.\n    kind: codex\n    captain: CAPTAIN\n")
        self.assertEqual(self.load().lane_problems(), [])

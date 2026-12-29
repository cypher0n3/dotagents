#!/usr/bin/env python3
"""Offline unit tests for the shared fleet_config reader in skills/_lib (spec: docs/specs/fleet-config.md)."""

from __future__ import annotations

import unittest
from pathlib import Path
from unittest import mock

from agent_fleet_test_support import NEEDS_CASE_SENSITIVE
from fleet_config_test_support import FleetConfigError, ReaderCase, fleet_config
from yaml_lite_test_support import import_lib

ROUTINE_DEFAULTS = ("status-report", "read-only-check", "written-plan", "dotagents-sync")


class ErrorTypeTests(unittest.TestCase):
    def test_a_config_error_is_a_tool_error_and_still_a_value_error(self) -> None:
        tool_error = import_lib("cli_tolerance").ToolError
        for error_type in (FleetConfigError, fleet_config.FleetSelectionError):
            with self.subTest(error_type=error_type.__name__):
                self.assertTrue(issubclass(error_type, tool_error))
                self.assertTrue(issubclass(error_type, ValueError))


class DefaultsTests(ReaderCase):
    def test_no_config_keeps_the_agents_layout(self) -> None:
        (self.work / "agents" / "coder").mkdir(parents=True)
        config = self.load(self.work / "agents" / "coder")
        self.assertEqual(config.work_root, self.work)
        self.assertEqual((config.root, config.agents_file, config.inbox),
                         ("agents", "{root}/{name}/AGENTS.md", "{root}/{name}/_inbox/"))
        self.assertEqual(config.agents_file_path("coder"), self.work / "agents" / "coder" / "AGENTS.md")
        self.assertEqual(config.inbox_dir("Coder"), self.work / "agents" / "coder" / "_inbox")
        self.assertEqual(config.kinds, {})

    def test_nothing_found_has_no_work_root(self) -> None:
        config = self.load()
        self.assertIsNone(config.work_root)
        with self.assertRaises(FleetConfigError):
            config.require_work_root()

    def test_home_is_used_when_xdg_config_home_is_unset(self) -> None:
        self.write(self.base / "home" / ".config" / "agent-fleet" / "fleet-config.yaml", "root: homes\n")
        self.assertEqual(self.load(XDG_CONFIG_HOME="").root, "homes")
        self.assertEqual(self.load().root, "agents")

    def test_no_home_and_no_xdg_means_no_user_layer(self) -> None:
        poisoned = self.base / "poisoned"
        self.write(poisoned / ".config" / "agent-fleet" / "fleet-config.yaml", "root: /poisoned\n")
        with mock.patch.object(Path, "home", return_value=poisoned):
            config = fleet_config.load({}, self.work)
        self.assertEqual((config.root, config.work_root), ("agents", None))


class PlaceholderTests(ReaderCase):
    def test_placeholders_expand(self) -> None:
        self.write(self.work / "agents" / "fleet-config.yaml",
                   'root: agents/data\nlayout:\n  agents_file: "agents/{Name}/AGENTS.md"\n'
                   '  inbox: "{root}/in/{name}/"\n')
        config = self.load()
        self.assertEqual(config.planned_agents_file_path("FleetCaptain"),
                         self.work / "agents" / "FleetCaptain" / "AGENTS.md")
        self.assertEqual(config.planned_home("FleetCaptain"), self.work / "agents" / "FleetCaptain")
        self.assertEqual(config.planned_inbox_dir("FleetCaptain"),
                         self.work / "agents" / "data" / "in" / "fleetcaptain")
        self.assertEqual(config.root_dir(), self.work / "agents" / "data")

    def test_unknown_placeholder_names_the_template_and_token(self) -> None:
        self.write(self.work / "agents" / "fleet-config.yaml", 'layout:\n  inbox: "{root}/{agent}/"\n')
        self.assert_error("layout.inbox", "{agent}", "fleet-config.yaml")

    def test_agents_file_needs_one_whole_name_component(self) -> None:
        for template in ("{root}/AGENTS.md", "{root}/{Name}/{name}/AGENTS.md", "{root}/x-{Name}/AGENTS.md",
                         "{root}/{Name}.md"):
            with self.subTest(template=template):
                self.write(self.work / "agents" / "fleet-config.yaml", f'layout:\n  agents_file: "{template}"\n')
                self.assert_error("layout.agents_file")

    def test_escapes_name_the_key(self) -> None:
        for text, key in (("root: /abs\n", "root"), ("root: ../out\n", "root"),
                          ('layout:\n  inbox: "../{name}/"\n', "layout.inbox"),
                          ('root: a\nlayout:\n  inbox: "{root}/../../{name}"\n', "layout.inbox"),
                          ('layout:\n  agents_file: "/x/{Name}/AGENTS.md"\n', "layout.agents_file")):
            with self.subTest(text=text):
                self.write(self.work / "agents" / "fleet-config.yaml", text)
                self.assert_error(key)

    def test_dotdot_that_stays_inside_is_allowed(self) -> None:
        self.write(self.work / "agents" / "fleet-config.yaml",
                   'root: agents/a/b\nlayout:\n  inbox: "{root}/../in/{name}"\n')
        self.assertEqual(self.load().planned_inbox_dir("x"), self.work / "agents" / "a" / "in" / "x")

    def test_bad_agent_names_are_refused(self) -> None:
        (self.work / "agents").mkdir()
        config = self.load()
        for name in ("", "..", "a/b"):
            with self.subTest(name=name), self.assertRaises(FleetConfigError):
                config.inbox_dir(name)


class SchemaTests(ReaderCase):
    def test_unknown_keys_and_wrong_types(self) -> None:
        for text, fragment in (("board: x\n", "unknown key board"), ("layout:\n  read: x\n", "layout.read"),
                               ("layout: [1]\n", "layout must be a mapping"), ("root: 3\n", "root must be"),
                               ("kinds: [1]\n", "kinds must be a mapping"), ("- a\n", "must hold a YAML mapping"),
                               ("root: [\n", "invalid YAML")):
            with self.subTest(text=text):
                self.write(self.work / "agents" / "fleet-config.yaml", text)
                self.assert_error(fragment)

    def test_a_file_that_is_not_utf8_is_a_configuration_error(self) -> None:
        (self.work / "agents").mkdir()
        (self.work / "agents" / "fleet-config.yaml").write_bytes(b"root: caf\xe9\n")
        self.assert_error("fleet-config.yaml: not UTF-8 text")

    def test_empty_file_is_all_defaults(self) -> None:
        self.write(self.work / "agents" / "fleet-config.yaml", "")
        config = self.load()
        self.assertEqual((config.work_root, config.root), (self.work, "agents"))


class CaseTests(ReaderCase):
    def test_resolution_uses_the_folder_as_found(self) -> None:
        (self.work / "Agents" / "FleetCaptain").mkdir(parents=True)
        self.write(self.work / "Agents" / "fleet-config.yaml", 'layout:\n  agents_file: "agents/{name}/AGENTS.md"\n')
        config = self.load()
        self.assertEqual(config.home("FLEETCAPTAIN"), self.work / "Agents" / "FleetCaptain")

    @NEEDS_CASE_SENSITIVE
    def test_two_folders_differing_only_in_case_is_an_error_naming_both(self) -> None:
        (self.work / "agents" / "coder").mkdir(parents=True)
        (self.work / "agents" / "Coder").mkdir()
        config = self.load()
        for action in (lambda: config.home("coder"), config.agents):
            with self.subTest(action=action), self.assertRaises(FleetConfigError) as caught:
                action()
            self.assertIn("Coder", str(caught.exception))
            self.assertIn("coder", str(caught.exception).replace("Coder", ""))


class EntryLookupTests(ReaderCase):
    def setUp(self) -> None:
        super().setUp()
        self.write(self.work / "agents" / "fleet-config.yaml",
                   "agents:\n  Captain:\n    purpose: Leads.\n    kind: claude\n")
        (self.work / "agents" / "captain" / "notes").mkdir(parents=True)
        (self.work / "agents" / "stranger").mkdir(parents=True)
        self.config = self.load()

    def test_entry_key_finds_the_configured_spelling_ignoring_case(self) -> None:
        self.assertEqual(self.config.entry_key("CAPTAIN"), "Captain")
        self.assertIsNone(self.config.entry_key("coder"))

    def test_agent_at_names_only_a_configured_agent_whose_home_holds_cwd(self) -> None:
        self.assertEqual(self.config.agent_at(self.work / "agents" / "captain" / "notes"), "Captain")
        self.assertIsNone(self.config.agent_at(self.work / "agents" / "stranger"))
        self.assertIsNone(self.config.agent_at(self.work))
        self.assertIsNone(self.load(cwd=self.base).agent_at(self.base))


class InferenceTests(ReaderCase):
    def setUp(self) -> None:
        super().setUp()
        self.write(self.work / "agents" / "fleet-config.yaml",
                   'layout:\n  agents_file: "agents/{Name}/AGENTS.md"\n  inbox: "agents/{name}/_inbox/"\n')
        (self.work / "agents" / "Captain" / "notes" / "deep").mkdir(parents=True)
        (self.work / "agents" / "_shared").mkdir()
        (self.work / "repos" / "app").mkdir(parents=True)
        self.config = self.load()

    def test_cwd_and_its_ancestors_match_in_any_case(self) -> None:
        self.assertEqual(self.config.infer_agent(self.work / "agents" / "Captain"), "Captain")
        self.assertEqual(self.config.infer_agent(self.work / "agents" / "Captain" / "notes" / "deep"), "Captain")

    def test_non_homes_match_nothing(self) -> None:
        for cwd in (self.work, self.work / "agents", self.work / "agents" / "_shared", self.work / "repos" / "app",
                    self.base):
            with self.subTest(cwd=cwd):
                self.assertIsNone(self.config.infer_agent(cwd))

    def test_case_insensitive_template_components(self) -> None:
        (self.work / "AGENTS" / "x").mkdir(parents=True)
        self.assertEqual(self.config.infer_agent(self.work / "AGENTS" / "x"), "x")

    def test_discovery_skips_underscore_names(self) -> None:
        (self.work / "agents" / "coder").mkdir()
        (self.work / "agents" / "file.txt").write_text("", encoding="utf-8")
        self.assertEqual([name for name, _ in self.config.agents()], ["Captain", "coder"])
        self.assertEqual(dict(self.config.agents())["coder"], self.work / "agents" / "coder")

    @NEEDS_CASE_SENSITIVE
    def test_underscore_names_differing_in_case_are_skipped_not_an_error(self) -> None:
        (self.work / "agents" / "_X").mkdir()
        (self.work / "agents" / "_x").mkdir()
        self.assertEqual([name for name, _ in self.config.agents()], ["Captain"])
        (self.work / "agents" / "captain" / "_inbox").mkdir(parents=True)
        (self.work / "agents" / "captain" / "_Inbox").mkdir()
        with self.assertRaisesRegex(FleetConfigError, "differ only in case"):
            self.config.inbox_dir("captain")

    def test_discovery_with_a_missing_directory_finds_nothing(self) -> None:
        self.write(self.work / "agents" / "fleet-config.yaml", 'layout:\n  agents_file: "none/{Name}/AGENTS.md"\n')
        self.assertEqual(self.load().agents(), [])


class DiscoveryTests(ReaderCase):
    def test_walk_stops_at_the_nearest_agent_root(self) -> None:
        inner = self.work / "sub"
        (inner / "agents").mkdir(parents=True)
        self.write(self.work / "agents" / "fleet-config.yaml", "root: agents/data\n")
        config = self.load(inner / "agents")
        self.assertEqual((config.work_root, config.root), (inner, "agents"))

    def test_agents_place_is_found(self) -> None:
        self.write(self.work / "agents" / "fleet-config.yaml", "root: agents/data\n")
        self.assertEqual(self.load(self.work / "agents").work_root, self.work)

    def test_agent_work_root_names_the_root_and_its_config(self) -> None:
        other = self.base / "other"
        self.write(other / "agents" / "fleet-config.yaml", "root: agents/data\n")
        self.assert_error("holds no agents/data/ directory", AGENT_WORK_ROOT=str(other))
        (other / "agents" / "data").mkdir(parents=True)
        config = self.load(AGENT_WORK_ROOT=str(other))
        self.assertEqual((config.work_root, config.root), (other, "agents/data"))

    def test_known_work_root_wins(self) -> None:
        other = self.base / "other"
        self.write(other / "agents" / "fleet-config.yaml", "root: agents/data\n")
        self.assertEqual(fleet_config.load(self.env, self.work, work_root=other).root, "agents/data")


class LayerTests(ReaderCase):
    def test_user_file_alone_activates_a_layout_and_its_root(self) -> None:
        self.user('root: agents\nlayout:\n  agents_file: "{root}/{name}/AGENTS.md"\n')
        (self.work / "agents" / "coder").mkdir(parents=True)
        config = self.load(self.work / "agents" / "coder")
        self.assertEqual((config.work_root, config.root), (self.work, "agents"))
        self.assertEqual(config.infer_agent(self.work / "agents" / "coder"), "coder")

    def test_user_file_wins_whole_without_project_keys(self) -> None:
        self.user('root: agents/data\nlayout:\n  inbox: "{root}/in/{name}"\n'
                  "kinds:\n  pi:\n    command: user\n    tui: x\n  mine:\n    command: m\n")
        self.write(self.work / "agents" / "fleet-config.yaml",
                   'layout:\n  agents_file: "homes/{Name}/AGENTS.md"\nkinds:\n  pi:\n    command: project\n')
        config = self.load()
        self.assertEqual((config.root, config.agents_file, config.inbox),
                         ("agents/data", "{root}/{name}/AGENTS.md", "{root}/in/{name}"))
        self.assertEqual(config.kinds, {"pi": {"command": "user", "tui": "x"}, "mine": {"command": "m"}})

    def test_flag_beats_environment_beats_project(self) -> None:
        self.write(self.work / "agents" / "fleet-config.yaml", "root: project\n")
        env_file = self.write(self.base / "env.yaml", "root: env\n")
        flag_file = self.write(self.base / "flag.yaml", "root: flag\n")
        self.assertEqual(self.load().root, "project")
        self.assertEqual(self.load(AGENT_FLEET_CONFIG=str(env_file)).root, "env")
        config = self.load(flag=str(flag_file), AGENT_FLEET_CONFIG=str(env_file))
        self.assertEqual((config.root, config.work_root), ("flag", self.work))

    def test_named_file_that_does_not_exist_is_an_error(self) -> None:
        self.assert_error("does not exist", flag=str(self.base / "missing.yaml"))
        self.assert_error("does not exist", AGENT_FLEET_CONFIG=str(self.base / "missing.yaml"))

    def test_named_file_gives_its_work_root_when_the_walk_finds_none(self) -> None:
        elsewhere = self.base / "elsewhere"
        elsewhere.mkdir()
        for path, root in ((self.base / "w1" / "fleet-config.yaml", "agents"),
                           (self.base / "w2" / "agents" / "fleet-config.yaml", "agents"),
                           (self.base / "w3" / "agents" / "fleet-config.yaml", "agents/data")):
            with self.subTest(path=path):
                self.write(path, f"root: {root}\n")
                self.assertEqual(self.load(elsewhere, flag=str(path)).work_root,
                                 path.parent if path.parent.name.startswith("w") else path.parent.parent)


class LegacyTests(ReaderCase):
    def test_legacy_kinds_file_is_refused_with_migration_diagnostic(self) -> None:
        self.write(self.work / "agents" / "agent-kinds.yaml", "agent_kinds:\n  pi:\n    command: x\n")
        self.assert_error("agent-kinds.yaml", "move", "kinds", "fleet-config.yaml")

    def test_both_files_is_an_error_naming_both(self) -> None:
        self.write(self.work / "agents" / "agent-kinds.yaml", "agent_kinds: {}\n")
        self.write(self.work / "agents" / "fleet-config.yaml", "")
        self.assert_error("agent-kinds.yaml", "fleet-config.yaml")

    def test_explicit_legacy_file_is_refused_for_both_selectors(self) -> None:
        path = self.write(self.work / "agent-kinds.yaml", "agent_kinds: {}\n")
        for selector in ({"flag": str(path)}, {"AGENT_FLEET_CONFIG": str(path)}):
            with self.subTest(selector=selector):
                self.assert_error("move", "fleet-config.yaml", **selector)

    def test_legacy_file_cannot_be_selected_through_a_symlink(self) -> None:
        old = self.write(self.work / "source" / "agent-kinds.yaml", "")
        selected = self.work / "agents" / "fleet-config.yaml"
        selected.parent.mkdir()
        selected.symlink_to(old)
        self.assert_error("move", "fleet-config.yaml")

    def test_legacy_file_under_custom_root_is_refused(self) -> None:
        self.write(self.work / "agents" / "fleet-config.yaml", "root: agents/team\n")
        self.write(self.work / "agents" / "team" / "agent-kinds.yaml", "agent_kinds: {}\n")
        self.assert_error("move", "fleet-config.yaml")


class AgentsMapTests(ReaderCase):
    def test_user_agents_win_whole_over_project_agents(self) -> None:
        path = self.write(self.work / "agents" / "fleet-config.yaml",
                          "agents:\n  Implementer:\n    purpose: Writes code.\n    kind: pi\n"
                          "    args: [--example-flag]\n")
        config = self.load()
        self.assertEqual(config.entries["Implementer"]["purpose"], "Writes code.")
        self.assertEqual(config.entries["Implementer"]["args"], ["--example-flag"])
        self.assertEqual((config.project_path, config.root), (path.resolve(), "agents"))
        self.user("root: data\nagents:\n  Sneak:\n    purpose: no\n    kind: pi\n")
        self.assertEqual(set(self.load().entries), {"Sneak"})

    def test_agent_names_that_differ_only_in_case_are_refused(self) -> None:
        self.write(self.work / "agents" / "fleet-config.yaml",
                   "agents:\n  Implementer:\n    purpose: Writes code.\n    kind: pi\n"
                   "  implementer:\n    purpose: Also writes code.\n    kind: pi\n")
        self.assert_error("differ only in case", "Implementer", "implementer")

    def test_entry_shape_is_checked(self) -> None:
        long_purpose = "x" * 301
        for text, fragment in (
                ("agents:\n  Implementer:\n    purpose: Writes code.\n    kind: pi\n    home: /tmp/x\n",
                 "unknown key agents.Implementer.home"),
                ("agents: [1]\n", "agents must be a mapping"),
                ("agents:\n  Implementer:\n    purpose: \"\"\n    kind: pi\n", "purpose must be a non-empty string"),
                (f"agents:\n  Implementer:\n    purpose: {long_purpose}\n    kind: pi\n", "longer than 300"),
                ("agents:\n  Implementer:\n    kind: pi\n", "required property"),
        ):
            with self.subTest(fragment=fragment):
                self.write(self.work / "agents" / "fleet-config.yaml", text)
                self.assert_error(fragment)


class RelaysConfigTests(ReaderCase):
    def test_defaults_are_no_relays_and_the_safe_routine_work(self) -> None:
        self.write(self.work / "agents" / "fleet-config.yaml", "")
        config = self.load()
        self.assertEqual((config.relays, config.routine_work), ([], ROUTINE_DEFAULTS))

    def test_a_set_routine_list_replaces_the_default(self) -> None:
        self.write(self.work / "agents" / "fleet-config.yaml",
                   "relays: [coord@hub, Ops@Hub2]\nroutine_work: [status-report]\n")
        config = self.load()
        self.assertEqual((config.relays, config.routine_work), (["coord@hub", "Ops@Hub2"], ("status-report",)))

    def test_bad_relays_and_routine_work_are_configuration_errors(self) -> None:
        for text, fragment in (("relays: [coord]\n", "relays"), ("relays: [a@b@c]\n", "relays"),
                               ("relays: coord@hub\n", "relays"), ("relays: [coord@hub, Coord@Hub]\n", "differ only"),
                               ("routine_work: [reboot]\n", "routine_work"),
                               ("routine_work: [status-report, status-report]\n", "routine_work")):
            with self.subTest(text=text):
                self.write(self.work / "agents" / "fleet-config.yaml", text)
                self.assert_error(fragment)


if __name__ == "__main__":
    unittest.main()

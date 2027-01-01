#!/usr/bin/env python3
"""Tests for the agent-kinds data, its schema, the project override merge, and the work-root and path helpers."""

from __future__ import annotations

import importlib
import re
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from agent_fleet_test_support import NO_XDG_ENV, SKILL, lib, make_work_root
from scratch_env import make_temp_dir

kinds = lib("kinds")
screen = lib("screen")
errors = lib("errors")
workroot = lib("workroot")
paths = lib("paths")
names = lib("names")
yamlio = lib("yamlio")


def valid_kind(**changes: object) -> dict:
    spec = {
        "verified": False, "task_commands": {"new_precise": "/goal {brief}", "new_draft": "/goal",
                                             "redirect_running": "/goal {brief}", "resume_idle": "/goal"},
        "state_field": "agent_status", "stall_ignore": [],
        "compacting": "", "goal_loop": True, "delivery": {"mode": "prompt"}, "session_source": "s", "notes": "n",
    }
    spec.update(changes)
    return spec


class ShippedDataTests(unittest.TestCase):
    def test_skill_default_validates_and_has_every_kind(self) -> None:
        loaded = kinds.load_kinds(None)
        self.assertEqual(sorted(loaded), ["agy", "claude", "codex", "cursor", "grok", "pi", "xorc"])
        self.assertEqual(sorted(name for name, spec in loaded.items() if spec["verified"]),
                         ["agy", "claude", "codex", "cursor", "grok", "pi", "xorc"])

    def test_grok_is_verified_with_a_stall_sample_and_prompt_delivery(self) -> None:
        spec = kinds.load_kinds(None)["grok"]
        self.assertTrue(spec["verified"])
        self.assertTrue(spec["stall_ignore"])
        self.assertEqual(spec["delivery"], {"mode": "prompt"})
        self.assertIn("2.0.25", spec["notes"])
        self.assertGreaterEqual(sum(isinstance(entry, dict) for entry in spec["stall_ignore"]), 3)

    def test_grok_compacting_matches_its_spinner_line_only(self) -> None:
        pattern = kinds.load_kinds(None)["grok"]["compacting"]
        self.assertTrue(screen.is_compacting(["   ⠙ Compacting…   1.6s ⇣27.4k [stop]"], pattern))
        self.assertFalse(screen.is_compacting(["     Compacting conversation…", "     Compaction completed in 5.3s.",
                                               "     Context compacted"], pattern))

    def test_non_goal_loop_kinds_dispatch_with_task_prefix(self) -> None:
        for spec in kinds.load_kinds(None).values():
            if not spec["goal_loop"]:
                self.assertTrue(all(c.startswith("TASK:") for c in spec["task_commands"].values()))

    def test_every_verified_stall_ignore_regex_strips_its_sample(self) -> None:
        checked = 0
        for name, spec in kinds.load_kinds(None).items():
            for entry in spec["stall_ignore"]:
                if isinstance(entry, str):
                    continue
                with self.subTest(kind=name, regex=entry["regex"]):
                    result = screen.strip_self_updating([entry["sample"]], [entry["regex"]])
                    self.assertEqual(result, [entry["stripped"]] if entry["stripped"] else [])
                    self.assertEqual(entry["apply"] == "line", entry["stripped"] == "")
                    checked += 1
        self.assertEqual(checked, 21)

    def test_built_in_kinds_carry_their_task_relaunch_interrupt_and_trust_commands(self) -> None:
        loaded = kinds.load_kinds(None)
        self.assertEqual(loaded["xorc"]["task_commands"], {"new_precise": "/goal {brief}", "new_draft": "{brief}",
                                                           "redirect_running": "{guidance}",
                                                           "resume_idle": "/goal resume"})
        self.assertTrue(all("relaunch_command" not in spec for spec in loaded.values()))
        self.assertEqual(loaded["pi"]["session_args"], ["--session", "{session_uuid}"])
        self.assertEqual(loaded["pi"]["setting_args"]["effort"], ["--thinking", "{effort}"])
        self.assertEqual(loaded["claude"]["session_args"], ["--resume", "{session_uuid}"])
        self.assertEqual(loaded["claude"]["setting_args"]["model"], ["--model", "{model}"])
        self.assertEqual(loaded["codex"]["session_args"], ["resume", "{session_uuid}"])
        self.assertNotIn("effort", loaded["codex"]["setting_args"])
        self.assertEqual(loaded["cursor"]["session_args"], ["--resume", "{session_uuid}"])
        self.assertNotIn("effort", loaded["cursor"]["setting_args"])
        self.assertEqual(loaded["agy"]["session_args"], ["--conversation={session_uuid}"])
        self.assertNotIn("session_args", loaded["xorc"])
        self.assertEqual(loaded["grok"]["session_args"], ["--resume", "{session_uuid}"])
        self.assertEqual({name: spec.get("interrupt_key", "")[:6] for name, spec in loaded.items() if name != "pi"},
                         {"claude": "Esc", "codex": "Esc", "cursor": "Esc", "agy": "Esc", "xorc": "Ctrl+C",
                          "grok": "Ctrl+C"})
        self.assertEqual({name: spec["trust"]["step"] for name, spec in loaded.items() if "trust" in spec},
                         {"claude": "prompt_per_folder", "codex": "prompt_per_folder", "cursor": "prompt_per_folder",
                          "agy": "trusted_workspaces", "xorc": "none", "grok": "none"})
        self.assertEqual(loaded["grok"]["start_args"], ["--trust"])
        self.assertTrue(loaded["grok"]["trust"]["record"].startswith("~/.grok/trusted_folders.toml,"))
        self.assertIn("XDG_DATA_HOME", loaded["xorc"]["launch_env"])

    def test_blocked_patterns_catch_the_herdr_detection_gaps(self) -> None:
        loaded = kinds.load_kinds(None)
        status = "⠴ | session: 6d997f5c | project: x | [GOAL BLOCK missing_goal_audit_result]"
        self.assertRegex(status, loaded["xorc"]["blocked_pattern"])
        self.assertNotRegex("| session: 6d997f5c | [GOAL DONE]", loaded["xorc"]["blocked_pattern"])
        self.assertRegex("  │  ▶ [a] Trust this workspace        │", loaded["cursor"]["blocked_pattern"])
        self.assertRegex("   Do you trust the contents of this directory?", loaded["grok"]["blocked_pattern"])
        self.assertNotRegex("❯ Do you trust the contents of this directory?", loaded["grok"]["blocked_pattern"])

    def test_cursor_trust_box_left_on_screen_after_accept_is_not_blocked(self) -> None:
        pattern = kinds.load_kinds(None)["cursor"]["blocked_pattern"]
        after_accept = [
            "  │  ⚠ Workspace Trust Required    │",
            "  │    [a] Trust this workspace     │",
            "  │  ⏳ Trusting workspace...         │",
            "  → Add a follow-up        ctrl+c to stop",
        ]
        self.assertFalse(any(re.search(pattern, line) for line in after_accept))

    def test_xorc_goal_block_on_a_wrapped_status_bar(self) -> None:
        pattern = kinds.load_kinds(None)["xorc"]["blocked_pattern"]
        first = "🔷| session: f2f41a8d | project: demo2 | persona: default | approve-for-me | [REDY]"
        second = "  | model: default qwen4-35b@strata | title: Create xorc.txt | [GOAL BLOCK]"
        self.assertTrue(any(re.search(pattern, line) for line in (first, second)))
        self.assertNotRegex("  | model: default qwen4-35b@strata | title: x | [GOAL DONE]", pattern)

    def test_blocked_patterns_ignore_transcript_text_that_quotes_them(self) -> None:
        loaded = kinds.load_kinds(None)
        self.assertNotRegex("The xorc tag [GOAL BLOCK missing_goal_audit_result] means it stopped",
                            loaded["xorc"]["blocked_pattern"])
        self.assertNotRegex("Cursor shows ▶ [a] Trust this workspace on first start",
                            loaded["cursor"]["blocked_pattern"])

    def test_codex_working_line_hashes_the_same_as_it_counts_up(self) -> None:
        patterns = kinds.ignore_patterns(kinds.load_kinds(None)["codex"])
        suffix = " · 1 background terminal running · /ps to view · /stop to close"
        early = ["output line", f"• Working (3m 12s • esc to interrupt){suffix}", "• The command is still running."]
        later = ["output line", f"• Working (3m 42s • esc to interrupt){suffix}"]
        self.assertEqual(screen.stall_hash(early, patterns), screen.stall_hash(later, patterns))
        self.assertNotEqual(screen.stall_hash(early, patterns), screen.stall_hash(["new output", *later], patterns))

    def test_ignore_patterns_accepts_both_entry_forms(self) -> None:
        spec = {"stall_ignore": ["a", {"regex": "b", "sample": "b", "stripped": "", "apply": "line"}]}
        self.assertEqual(kinds.ignore_patterns(spec), ["a", "b"])
        self.assertEqual(kinds.ignore_patterns({}), [])

    def test_bad_blocked_pattern_fails(self) -> None:
        with self.assertRaises(errors.FleetError):
            kinds.validate_kinds({"agent_kinds": {"a": valid_kind(blocked_pattern="(")}})

    def test_only_claude_has_an_exit_prompt_and_its_notes_call_it_unverified(self) -> None:
        loaded = kinds.load_kinds(None)
        self.assertEqual([name for name, spec in loaded.items() if spec.get("exit_prompt")], ["claude"])
        pattern = loaded["claude"]["exit_prompt"]
        for line in ("Background work is running", "  │ Background work is running"):
            self.assertRegex(line, pattern)
        self.assertNotRegex('/exit stops at a "Background work is running" prompt', pattern)
        self.assertIn("exit_prompt is unverified", loaded["claude"]["notes"])

    def test_a_bad_or_empty_exit_prompt_fails(self) -> None:
        for value in ("(", ""):
            with self.subTest(value=value), self.assertRaises(errors.FleetError):
                kinds.validate_kinds({"agent_kinds": {"a": valid_kind(exit_prompt=value)}})

    def test_schema_is_shipped_beside_the_data(self) -> None:
        self.assertTrue((SKILL / "references" / "agent-kinds.schema.json").is_file())


class ValidationTests(unittest.TestCase):
    def assert_invalid(self, spec: dict, fragment: str) -> None:
        with self.assertRaises(errors.FleetError) as caught:
            kinds.validate_kinds({"agent_kinds": {"k": spec}})
        self.assertIn(fragment, str(caught.exception))

    def test_grok_sets_a_70_second_meter_timeout_and_the_key_is_optional(self) -> None:
        self.assertEqual(kinds.load_kinds(None)["grok"]["meter_timeout_seconds"], 70)
        self.assertNotIn("meter_timeout_seconds", kinds.load_kinds(None)["claude"])
        kinds.validate_kinds({"agent_kinds": {"k": valid_kind(meter_timeout_seconds=1)}})
        for bad in (0, "70", 1.5):
            with self.assertRaises(errors.FleetError):
                kinds.validate_kinds({"agent_kinds": {"k": valid_kind(meter_timeout_seconds=bad)}})

    def test_valid_kind_passes(self) -> None:
        kinds.validate_kinds({"agent_kinds": {"k": valid_kind()}})

    def test_exit_command_is_optional_and_a_nonempty_string(self) -> None:
        kinds.validate_kinds({"agent_kinds": {"k": valid_kind(exit_command="/quit")}})
        for value in ("", 7):
            with self.subTest(exit_command=value):
                self.assert_invalid(valid_kind(exit_command=value), "exit_command")

    def test_setting_commands_are_optional_and_must_hold_their_placeholder(self) -> None:
        kinds.validate_kinds({"agent_kinds": {"k": valid_kind(model_command="/model {model}",
                                                              effort_command="/effort {effort}")}})
        for key, value in (("model_command", "/model"), ("model_command", "/model {effort}"), ("model_command", 7),
                           ("effort_command", "/effort"), ("effort_command", "/effort {model}"),
                           ("model_command", "model {model}"), ("effort_command", "effort {effort}")):
            with self.subTest(key=key, value=value):
                self.assert_invalid(valid_kind(**{key: value}), key)

    def test_pi_and_grok_define_setting_commands_and_other_kinds_none(self) -> None:
        loaded = kinds.load_kinds(None)
        self.assertEqual((loaded["pi"]["model_command"], loaded["pi"]["effort_command"]),
                         ("/model {model}", "/thinking {effort}"))
        self.assertEqual((loaded["grok"]["model_command"], loaded["grok"]["effort_command"]),
                         ("/model {model}", "/effort {effort}"))
        for name in ("claude", "codex", "cursor", "agy", "xorc"):
            self.assertNotIn("model_command", loaded[name])
            self.assertNotIn("effort_command", loaded[name])

    def test_verified_without_patterns_or_reason_fails(self) -> None:
        self.assert_invalid(valid_kind(verified=True), "verified needs")

    def test_verified_with_reason_or_patterns_passes(self) -> None:
        kinds.validate_kinds({"agent_kinds": {"a": valid_kind(verified=True, stall_ignore_reason="none"),
                                              "b": valid_kind(verified=True, stall_ignore=["\\d+s"])}})

    def test_run_delivery_needs_tui(self) -> None:
        self.assert_invalid(valid_kind(delivery={"mode": "run"}), "needs a tui")

    def test_goal_loop_false_needs_task_prefix(self) -> None:
        self.assert_invalid(valid_kind(goal_loop=False), "must start with TASK:")

    def test_bad_regex_fails(self) -> None:
        self.assert_invalid(valid_kind(compacting="("), "invalid regex")

    def test_schema_violation_fails(self) -> None:
        self.assert_invalid(valid_kind(delivery={"mode": "teleport"}), "agent kinds")

    def test_unknown_key_fails(self) -> None:
        self.assert_invalid(valid_kind(colour="red"), "additional property")

    def test_relaunch_command_is_refused_and_argument_templates_are_optional(self) -> None:
        self.assert_invalid(valid_kind(relaunch_command="herdr agent start"), "relaunch_command")
        kinds.validate_kinds({"agent_kinds": {"k": valid_kind(
            session_args=["--resume", "{session_uuid}"],
            setting_args={"model": ["--model", "{model}"], "effort": ["--effort", "{effort}"],
                          "backend": ["--backend", "{backend}"]},
            launch={"command": ["xorc"], "env": {"XDG_DATA_HOME": "{seat_dir}/data"}, "final_args": ["{home}"]},
            start_args=["--trust"],
        )}})
        self.assert_invalid(valid_kind(start_args=[""]), "start_args")


class OverrideTests(unittest.TestCase):
    def setUp(self) -> None:
        temp = make_temp_dir(self)
        self.root = make_work_root(temp)
        self.override = self.root / "agents" / "fleet-config.yaml"

    def load(self) -> dict:
        return kinds.load_kinds(workroot.config_for(NO_XDG_ENV, self.root, work_root=self.root).kinds)

    def test_override_replaces_one_key_and_keeps_the_rest(self) -> None:
        self.override.write_text("kinds:\n  claude:\n    compacting: 'Compacting'\n", encoding="utf-8")
        loaded = self.load()
        self.assertEqual(loaded["claude"]["compacting"], "Compacting")
        self.assertEqual(loaded["claude"]["state_field"], "agent_status")
        self.assertEqual(loaded["pi"], kinds.load_kinds(None)["pi"])

    def test_override_adds_a_new_kind(self) -> None:
        text = yamlio.dump_yaml({"kinds": {"mine": valid_kind()}})
        self.override.write_text(text, encoding="utf-8")
        self.assertIn("mine", self.load())

    def test_override_that_breaks_a_rule_fails(self) -> None:
        self.override.write_text("kinds:\n  codex:\n    stall_ignore: []\n", encoding="utf-8")
        with self.assertRaises(errors.FleetError):
            self.load()

    def test_override_kind_must_be_a_mapping(self) -> None:
        self.override.write_text("kinds:\n  codex: plain\n", encoding="utf-8")
        with self.assertRaises(errors.FleetError):
            self.load()

    def test_override_section_must_be_a_mapping(self) -> None:
        self.override.write_text("kinds:\n  - codex\n", encoding="utf-8")
        with self.assertRaises(errors.FleetError):
            self.load()

    def test_missing_override_uses_the_default(self) -> None:
        self.assertEqual(self.load(), kinds.load_kinds(None))


class WorkRootTests(unittest.TestCase):
    def setUp(self) -> None:
        self.base = make_temp_dir(self)
        self.root = make_work_root(self.base)

    def test_env_wins_over_walk_up(self) -> None:
        other = make_work_root(self.base / "other")
        found = workroot.resolve_work_root({**NO_XDG_ENV, "AGENT_WORK_ROOT": str(other)},
                                           self.root / "agents" / "coder")
        self.assertEqual(found, other.resolve())

    def test_env_without_agents_fails(self) -> None:
        with self.assertRaises(errors.FleetError):
            workroot.resolve_work_root({**NO_XDG_ENV, "AGENT_WORK_ROOT": str(self.base)}, self.root)

    def test_walk_up_from_home_and_from_repo_checkout(self) -> None:
        checkout = self.root / "repos" / "app" / "src"
        checkout.mkdir(parents=True)
        for start in (self.root / "agents" / "coder", checkout):
            self.assertEqual(workroot.resolve_work_root(NO_XDG_ENV, start), self.root.resolve())

    def test_failure_names_both_sources(self) -> None:
        with self.assertRaises(errors.FleetError) as caught:
            workroot.resolve_work_root(NO_XDG_ENV, self.base)
        self.assertIn("AGENT_WORK_ROOT", str(caught.exception))
        self.assertIn("agents/", str(caught.exception))


class PathAndNameTests(unittest.TestCase):
    def test_installed_tool_and_resolution(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            with self.assertRaises(errors.ConfigFatal) as caught:
                paths.resolve_tool(root, "herdr", "herdr_send.py")
            self.assertEqual(caught.exception.exit_code, 78)
            tool = paths.installed_tool(root, "herdr", "herdr_send.py")
            self.assertEqual(tool, root / "skills" / "herdr" / "scripts" / "herdr_send.py")
            tool.parent.mkdir(parents=True)
            tool.write_text("", encoding="utf-8")
            self.assertEqual(paths.resolve_tool(root, "herdr", "herdr_send.py"), tool.resolve())

    def test_agents_root_order(self) -> None:
        home = Path("/h")
        self.assertEqual(paths.agents_root({"AGENTS_HOME": "/a"}, home, Path("/o")), Path("/o"))
        self.assertEqual(paths.agents_root({"AGENTS_HOME": "/a"}, home), Path("/a"))
        self.assertEqual(paths.agents_root({}, home), SKILL.parent.parent)
        with tempfile.TemporaryDirectory() as tmp, mock.patch.object(paths, "OWN_ROOT", Path(tmp)):
            self.assertEqual(paths.agents_root({"AGENTS_HOME": ""}, home), Path("/h/.agents"))

    def test_xdg_dirs(self) -> None:
        home = Path("/h")
        self.assertEqual(paths.config_dir({}, home, "f"), Path("/h/.config/agent-fleet/fleets/f"))
        self.assertEqual(paths.state_dir({}, home, "f"), Path("/h/.local/state/fleet-monitor/f"))
        env = {"XDG_CONFIG_HOME": "/c", "XDG_STATE_HOME": "/s"}
        self.assertEqual(paths.config_dir(env, home, "f"), Path("/c/agent-fleet/fleets/f"))
        self.assertEqual(paths.state_dir(env, home, "f"), Path("/s/fleet-monitor/f"))
        self.assertEqual(paths.state_dir({"XDG_STATE_HOME": " "}, home, "f"), Path("/h/.local/state/fleet-monitor/f"))

    def test_safe_names_follow_the_fleet_name_rule(self) -> None:
        for good in ("captain", "a", "coder-1", "x_y"):
            self.assertTrue(names.is_safe_name(good))
        for bad in ("", "Captain", "1a", "a b", "a;rm", "a" * 33):
            self.assertFalse(names.is_safe_name(bad))
        self.assertEqual(names.require_name("fleet", "ok"), "ok")
        with self.assertRaises(errors.FleetError):
            names.require_name("fleet", "Bad")

    def test_fleet_from_flag_or_environment(self) -> None:
        self.assertEqual(names.require_fleet("a", {"FLEET_MONITOR_FLEET": "b"}), "a")
        self.assertEqual(names.require_fleet(None, {"FLEET_MONITOR_FLEET": "b"}), "b")
        with self.assertRaisesRegex(errors.FleetError, "pass --fleet or set FLEET_MONITOR_FLEET"):
            names.require_fleet(None, {})
        with self.assertRaisesRegex(errors.FleetError, "must match"):
            names.require_fleet("Bad", {})


class PackageTests(unittest.TestCase):
    def test_reimport_keeps_one_lib_path_entry(self) -> None:
        package = importlib.import_module("agent_fleet_lib")
        herdr_entries = package.sys.path.count(str(package._HERDR_SCRIPTS))
        importlib.reload(package)
        self.assertEqual(package.sys.path.count(str(package._LIB)), 1)
        self.assertGreaterEqual(herdr_entries, 1)
        self.assertEqual(package.sys.path.count(str(package._HERDR_SCRIPTS)), herdr_entries)


class YamlIoTests(unittest.TestCase):
    def setUp(self) -> None:
        self.dir = make_temp_dir(self)

    def test_atomic_write_and_load_round_trip(self) -> None:
        path = self.dir / "sub" / "x.yaml"
        yamlio.atomic_write(path, yamlio.dump_yaml({"a": [1, 2]}))
        self.assertEqual(yamlio.plain(yamlio.load_mapping(path)), {"a": [1, 2]})

    def test_load_errors(self) -> None:
        (self.dir / "bad.yaml").write_text("a: [1\n", encoding="utf-8")
        (self.dir / "list.yaml").write_text("- 1\n", encoding="utf-8")
        (self.dir / "empty.yaml").write_text("", encoding="utf-8")
        (self.dir / "bad.json").write_text("{", encoding="utf-8")
        (self.dir / "list.json").write_text("[]", encoding="utf-8")
        self.assertEqual(yamlio.load_mapping(self.dir / "empty.yaml"), {})
        for call, name in ((yamlio.load_mapping, "missing.yaml"), (yamlio.load_mapping, "bad.yaml"),
                           (yamlio.load_mapping, "list.yaml"), (yamlio.load_json, "missing.json"),
                           (yamlio.load_json, "bad.json"), (yamlio.load_json, "list.json")):
            with self.assertRaises(errors.FleetError):
                call(self.dir / name)

    def test_atomic_write_failure_cleans_up(self) -> None:
        target = self.dir / "dir_target"
        target.mkdir()
        (target / "child").write_text("x", encoding="utf-8")
        with self.assertRaises(errors.FleetError):
            yamlio.atomic_write(target, "text")
        self.assertEqual([p.name for p in self.dir.iterdir() if p.name.startswith(".")], [])


if __name__ == "__main__":
    unittest.main()

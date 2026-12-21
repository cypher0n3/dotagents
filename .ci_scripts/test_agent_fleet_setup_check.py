#!/usr/bin/env python3
"""Tests for fleet_setup_check.py (spec: docs/specs/fleet-setup-check.md)."""

from __future__ import annotations

import contextlib
import io
import json
import shutil
import unittest
from pathlib import Path
from unittest import mock

from agent_fleet_test_support import agent, agent_list_json, lib, run_script
from agent_fleet_setup_support import CONFIG, World, findings, item, yaml_lite
from scratch_env import make_temp_dir


class SetupCheckTest(unittest.TestCase):

    def setUp(self) -> None:
        temp = make_temp_dir(self)
        self.world = World(temp)

    def test_clean_fleet_exits_zero(self) -> None:
        code, document, lines, _ = self.world.run("--fleet", "demo")
        self.assertEqual(findings(document), [])
        self.assertEqual(code, 0)
        self.assertEqual(lines[-1], "Summary: 0 errors in 0 checks; 0 error lines above")
        self.assertEqual(document["work_root"], str(self.world.root.resolve()))
        self.assertEqual(item(document, "agent-homes", "builder2")["status"], "present")
        self.assertIn("lane builders, from the folder", item(document, "agent-homes", "builder2")["detail"])

    def test_selected_custom_layout_is_used_for_homes_inboxes_and_records(self) -> None:
        team = self.world.agents / "team"
        team.mkdir()
        homes = team / "homes"
        homes.mkdir()
        for folder in list(self.world.agents.iterdir()):
            if folder != team:
                folder.rename((team if folder.name == "_data" else homes) / folder.name)
        selected = self.world.write_config(CONFIG + 'root: agents/team\nlayout:\n'
                                           '  agents_file: "{root}/homes/{name}/AGENTS.md"\n'
                                           '  inbox: "{root}/homes/{name}/messages/"\n', "selected.yaml")
        for relative in ("captain", "envoy", "+builders/builder1", "+builders/builder2"):
            home = homes / relative
            (home / "_inbox").rename(home / "messages")
        code, document, _, err = self.world.run("--config", str(selected), "--fleet", "demo")
        relevant = [entry for entry in document.get("items", []) if entry["area"] in
                    ("work-root", "agent-homes", "inboxes", "task-board", "decision-log", "work-log")]
        self.assertTrue(relevant, err)
        self.assertTrue(all(entry["status"] in ("present", "info") for entry in relevant), relevant)
        self.assertEqual(code, 0, findings(document))
        self.assertFalse((self.world.agents / "_data").exists())
        self.assertFalse((homes / "captain" / "_inbox").exists())

    def test_invalid_templates_stop_setup_before_creating_directories(self) -> None:
        cases = (
            ({"inbox": "{root}/{name}/{box}/"}, "{box}"),
            ({"agents_file": "{root}/{name}/{box}/AGENTS.md"}, "{box}"),
            ({"agents_file": "{root}/fixed/AGENTS.md"}, "exactly one"),
            ({"inbox": "{root}/../../escape/"}, "escapes the work root"),
        )
        for templates, diagnostic in cases:
            for flags in (("--dry-run",), ()):
                with self.subTest(templates=templates, flags=flags):
                    self.world.write_config(CONFIG + yaml_lite.dumps({"layout": templates}))
                    before = {path for path in self.world.base.rglob("*") if path.is_dir()}
                    code, _, _, err = self.world.run("--fleet", "demo", *flags)
                    after = {path for path in self.world.base.rglob("*") if path.is_dir()}
                    self.assertEqual(after, before, "invalid templates created directories")
                    self.assertEqual(code, 1, err)
                    self.assertIn("Error:", err)
                    self.assertIn(diagnostic, err)

    def test_explicit_legacy_kinds_file_is_refused_before_any_creation(self) -> None:
        path = self.world.write_config("agent_kinds: {}\n", "agent-kinds.yaml")
        before = {folder for folder in self.world.base.rglob("*") if folder.is_dir()}
        code, document, _, err = self.world.run("--config", str(path), "--fleet", "demo")
        self.assertEqual((code, document), (1, {}))
        self.assertIn("Error:", err)
        self.assertIn("move", err)
        self.assertIn("fleet-config.yaml", err)
        self.assertEqual({folder for folder in self.world.base.rglob("*") if folder.is_dir()}, before)

    def test_by_default_only_findings_are_listed_and_fine_items_counted(self) -> None:
        self.world.write_config(CONFIG.replace("lane: builders", "lane: testers"))
        code, document, lines, _ = self.world.run("--fleet", "demo", all_items=False)
        self.assertEqual(code, 3)
        self.assertEqual([f"{e['area']}/{e['id']}" for e in document["items"]], ["agent-homes/builder1"])
        _, everything, _, _ = self.world.run("--fleet", "demo")
        fine = [e["status"] for e in everything["items"] if e["status"] not in ("missing", "wrong")]
        self.assertEqual(document["fine"], {status: fine.count(status) for status in dict.fromkeys(fine)})
        self.assertEqual(lines[-1], "Summary: 1 errors in 1 checks; 1 error lines above; "
                                    f"{len(fine)} fine items not listed; rerun with --all")

    def test_all_and_full_list_findings_before_fine_items(self) -> None:
        self.world.write_config(CONFIG.replace("lane: builders", "lane: testers"))
        for switch in ("--all", "--full"):
            with self.subTest(switch=switch):
                _, document, lines, _ = self.world.run("--fleet", "demo", switch, all_items=False)
                self.assertEqual(document["items"][0]["id"], "builder1")
                self.assertGreater(len(document["items"]), 1)
                self.assertEqual(lines[-1], "Summary: 1 errors in 1 checks; 1 error lines above")

    def test_items_keep_the_area_order(self) -> None:
        _, document, _, _ = self.world.run("--fleet", "demo")
        areas = list(dict.fromkeys(entry["area"] for entry in document["items"]))
        self.assertEqual(areas, ["herdr", "agent-clis", "names", "config", "work-root", "agent-homes", "inboxes",
                                 "task-board", "decision-log", "work-log", "daemon", "skills-sync", "envoy"])

    def test_missing_inbox_is_created_with_a_note(self) -> None:
        inbox = self.world.agents / "+builders" / "builder2" / "_inbox"
        (inbox / "read").rmdir()
        (inbox / ".gitignore").unlink()
        inbox.rmdir()
        code, document, _, _ = self.world.run("--fleet", "demo")
        self.assertEqual(code, 0)
        self.assertTrue((inbox / "read").is_dir())
        self.assertEqual(document["notes"], ["Note: created agents/+builders/builder2/_inbox/",
                                             "Note: created agents/+builders/builder2/_inbox/read/",
                                             "Note: created agents/+builders/builder2/_inbox/.gitignore"])

    def test_dry_run_creates_nothing_and_reports_the_step(self) -> None:
        inbox = self.world.agents / "captain" / "_inbox"
        (inbox / "read").rmdir()
        code, document, lines, _ = self.world.run("--fleet", "demo", "--dry-run")
        self.assertEqual(code, 3)
        self.assertFalse((inbox / "read").exists())
        self.assertEqual(document["notes"], ["Note: would create agents/captain/_inbox/read/"])
        self.assertIn("error: [inboxes] captain: inbox agents/captain/_inbox/read/ is missing", lines)

    def test_no_inbox_for_a_folder_with_no_map_entry(self) -> None:
        stray = self.world.agents / "+builders" / "ghost"
        stray.mkdir()
        code, document, _, _ = self.world.run("--fleet", "demo")
        self.assertEqual(code, 3)
        self.assertFalse((stray / "_inbox").exists())
        self.assertEqual(item(document, "agent-homes", "folder-ghost")["status"], "wrong")

    def test_lane_key_must_match_the_folder(self) -> None:
        self.world.write_config(CONFIG.replace("lane: builders", "lane: testers"))
        _, document, _, _ = self.world.run("--fleet", "demo")
        self.assertEqual(findings(document), ["agent-homes/builder1"])
        self.assertIn("lane: testers", item(document, "agent-homes", "builder1")["detail"])

    def test_lane_name_equal_to_an_agent_name_is_wrong(self) -> None:
        self.world.write_config(CONFIG + "  builders:\n    purpose: Builds.\n    kind: claude\n")
        (self.world.agents / "builders" / "_inbox" / "read").mkdir(parents=True)
        _, document, _, _ = self.world.run("--fleet", "demo")
        self.assertEqual(item(document, "agent-homes", "lane-builders")["status"], "wrong")
        self.assertIn("lane 'builders' conflicts with agent 'builders'",
                      item(document, "agent-homes", "lane-builders")["detail"])

    def test_peers_of_a_lane_name_one_captain(self) -> None:
        self.world.write_config(CONFIG.replace("    kind: claude\n    captain: captain", "    kind: claude\n"
                                               "    captain: envoy"))
        _, document, _, _ = self.world.run("--fleet", "demo")
        self.assertIn("agent-homes/lane-builders", findings(document))

    def test_missing_agent_folder_is_a_step(self) -> None:
        self.world.write_config(CONFIG + "  reviewer:\n    kind: claude\n")
        _, document, _, _ = self.world.run("--fleet", "demo", "--dry-run")
        entry = item(document, "agent-homes", "reviewer")
        self.assertEqual(entry["status"], "missing")
        self.assertIn("(recommended)", entry["step"]["options"]["A"])

    def test_unsafe_names_and_lanes_are_refused_and_never_created(self) -> None:
        for extra in ('  "../../escaped":\n    kind: claude\n', '  "a/b":\n    kind: claude\n',
                      f'  "{self.world.base}/abs":\n    kind: claude\n',
                      "  rogue:\n    lane: ../../lanex\n    kind: claude\n"):
            with self.subTest(extra=extra):
                self.world.write_config(CONFIG + extra)
                code, document, _, _ = self.world.run("--fleet", "demo")
                self.assertEqual(code, 3)
                self.assertEqual(item(document, "config", "names")["status"], "wrong")
                self.assertFalse(any(e["id"] in ("../../escaped", "a/b", "rogue") for e in document["items"]
                                     if e["area"] != "config"))
                self.assertEqual(sorted(p.name for p in self.world.base.iterdir()), ["home", "work"]
                                 if (self.world.base / "home").exists() else ["work"])
                self.assertFalse((self.world.root / "lanex").exists())

    def _assert_inbox_refused(self) -> None:
        code, document, _, _ = self.world.run("--fleet", "demo")
        entry = item(document, "inboxes", "captain")
        self.assertEqual((code, entry["status"]), (3, "wrong"))
        self.assertIn("refused", entry["detail"])

    def test_symlinked_inbox_outside_agents_is_refused(self) -> None:
        inbox = self.world.agents / "captain" / "_inbox"
        shutil.rmtree(inbox)
        outside = self.world.base / "outside"
        outside.mkdir()
        inbox.symlink_to(outside, target_is_directory=True)
        self._assert_inbox_refused()
        self.assertEqual(list(outside.iterdir()), [])

    def test_symlinked_read_folder_outside_agents_is_refused(self) -> None:
        read = self.world.agents / "captain" / "_inbox" / "read"
        read.rmdir()
        outside = self.world.base / "outside"
        read.symlink_to(outside, target_is_directory=True)
        self._assert_inbox_refused()
        self.assertFalse(outside.exists())

    def test_missing_known_home_and_inbox_are_created(self) -> None:
        self.world.write_config(CONFIG + "  reviewer:\n    role: reviewer\n    purpose: Reviews.\n    kind: claude\n")
        code, document, _, err = self.world.run("--fleet", "demo")
        self.assertEqual(code, 0, err)
        home = self.world.agents / "reviewer"
        self.assertTrue(home.is_dir())
        self.assertTrue((home / "_inbox" / "read").is_dir())
        self.assertEqual((home / "_inbox" / ".gitignore").read_text(), "*\n")
        self.assertEqual(item(document, "agent-homes", "reviewer")["status"], "present")
        self.assertEqual(item(document, "inboxes", "reviewer")["status"], "present")

    def test_existing_inbox_missing_parts_is_completed(self) -> None:
        inbox = self.world.agents / "captain" / "_inbox"
        (inbox / "read").rmdir()
        (inbox / ".gitignore").unlink(missing_ok=True)
        code, document, _, err = self.world.run("--fleet", "demo")
        self.assertEqual(code, 0, err)
        self.assertTrue((inbox / "read").is_dir())
        self.assertEqual((inbox / ".gitignore").read_text(), "*\n")
        self.assertEqual(item(document, "inboxes", "captain")["status"], "present")

    def test_no_configuration_is_missing_with_a_step(self) -> None:
        (self.world.agents / "fleet-config.yaml").unlink()
        code, document, _, _ = self.world.run("--fleet", "demo")
        self.assertEqual(code, 3)
        entry = item(document, "config", "config-file")
        self.assertEqual(entry["status"], "missing")
        self.assertIn("Per-user", entry["step"]["options"]["A"])

    def test_per_user_file_wins_and_the_tracked_one_is_reported(self) -> None:
        user = Path(self.world.env["XDG_CONFIG_HOME"]) / "agent-fleet" / "fleet-config.yaml"
        user.parent.mkdir(parents=True)
        user.write_text(CONFIG, encoding="utf-8")
        _, document, _, _ = self.world.run("--fleet", "demo")
        self.assertIn(str(user), item(document, "config", "config-file")["detail"])
        self.assertEqual(item(document, "config", "tracked-ignored")["status"], "wrong")

    def test_tracked_fleet_config_and_fleets_together_are_wrong(self) -> None:
        self.world.write_config("fleets:\n  demo:\n" + "".join(f"  {line}\n" for line in CONFIG.splitlines()),
                                "agents/fleets.yaml")
        _, document, _, _ = self.world.run("--fleet", "demo")
        self.assertEqual(item(document, "config", "both-files")["status"], "wrong")

    def test_fleets_file_picks_the_named_fleet(self) -> None:
        (self.world.agents / "fleet-config.yaml").unlink()
        body = "".join(f"    {line}\n" for line in CONFIG.splitlines())
        self.world.write_config(f"fleets:\n  demo:\n{body}  other:\n    agents: {{}}\n", "agents/fleets.yaml")
        code, document, _, _ = self.world.run("--fleet", "demo")
        self.assertEqual(code, 0, findings(document))
        code, _, _, err = self.world.run()
        self.assertEqual(code, 2)
        self.assertIn("demo, other", err)

    def test_fleets_file_with_one_fleet_needs_no_name(self) -> None:
        (self.world.agents / "fleet-config.yaml").unlink()
        body = "".join(f"    {line}\n" for line in CONFIG.splitlines())
        self.world.write_config(f"fleets:\n  demo:\n{body}", "agents/fleets.yaml")
        code, document, _, err = self.world.run()
        self.assertEqual(document["fleet"], "demo")
        self.assertIn("Note: defaulted --fleet to demo", err)
        self.assertEqual(code, 0, findings(document))

    def test_old_places_are_reported(self) -> None:
        self.world.write_config("agents: {}\n", "agent_files/fleet-config.yaml")
        _, document, _, _ = self.world.run("--fleet", "demo")
        self.assertEqual(item(document, "config", "old-place")["status"], "wrong")

    def test_unknown_key_and_other_fleet_are_wrong(self) -> None:
        self.world.write_config(CONFIG + "fleet: other\nbogus: 1\n")
        _, document, _, _ = self.world.run("--fleet", "demo")
        self.assertIn("config/schema", findings(document))
        self.assertIn("config/fleet-name", findings(document))

    def test_unparsable_configuration_exits_one(self) -> None:
        self.world.write_config("agents: [\n")
        code, _, _, err = self.world.run("--fleet", "demo")
        self.assertEqual(code, 1)
        self.assertIn("Error:", err)

    def test_no_work_root_exits_one(self) -> None:
        outside = self.world.base / "elsewhere"
        outside.mkdir()
        code, _, _, err = self.world.run("--fleet", "demo", cwd=outside)
        self.assertEqual(code, 1)
        self.assertIn("no work root", err)

    def test_work_root_found_from_inside_an_agent_folder(self) -> None:
        code, document, _, _ = self.world.run("--fleet", "demo", cwd=self.world.agents / "captain")
        self.assertEqual((code, document["work_root"]), (0, str(self.world.root.resolve())))

    def test_usage_error_exits_two(self) -> None:
        err = io.StringIO()
        with contextlib.redirect_stderr(err):
            code, _, _, _ = self.world.run("--bogus")
        self.assertEqual(code, 2)
        self.assertIn("fleet_setup_check.py", err.getvalue())

    def test_herdr_missing_and_failing(self) -> None:
        self.world.on_path.discard("herdr")
        _, document, _, _ = self.world.run("--fleet", "demo")
        self.assertEqual(item(document, "herdr", "herdr-installed")["status"], "missing")
        self.world.on_path.add("herdr")
        self.world.herdr.answers[("agent", "list")] = lib("herdr").HerdrUnavailable("connection refused")
        _, document, _, _ = self.world.run("--fleet", "demo")
        self.assertEqual(item(document, "herdr", "herdr-running")["status"], "wrong")

    def test_ephemeral_seat_is_information(self) -> None:
        self.world.herdr.answers[("agent", "list")] = agent_list_json(agent("w:2", "pi-scratch", "pi"))
        self.world.herdr.answers[("workspace", "list")] = json.dumps(
            {"result": {"workspaces": [{"workspace_id": "w", "label": "demo"}]}})
        code, document, _, _ = self.world.run("--fleet", "demo")
        entry = item(document, "herdr", "seat-pi-scratch")
        self.assertEqual((code, entry["status"]), (0, "info"))
        self.assertIn("pane w:2", entry["detail"])

    def test_agent_cli_missing_and_unknown_kind(self) -> None:
        self.world.on_path.discard("codex")
        self.world.write_config(CONFIG.replace("kind: codex", "kind: codex\n    model: x") + "  odd:\n    kind: nope\n")
        (self.world.agents / "odd").mkdir()
        _, document, _, _ = self.world.run("--fleet", "demo")
        self.assertEqual(item(document, "agent-clis", "builder1")["status"], "missing")
        self.assertEqual(item(document, "agent-clis", "odd")["status"], "wrong")

    def test_unknown_role_and_missing_captain(self) -> None:
        self.world.write_config(CONFIG.replace("role: captain", "role: chief"))
        _, document, _, _ = self.world.run("--fleet", "demo")
        self.assertEqual(item(document, "names", "role-captain")["status"], "wrong")
        self.assertEqual(item(document, "names", "captain")["status"], "missing")

    def test_admiral_acts_as_captain_when_there_is_none(self) -> None:
        self.world.write_config(CONFIG.replace("  captain:\n    role: captain\n", "  flagship:\n    role: admiral\n"))
        _, document, _, _ = self.world.run("--fleet", "demo")
        entry = item(document, "names", "captain")
        self.assertEqual(entry["status"], "present")
        self.assertIn("admiral flagship acts as captain", entry["detail"])

    def test_missing_captain_names_both_options(self) -> None:
        self.world.write_config(CONFIG.replace("role: captain", "role: chief"))
        _, document, _, _ = self.world.run("--fleet", "demo")
        entry = item(document, "names", "captain")
        self.assertEqual(entry["status"], "missing")
        self.assertIn("role captain", entry["detail"])
        self.assertIn("role admiral", entry["detail"])

    def test_project_role_is_accepted(self) -> None:
        self.world.write_config(CONFIG.replace("role: captain", "role: chief")
                                + "roles:\n  chief:\n    purpose: Leads project work.\n"
                                "    subagent: null\n    dispatched: false\n")
        _, document, _, _ = self.world.run("--fleet", "demo")
        self.assertNotIn("names/role-captain", findings(document))
        self.assertNotIn("config/schema", findings(document))

    def test_captain_found_by_default_name(self) -> None:
        self.world.write_config(CONFIG.replace("    role: captain\n", "").replace("    role: envoy\n", "").replace(
            "    role: builder\n", ""))
        code, document, _, _ = self.world.run("--fleet", "demo")
        self.assertEqual(code, 3)
        self.assertEqual(item(document, "names", "captain")["status"], "present")
        self.assertEqual(item(document, "envoy", "envoy-agent")["status"], "present")

    def test_envoy_missing_and_declined(self) -> None:
        text = CONFIG.replace("  envoy:\n    role: envoy\n    purpose: Reports.\n    kind: claude\n", "")
        self.world.write_config(text)
        _, document, _, _ = self.world.run("--fleet", "demo")
        entry = item(document, "envoy", "envoy-agent")
        self.assertEqual(entry["status"], "missing")
        self.assertEqual(sorted(entry["step"]["options"]), ["A", "B"])
        self.world.write_config(text + "setup:\n  envoy: declined\n")
        _, document, _, _ = self.world.run("--fleet", "demo")
        self.assertEqual(item(document, "envoy", "envoy-agent")["status"], "present")

    def test_task_board_and_decision_log(self) -> None:
        data = self.world.agents / "_data"
        (data / "todos.yaml").write_text("todos: 3\n", encoding="utf-8")
        (data / "decisions.yaml").write_text("open: []\n", encoding="utf-8")
        _, document, _, _ = self.world.run("--fleet", "demo")
        self.assertEqual(item(document, "task-board", "todos")["status"], "wrong")
        self.assertEqual(item(document, "decision-log", "decisions")["status"], "wrong")
        (data / "todos.yaml").unlink()
        (data / "decisions.yaml").unlink()
        _, document, _, _ = self.world.run("--fleet", "demo")
        self.assertEqual(item(document, "task-board", "todos")["status"], "missing")
        self.assertEqual(item(document, "decision-log", "decisions")["status"], "missing")

    def test_decision_log_without_the_skill_is_information(self) -> None:
        self.world.env["AGENTS_HOME"] = str(self.world.base / "nowhere")
        _, document, _, _ = self.world.run("--fleet", "demo")
        self.assertEqual(item(document, "decision-log", "decisions")["status"], "info")

    def test_missing_decision_log_without_the_skill_is_information(self) -> None:
        self.world.env["AGENTS_HOME"] = str(self.world.base / "nowhere")
        path = self.world.agents / "_data" / "decisions.yaml"
        path.unlink()
        code, document, _, _ = self.world.run("--fleet", "demo")
        finding = item(document, "decision-log", "decisions")
        self.assertEqual(finding["status"], "info")
        self.assertIn("not installed", finding["detail"])
        self.assertNotIn("step", finding)
        self.assertEqual(code, 0)
        self.assertFalse(path.exists())

    def test_work_log_root(self) -> None:
        root = self.world.agents / "_data" / "worklog"
        (root / "2026-12-usnyc").mkdir(parents=True)
        (root / "2026-12-usnyc" / "2026-12-17.yaml").write_text("meta: {}\n", encoding="utf-8")
        _, document, _, _ = self.world.run("--fleet", "demo")
        self.assertEqual(item(document, "work-log", "root-file")["status"], "wrong")
        (root / "work-log.yaml").write_text("timezone: Mars/Olympus\n", encoding="utf-8")
        _, document, _, _ = self.world.run("--fleet", "demo")
        self.assertEqual(item(document, "work-log", "root-file")["status"], "wrong")
        (root / "work-log.yaml").write_text("timezone: America/New_York\n", encoding="utf-8")
        _, document, _, _ = self.world.run("--fleet", "demo")
        self.assertEqual(item(document, "work-log", "root-file")["status"], "present")

    def test_daemon_states(self) -> None:
        self.world.units = {"is-enabled": "disabled", "is-active": "inactive"}
        _, document, _, _ = self.world.run("--fleet", "demo")
        entry = item(document, "daemon", "fleet-monitor")
        self.assertEqual(entry["status"], "missing")
        self.assertIn("fleet-monitor@demo.service", entry["detail"])
        self.world.units = {"is-enabled": "enabled", "is-active": "failed"}
        _, document, _, _ = self.world.run("--fleet", "demo")
        self.assertEqual(item(document, "daemon", "fleet-monitor")["status"], "wrong")

    def test_boot_order_cycle_is_wrong_and_names_the_unit_and_fix(self) -> None:
        self.world.units = {"is-enabled": "enabled", "is-active": "active", "verify": (
            "default.target: Found ordering cycle on fleet-monitor@demo.service/start\n"
            "default.target: Found dependency on herdr.service/start\n"
            "default.target: Found dependency on default.target/start\n"
            "default.target: Job fleet-monitor@demo.service/start deleted to break ordering cycle")}
        _, document, _, _ = self.world.run("--fleet", "demo")
        entry = item(document, "daemon", "boot-order")
        self.assertEqual(entry["status"], "wrong")
        self.assertIn("herdr.service", entry["detail"])
        self.assertIn("fleet-monitor@demo.service", entry["detail"])
        self.assertIn("After=default.target", entry["detail"])

    def test_boot_order_without_a_cycle_is_present(self) -> None:
        self.world.units = {"is-enabled": "enabled", "is-active": "active", "verify": ""}
        _, document, _, _ = self.world.run("--fleet", "demo")
        self.assertEqual(item(document, "daemon", "boot-order")["status"], "present")

    def test_boot_order_is_not_applicable_without_systemd(self) -> None:
        calls: list[list[str]] = []
        for system, code in (("Darwin", 0), ("Linux", 127)):
            with self.subTest(system=system):
                report = lib("setup_report").Report()

                def run(argv: list[str], code: int = code) -> tuple[int, str, str]:
                    calls.append(argv)
                    return code, "", ""
                lib("setup_agents").check_boot_order(system, run, "demo", report)
                entry = item({"items": report.items}, "daemon", "boot-order")
                self.assertEqual(entry["status"], "info")
                self.assertIn("not applicable", entry["detail"])
        self.assertEqual([argv[0] for argv in calls], ["systemd-analyze"])

    def test_daemon_needs_a_fleet_name(self) -> None:
        code, document, _, _ = self.world.run()
        self.assertEqual(code, 3)
        self.assertEqual(item(document, "daemon", "fleet-monitor")["status"], "missing")

    def test_submodules_without_a_meta_block_ask_for_one(self) -> None:
        (self.world.root / ".gitmodules").write_text("", encoding="utf-8")
        code, document, _, _ = self.world.run("--fleet", "demo")
        entry = item(document, "meta", "meta-block")
        self.assertEqual((code, entry["status"]), (3, "missing"))
        self.assertIn("question", entry["step"])

    def test_no_meta_area_without_submodules_or_meta_block(self) -> None:
        _, document, _, _ = self.world.run("--fleet", "demo")
        self.assertEqual([entry for entry in document["items"] if entry["area"] == "meta"], [])

    def test_work_root_without_data_folder(self) -> None:
        for path in sorted((self.world.agents / "_data").rglob("*"), reverse=True):
            path.unlink()
        (self.world.agents / "_data").rmdir()
        _, document, lines, _ = self.world.run("--fleet", "demo")
        self.assertEqual(item(document, "work-root", "data-folder")["status"], "missing")
        self.assertTrue(lines[-1].startswith("Summary: "))
        self.assertIn("error: [work-root] data-folder: agents/_data/ is missing", lines)

    def test_entry_script_reports_usage_errors(self) -> None:
        code, _, err = run_script("fleet_setup_check.py", ["--bogus"], self.world.env, self.world.root)
        self.assertEqual(code, 2)
        self.assertIn("usage", err)


class LegacyDiscoveryTests(unittest.TestCase):
    def setUp(self):
        temp = make_temp_dir(self)
        self.world = World(temp)

    def test_discovered_legacy_files_are_refused_before_repairs_or_registration(self) -> None:
        for root, legacy in (("agents", "agent-kinds.yaml"),
                             ("agents", "agents/agent-kinds.yaml"),
                             ("agents/team", "agents/team/agent-kinds.yaml")):
            for flags in ((), ("--dry-run",)):
                with self.subTest(root=root, legacy=legacy, flags=flags):
                    config = self.world.write_config(CONFIG + f"root: {root}\n")
                    old = self.world.write_config("agent_kinds: {}\n", legacy)
                    before = {path: path.read_bytes() if path.is_file() else None
                              for path in self.world.base.rglob("*")}
                    code, document, _, err = self.world.run("--fleet", "demo", *flags)
                    self.assertEqual((code, document), (1, {}), err)
                    self.assertIn("Error: legacy", err)
                    self.assertIn(str(old), err)
                    self.assertIn("move its agent_kinds map into kinds in fleet-config.yaml", err)
                    self.assertEqual({path: path.read_bytes() if path.is_file() else None
                                      for path in self.world.base.rglob("*")}, before)
                    old.unlink()
                    config.write_text(CONFIG, encoding="utf-8")


class ZoneProblemTests(unittest.TestCase):
    def test_a_zone_lookup_os_error_is_reported_as_an_unknown_zone(self) -> None:
        # Python 3.13's tzdata fallback opens a directory key such as "Europe" and raises IsADirectoryError.
        records = lib("setup_records")
        root_file = make_temp_dir(self) / "root.yaml"
        root_file.write_text("timezone: Europe\n", encoding="utf-8")
        with mock.patch.object(records, "ZoneInfo", side_effect=IsADirectoryError(21, "Is a directory")):
            self.assertIn("not a known IANA zone", records._zone_problem(root_file))


if __name__ == "__main__":
    unittest.main()

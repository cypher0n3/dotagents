#!/usr/bin/env python3
"""Setup questions expose the complete role catalog and keep names separate."""

from __future__ import annotations

import io
import tempfile
import unittest
from pathlib import Path

from agent_fleet_test_support import agent, agent_list_json, lib
import agent_fleet_setup_support as setup_support
from yaml_lite_test_support import import_lib

setup_agents = lib("setup_agents")
settings_mod = lib("setup_config")
report_mod = lib("setup_report")
roles = import_lib("fleet_config")


class SetupRoleTests(unittest.TestCase):
    def test_detected_agent_question_lists_every_role_and_purpose(self) -> None:
        settings = settings_mod.Settings("demo", agents={"Ada": {"kind": "codex", "lifetime": "persistent"}})
        report = report_mod.Report()
        setup_agents.check_names(settings, report)
        question = next(item["step"] for item in report.items if item["id"] == "role-Ada")
        options = list(question["options"].values())
        for name, spec in roles.load_roles(None).items():
            self.assertTrue(any(name in option and spec["purpose"] in option for option in options), name)
        self.assertIn("name", question["question"].lower())

    def test_default_persistent_agent_without_role_needs_a_question(self) -> None:
        settings = settings_mod.Settings("demo", agents={"Ada": {"kind": "codex"}})
        report = report_mod.Report()
        setup_agents.check_names(settings, report)
        self.assertTrue(any(item["id"] == "role-Ada" for item in report.items))

    def test_legacy_captain_and_envoy_names_keep_their_fallback(self) -> None:
        settings = settings_mod.Settings("demo", agents={"Captain": {"kind": "codex"}, "Envoy": {"kind": "pi"}},
                                         relays=[])
        report = report_mod.Report()
        setup_agents.check_names(settings, report)
        setup_agents.check_envoy(settings, report)
        self.assertFalse(report.has_findings())

    def test_project_roles_are_not_truncated_after_the_first_alphabet(self) -> None:
        project = {f"custom{number}": {"purpose": f"Handles project work {number}.", "subagent": None,
                                       "dispatched": False} for number in range(15)}
        settings = settings_mod.Settings("demo", agents={"Ada": {"kind": "codex"}}, roles=project)
        report = report_mod.Report()
        setup_agents.check_names(settings, report)
        options = next(item["step"]["options"] for item in report.items if item["id"] == "role-Ada")
        self.assertGreater(len(options), 26)
        self.assertEqual(len(options), len(roles.load_roles(None)) + len(project))
        self.assertIn("custom14", list(options.values())[-1])
        self.assertEqual(len(list(options)[-1]), 2)

    def test_per_user_project_role_uses_the_work_roots_agent_definition(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            base = Path(temporary)
            work = base / "work"
            (work / "agents").mkdir(parents=True)
            definitions = work / ".claude" / "agents"
            definitions.mkdir(parents=True)
            (definitions / "auditor.md").write_text("Project auditor.", encoding="utf-8")
            config = base / "config" / "agent-fleet" / "fleet-config.yaml"
            config.parent.mkdir(parents=True)
            config.write_text("agents:\n  Ada:\n    purpose: Audits.\n    kind: codex\n    role: auditor\n"
                              "roles:\n  auditor:\n    purpose: Audits.\n    subagent: auditor\n    dispatched: true\n",
                              encoding="utf-8")
            report = report_mod.Report()
            settings_mod.check_config({"XDG_CONFIG_HOME": str(base / "config")}, work, named=None, fleet="demo",
                                      report=report, err=io.StringIO())
            self.assertFalse(any(item["id"] == "schema" for item in report.items), report.items)

    def test_unregistered_seat_information_names_its_fleet(self) -> None:
        settings = settings_mod.Settings("demo")
        report = report_mod.Report()
        setup_agents.check_herdr(lambda _argv: agent_list_json(agent("w1:p2", "pi-unit1")),
                                 lambda _command: "/bin/herdr", settings, report, workers={"w1"})
        detail = next(item["detail"] for item in report.items if item["id"] == "seat-pi-unit1")
        self.assertIn("fleet demo", detail)
        self.assertIn("ephemeral", detail)

    def test_setup_reports_peers_with_different_roles(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            world = setup_support.World(Path(temporary))
            world.write_config(setup_support.CONFIG.replace("builder2:\n    role: builder",
                                                            "builder2:\n    role: reviewer"))
            _code, document, _lines, _err = world.run("--fleet", "demo")
            finding = setup_support.item(document, "agent-homes", "lane-builders")
            self.assertEqual(finding["status"], "wrong")
            self.assertIn("role", finding["detail"])

    def test_name_repair_collision_is_collected_without_stopping_other_checks(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            world = setup_support.World(Path(temporary))
            text = (setup_support.CONFIG + "  A@da:\n    role: builder\n    purpose: Builds.\n    kind: codex\n"
                    "  a_da:\n    role: builder\n    purpose: Builds.\n    kind: codex\n")
            world.write_config(text)
            code, document, _lines, _err = world.run("--fleet", "demo")
            self.assertEqual(code, 3)
            self.assertTrue(any(item["area"] == "daemon" for item in document["items"]))
            self.assertTrue(any(item["area"] == "config" and "collision" in item["detail"]
                                for item in document["items"]))
            self.assertEqual((world.agents / "fleet-config.yaml").read_text(), text)

    def test_dry_run_selects_the_original_fleet_key_without_repairing_it(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            world = setup_support.World(Path(temporary))
            (world.agents / "fleet-config.yaml").unlink()
            path = world.agents / "fleets.yaml"
            rows = ("    " + line for line in setup_support.CONFIG.splitlines())
            text = "fleets:\n  my@fleet:\n" + "\n".join(rows) + "\n"
            path.write_text(text, encoding="utf-8")
            code, document, _lines, _err = world.run("--fleet", "my@fleet", "--dry-run")
            self.assertEqual(code, 3)
            self.assertTrue(any("would rename" in note for note in document["notes"]))
            self.assertEqual(path.read_text(), text)
            self.assertFalse(path.with_suffix(".yaml.lock").exists())

    def test_every_unfixed_finding_has_an_actionable_question(self) -> None:
        report = report_mod.Report()
        for status in (report_mod.MISSING, report_mod.WRONG):
            report.add("config", f"problem-{status}", status, "The role catalog cannot be read.")
        report.add("herdr", "ephemeral", report_mod.INFO, "A transient seat is running.")
        for item in report.items[:2]:
            self.assertIn("step", item)
            self.assertTrue(item["step"]["why"])
            self.assertTrue(item["step"]["question"].endswith("?"))
            self.assertIn("recommended", item["step"]["options"]["A"])
        self.assertNotIn("step", report.items[2])


if __name__ == "__main__":
    unittest.main()

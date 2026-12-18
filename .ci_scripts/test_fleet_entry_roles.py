#!/usr/bin/env python3
"""The entry writer supports role-era metadata without changing launch settings."""

from __future__ import annotations

import unittest

from test_fleet_agents import EntryCase, MAP, yamlio


class EntryRoleFieldsTests(EntryCase):
    def test_add_on_call_agent_with_informational_specializations(self) -> None:
        self.write_config()
        code, _out, err = self.command("entry", "add", "Scout", "--purpose", "Watches events.", "--kind", "pi",
                                       "--role", "watcher", "--lifetime", "on-call",
                                       "--specializations", "[launchd, notifications]")
        self.assertEqual(code, 0, err)
        entry = yamlio.load_mapping(self.path)["agents"]["Scout"]
        self.assertEqual(entry["lifetime"], "on-call")
        self.assertEqual(entry["role"], "watcher")
        self.assertEqual(list(entry["specializations"]), ["launchd", "notifications"])
        self.assertEqual(entry["kind"], "pi")

    def test_set_and_unset_lifetime_and_specializations(self) -> None:
        self.write_config()
        for key, value in (("lifetime", "on-call"), ("specializations", "go")):
            code, _out, err = self.command("entry", "set", "Implementer", key, value)
            self.assertEqual(code, 0, err)
            self.assertEqual(yamlio.load_mapping(self.path)["agents"]["Implementer"][key], value)
            code, _out, err = self.command("entry", "unset", "Implementer", key)
            self.assertEqual(code, 0, err)
            self.assertNotIn(key, yamlio.load_mapping(self.path)["agents"]["Implementer"])

    def test_ephemeral_lifetime_and_nontext_specializations_leave_the_file_unchanged(self) -> None:
        self.write_config()
        before = self.path.read_bytes()
        for key, value in (("lifetime", "ephemeral"), ("specializations", "[go, 3]"),
                           ("specializations", "[go")):
            code, _out, _err = self.command("entry", "set", "Implementer", key, value)
            self.assertNotEqual(code, 0)
            self.assertEqual(self.path.read_bytes(), before)

    def test_per_user_entry_writer_uses_project_agent_definitions(self) -> None:
        definitions = self.work / ".claude" / "agents"
        definitions.mkdir(parents=True)
        (definitions / "auditor.md").write_text("Project auditor.", encoding="utf-8")
        self.path = self.config_home / "agent-fleet" / "fleet-config.yaml"
        self.path.parent.mkdir(parents=True)
        text = MAP.replace("  Implementer:  # coder", "  Implementer:  # coder\n    role: auditor")
        self.write_config(text + "roles:\n  auditor:\n    purpose: Audits.\n"
                          "    subagent: auditor\n    dispatched: true\n")
        code, _out, err = self.command("entry", "set", "Implementer", "purpose", "Audits changes.")
        self.assertEqual(code, 0, err)


if __name__ == "__main__":
    unittest.main()

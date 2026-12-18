#!/usr/bin/env python3
"""Fleet role, lifetime, specialization, and identity configuration contracts."""

from __future__ import annotations

import unittest
from unittest import mock

from fleet_config_test_support import ReaderCase
from yaml_lite_test_support import import_lib

shared_roles = import_lib("fleet_config.roles")


class RoleConfigTests(ReaderCase):
    def configure(self, entry: str, name: str = "Ada", extra: str = "") -> None:
        self.write(self.work / "agents" / "fleet-config.yaml",
                   f"agents:\n  {name}:\n    purpose: Implements changes.\n    kind: codex\n{entry}{extra}")

    def test_on_call_and_specializations_are_separate_from_role(self) -> None:
        for specializations, expected in (("go", "go"), ("[go, launchd]", ["go", "launchd"])):
            with self.subTest(specializations=specializations):
                self.configure("    role: builder\n    lifetime: on-call\n"
                               f"    specializations: {specializations}\n")
                entry = self.load().entries["Ada"]
                self.assertEqual(entry["role"], "builder")
                self.assertEqual(entry["lifetime"], "on-call")
                self.assertEqual(entry["specializations"], expected)

    def test_entry_lifetime_defaults_to_persistent(self) -> None:
        self.configure("    role: builder\n")
        self.assertEqual(self.load().entries["Ada"]["lifetime"], "persistent")

    def test_ephemeral_is_not_a_configuration_value(self) -> None:
        self.configure("    lifetime: ephemeral\n")
        self.assert_error("lifetime")

    def test_reserved_agent_names_are_refused_in_any_case(self) -> None:
        for name in ("fleet-monitor", "Fleet-Monitor", "operator", "OperatorAda"):
            with self.subTest(name=name):
                self.configure("", name)
                self.assert_error("reserved", name)

    def test_roles_and_setup_are_available_to_shared_consumers(self) -> None:
        self.configure("    role: builder\n", extra="fleet: demo\nsetup:\n  envoy: declined\n"
                       "roles:\n  builder:\n    purpose: Implements project changes.\n")
        config = self.load()
        self.assertEqual(config.fleet, "demo")
        self.assertEqual(config.roles["builder"]["purpose"], "Implements project changes.")
        self.assertEqual(config.setup, {"envoy": "declined"})

    def test_specializations_must_be_text_or_a_list_of_text(self) -> None:
        for value in ("1", "[go, 1]", "{go: true}"):
            with self.subTest(value=value):
                self.configure(f"    specializations: {value}\n")
                self.assert_error("specializations")

    def test_unknown_role_is_a_configuration_error(self) -> None:
        self.configure("    role: missing-role\n")
        self.assert_error("Ada", "missing-role")

    def test_project_role_requires_a_valid_definition(self) -> None:
        self.configure("    role: auditor\n", extra="roles:\n  auditor:\n    purpose: Audits changes.\n"
                       "    subagent: reviewer\n    dispatched: true\n")
        self.assertEqual(self.load().entries["Ada"]["role"], "auditor")
        self.configure("    role: auditor\n", extra="roles:\n  auditor: {}\n")
        self.assert_error("roles", "required")

    def test_per_user_config_resolves_project_agent_definitions_from_work_root(self) -> None:
        (self.work / "agents").mkdir()
        self.write(self.work / ".claude" / "agents" / "auditor.md", "Project auditor.")
        self.user("agents:\n  Ada:\n    purpose: Audits changes.\n    kind: codex\n    role: auditor\n"
                  "roles:\n  auditor:\n    purpose: Audits changes.\n    subagent: auditor\n    dispatched: true\n")
        self.assertEqual(self.load().entries["Ada"]["role"], "auditor")

    def test_no_role_configuration_keeps_the_shared_reader_independent(self) -> None:
        with mock.patch.object(shared_roles, "REFERENCES", self.base / "uninstalled-agent-fleet"):
            self.assertEqual(self.load().entries, {})

    def test_a_missing_catalog_is_a_configuration_error_when_roles_are_used(self) -> None:
        self.configure("    role: builder\n")
        with mock.patch.object(shared_roles, "REFERENCES", self.base / "uninstalled-agent-fleet"):
            self.assert_error("role catalog", "roles.yaml")

    def test_broken_catalog_files_are_configuration_errors(self) -> None:
        directory = self.base / "catalog"
        directory.mkdir()
        schema = (shared_roles.REFERENCES / "roles.schema.json").read_text()
        self.configure("    role: builder\n")
        for data, schema_text in (("roles: [", schema), ("roles: []", schema),
                                  ("roles:\n  broken: coder\n", schema), ("roles: {}", "{"),
                                  ("roles: {}", "[]")):
            with self.subTest(data=data, schema=schema_text[:5]):
                (directory / "roles.yaml").write_text(data, encoding="utf-8")
                (directory / "roles.schema.json").write_text(schema_text, encoding="utf-8")
                with mock.patch.object(shared_roles, "REFERENCES", directory):
                    self.assert_error("role catalog")


if __name__ == "__main__":
    unittest.main()

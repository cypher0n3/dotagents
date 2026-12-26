#!/usr/bin/env python3
"""Role catalog contracts from the fleet roles draft."""

from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from yaml_lite_test_support import import_lib

roles = import_lib("fleet_config")


class RoleCatalogTests(unittest.TestCase):
    def test_catalog_has_all_roles_and_one_definition_per_role(self) -> None:
        catalog = roles.load_roles(None)
        self.assertEqual(set(catalog), {"captain", "envoy", "quartermaster", "admiral", "watcher", "builder",
                                        "reviewer", "tester", "writer", "spec-author", "feature-author",
                                        "planner", "researcher", "architect", "investigator"})
        self.assertEqual(catalog["architect"]["subagent"], "architect")
        self.assertTrue(catalog["architect"]["dispatched"])
        self.assertEqual(catalog["builder"]["subagent"], "coder")
        self.assertEqual(catalog["reviewer"]["subagent"], "reviewer")
        self.assertTrue(catalog["reviewer"]["read_only"])
        for name in ("captain", "envoy", "quartermaster", "admiral", "watcher"):
            self.assertFalse(catalog[name]["dispatched"])
            self.assertIsNone(catalog[name]["subagent"])

    def test_override_redefines_a_role_and_adds_project_roles(self) -> None:
        catalog = roles.load_roles({"builder": {"purpose": "Build project changes."}, "auditor": {
            "purpose": "Audit project changes.", "subagent": "reviewer", "dispatched": True}})
        self.assertEqual(catalog["builder"]["purpose"], "Build project changes.")
        self.assertEqual(catalog["builder"]["subagent"], "coder")
        self.assertEqual(catalog["auditor"]["subagent"], "reviewer")

    def test_invalid_role_data_is_rejected(self) -> None:
        for override in ({"builder": "coder"}, {"builder": {"dispatched": "yes"}},
                         {"builder": {"subagent": "does-not-exist"}},
                         {"builder": {"specializations": ["go"]}}):
            with self.subTest(override=override), self.assertRaises(roles.FleetConfigError):
                roles.load_roles(override)

    def test_project_definition_and_invalid_definition_paths(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            project = Path(temporary)
            definitions = project / ".claude" / "agents"
            definitions.mkdir(parents=True)
            (definitions / "auditor.md").write_text("Project auditor.", encoding="utf-8")
            override = {"auditor": {"purpose": "Audit changes.", "subagent": "auditor", "dispatched": True}}
            self.assertEqual(roles.load_roles(override, project)["auditor"]["subagent"], "auditor")
            for subagent in ("", "..", "../coder"):
                override["auditor"]["subagent"] = subagent
                with self.subTest(subagent=subagent), self.assertRaises(roles.FleetConfigError):
                    roles.load_roles(override, project)


if __name__ == "__main__":
    unittest.main()

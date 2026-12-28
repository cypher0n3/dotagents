#!/usr/bin/env python3
"""Fleet sender identities use names, roles, and workspace names separately."""

from __future__ import annotations

import unittest

from fleet_config_test_support import ReaderCase
from yaml_lite_test_support import import_lib

identity = import_lib("fleet_config.identity")
fleet_config = import_lib("fleet_config")


class IdentityTests(ReaderCase):
    def setUp(self) -> None:
        super().setUp()
        self.write(self.work / "agents" / "fleet-config.yaml",
                   "agents:\n  Ada:\n    purpose: Builds.\n    kind: codex\n    role: builder\n")
        self.config = self.load()
        self.seat = {"name": "ada", "pane_id": "w1:p2", "workspace_id": "w1"}
        self.workspaces = [{"workspace_id": "w1", "label": "MyFleet"}]

    def resolve(self, sender: str | None = None, *, external: bool = False):
        return identity.resolve(self.config, sender, self.seat if not external else None,
                                self.workspaces, external=external)

    def test_derived_identity_uses_map_spelling_and_workspace_name(self) -> None:
        sender = self.resolve()
        self.assertEqual((sender.name, sender.fleet, sender.role), ("Ada", "myfleet", "builder"))
        self.assertEqual(sender.full, "Ada@myfleet")

    def test_explicit_fleet_and_config_override(self) -> None:
        self.assertEqual(self.resolve("ada@other").full, "Ada@other")
        self.config = self.config.__class__(self.work, entries=self.config.entries, fleet="configured")
        self.assertEqual(self.resolve("Ada").full, "Ada@configured")

    def test_unknown_or_ambiguous_pane_name_needs_explicit_sender(self) -> None:
        self.seat["name"] = "not-configured"
        with self.assertRaisesRegex(fleet_config.FleetConfigError, "--from"):
            self.resolve()
        self.assertEqual(self.resolve("Guest").full, "Guest@myfleet")
        self.seat["name"] = "ada"
        self.config.entries["ADA"] = self.config.entries["Ada"]
        with self.assertRaisesRegex(fleet_config.FleetConfigError, "--from"):
            self.resolve()

    def test_explicit_sender_matching_names_that_differ_only_in_case_names_both(self) -> None:
        self.config.entries["ADA"] = self.config.entries["Ada"]
        with self.assertRaisesRegex(fleet_config.FleetConfigError, "ambiguous agent names: Ada, ADA"):
            self.resolve("ada")

    def test_external_sender_requires_a_name_and_fleet(self) -> None:
        self.assertEqual(self.resolve("fleet-monitor@myfleet", external=True).full, "fleet-monitor@myfleet")
        for sender in (None, "Ada"):
            with self.subTest(sender=sender), self.assertRaises(fleet_config.FleetConfigError):
                self.resolve(sender, external=True)

    def test_reserved_names_hold_in_every_fleet(self) -> None:
        for sender in ("operator@myfleet", "OperatorAda@other", "fleet-monitor@myfleet"):
            with self.subTest(sender=sender), self.assertRaises(fleet_config.FleetConfigError):
                self.resolve(sender)
        with self.assertRaises(fleet_config.FleetConfigError):
            self.resolve("operator@myfleet", external=True)

    def test_invalid_and_ambiguous_full_names_are_refused(self) -> None:
        for sender in ("Ada@a@b", "@fleet", "Ada@", "../Ada@fleet", "Ada@../fleet"):
            with self.subTest(sender=sender), self.assertRaises(fleet_config.FleetConfigError):
                self.resolve(sender)

    def test_missing_workspace_is_an_error_without_override(self) -> None:
        self.workspaces.clear()
        with self.assertRaisesRegex(fleet_config.FleetConfigError, "fleet"):
            self.resolve("Ada")
        self.assertEqual(self.resolve("Ada@known").full, "Ada@known")


if __name__ == "__main__":
    unittest.main()

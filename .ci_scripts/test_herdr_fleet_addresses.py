#!/usr/bin/env python3
"""Fleet-qualified targets stay within their fleet (Fleet Roles, R-ROLE-020)."""

from __future__ import annotations

import os
import unittest
from unittest import mock

from herdr_test_support import FakeHerdr
from fleet_config_test_support import ReaderCase
from herdr_lib import address, checks, sender
from herdr_lib.errors import SendError

CONFIG = ("agents:\n  Ada:\n    purpose: Builds.\n    kind: codex\n    role: builder\n"
          "  Wren:\n    purpose: Dispatches.\n    kind: claude\n    role: captain\n")


class FleetAddressTests(ReaderCase):
    def setUp(self) -> None:
        super().setUp()
        self.path = self.write(self.work / "agents" / "fleet-config.yaml", "fleet: home\n" + CONFIG)
        for home in ("ada", "wren"):
            (self.work / "agents" / home).mkdir()
        environment = mock.patch.dict(os.environ, {**self.env, "AGENT_WORK_ROOT": str(self.work),
                                                   "HERDR_ENV": "1", "HERDR_PANE_ID": "w1:p9"}, clear=True)
        environment.start()
        self.addCleanup(environment.stop)

    def resolve(self, herdr: FakeHerdr, target: str = "Ada@home") -> tuple[str, str, str]:
        return checks.resolve_target(herdr, target, None, "w1:p9", dry_run=True)

    def test_foreign_only_unique_match_is_target_missing(self) -> None:
        herdr = FakeHerdr(agents=[{"pane_id": "w3:p1", "name": "Ada", "agent": "codex",
                                  "cwd": str(self.base / "other")}])
        herdr.workspaces = [{"workspace_id": "w1", "label": "home"}, {"workspace_id": "w3", "label": "other"}]
        with self.assertRaises(SendError) as caught:
            self.resolve(herdr)
        self.assertEqual(caught.exception.reason, "target_missing")

    def test_foreign_only_repeated_matches_are_target_missing(self) -> None:
        herdr = FakeHerdr(agents=[{"pane_id": f"w{number}:p1", "name": "Ada", "agent": "codex",
                                  "cwd": str(self.base / f"other{number}")} for number in (3, 4)])
        herdr.workspaces = [{"workspace_id": "w1", "label": "home"}, {"workspace_id": "w3", "label": "other"}]
        with self.assertRaises(SendError) as caught:
            self.resolve(herdr)
        self.assertEqual(caught.exception.reason, "target_missing")

    def test_configured_home_identifies_a_fleet_alias(self) -> None:
        herdr = FakeHerdr(agents=[{"pane_id": "w2:p1", "name": "ada", "agent": "codex",
                                  "cwd": str(self.load().home("Ada"))}])
        self.assertEqual(self.resolve(herdr), ("w2:p1", "ada", "codex"))

    def test_workspace_membership_allows_a_worker_in_its_worktree(self) -> None:
        herdr = FakeHerdr(agents=[{"pane_id": "w1:p1", "name": "Ada", "agent": "codex",
                                  "cwd": str(self.work / "repos" / "app")}])
        herdr.workspaces = [{"workspace_id": "w1", "label": "Home"}]
        self.assertEqual(self.resolve(herdr, "ada@HOME"), ("w1:p1", "Ada", "codex"))

    def test_foreign_unmapped_target_with_default_fleet_needs_no_local_entry(self) -> None:
        self.path.write_text(CONFIG, encoding="utf-8")
        herdr = FakeHerdr(agents=[{"pane_id": "w2:p1", "name": "Bob", "agent": "codex"}])
        herdr.workspaces = [{"workspace_id": "w1", "label": "home"}, {"workspace_id": "w2", "label": "other"}]
        before = set(self.work.rglob("*"))
        self.assertEqual(checks.resolve_target(herdr, "Bob@other", None, "w1:p9"),
                         ("w2:p1", "Bob", "codex"))
        self.assertEqual(set(self.work.rglob("*")), before)

    def test_foreign_same_name_with_default_fleet_does_not_prepare_local_inbox(self) -> None:
        self.path.write_text(CONFIG, encoding="utf-8")
        herdr = FakeHerdr(agents=[{"pane_id": "w2:p1", "name": "Ada", "agent": "codex"}])
        herdr.workspaces = [{"workspace_id": "w1", "label": "home"}, {"workspace_id": "w2", "label": "other"}]
        before = set(self.work.rglob("*"))
        self.assertEqual(checks.resolve_target(herdr, "Ada@other", None, "w1:p9"),
                         ("w2:p1", "Ada", "codex"))
        self.assertEqual(set(self.work.rglob("*")), before)

    def test_local_qualified_target_still_prepares_its_inbox(self) -> None:
        self.path.write_text(CONFIG, encoding="utf-8")
        herdr = FakeHerdr(agents=[{"pane_id": "w1:p1", "name": "Ada", "agent": "codex"}])
        herdr.workspaces = [{"workspace_id": "w1", "label": "home"}]
        self.assertEqual(checks.resolve_target(herdr, "Ada@home", None, "w1:p9"),
                         ("w1:p1", "Ada", "codex"))
        self.assertTrue((self.load().inbox_dir("Ada") / "read").is_dir())

    def test_captain_derived_sender_identity_addresses_its_worker_workspace(self) -> None:
        self.path.write_text(CONFIG, encoding="utf-8")
        herdr = FakeHerdr(agents=[
            {"pane_id": "w1:p1", "name": "Ada", "agent": "codex", "cwd": str(self.load().home("Ada"))},
            {"pane_id": "w2:p9", "name": "Wren", "agent": "claude"}])
        herdr.workspaces = [{"workspace_id": "w1", "label": "workers"}, {"workspace_id": "w2", "label": "home"}]
        identity = sender.resolve_sender(herdr, None, "w1:p1", external=False, target="w2:p9")
        self.assertEqual(identity.full, "Ada@home")
        self.assertEqual(checks.resolve_target(herdr, identity.full, None, "w2:p9", dry_run=True),
                         ("w1:p1", "Ada", "codex"))

    def test_local_fleet_from_a_worker_uses_the_captains_workspace(self) -> None:
        self.path.write_text(CONFIG, encoding="utf-8")
        herdr = FakeHerdr(agents=[{"pane_id": "w2:p9", "name": "Wren", "agent": "claude"}])
        herdr.workspaces = [{"workspace_id": "w1", "label": "workers"}, {"workspace_id": "w2", "label": "home"}]
        self.assertEqual(address.local_fleet(herdr, self.load(), "w1:p1"), "home")

    def test_captain_anchor_does_not_accept_a_foreign_home(self) -> None:
        self.path.write_text(CONFIG, encoding="utf-8")
        herdr = FakeHerdr(agents=[
            {"pane_id": "w3:p1", "name": "Ada", "agent": "codex", "cwd": str(self.base / "other")},
            {"pane_id": "w2:p9", "name": "Wren", "agent": "claude"}])
        herdr.workspaces = [{"workspace_id": "w1", "label": "workers"}, {"workspace_id": "w2", "label": "home"},
                            {"workspace_id": "w3", "label": "other"}]
        with self.assertRaises(SendError) as caught:
            checks.resolve_target(herdr, "Ada@home", None, "w2:p9", dry_run=True)
        self.assertEqual(caught.exception.reason, "target_missing")


if __name__ == "__main__":
    unittest.main()

#!/usr/bin/env python3
"""The shared reader creates a known agent's missing paths (docs/specs/fleet-config.md, Missing Inboxes)."""

from __future__ import annotations

import io
from contextlib import redirect_stderr
import unittest
from pathlib import Path
from unittest import mock

from fleet_config_test_support import ReaderCase
from yaml_lite_test_support import import_lib

fleet_config = import_lib("fleet_config")

CONFIG = ("agents:\n  coder:\n    purpose: Writes code.\n    kind: codex\n"
          "  juniper:\n    purpose: Builds.\n    kind: codex\n    lane: builders\n")


class MissingPathTests(ReaderCase):
    def setUp(self) -> None:
        super().setUp()
        self.write(self.work / "agents" / "fleet-config.yaml", CONFIG)

    def tree(self) -> list[str]:
        return sorted(str(path.relative_to(self.work)) for path in self.work.rglob("*"))

    def test_public_prepare_inbox_completes_a_known_agent_and_refuses_an_unknown_one(self) -> None:
        inbox = self.work / "agents" / "coder" / "_inbox"
        before = self.tree()
        with self.assertRaisesRegex(fleet_config.FleetConfigError, "no folder for agent 'coder'"):
            fleet_config.prepare_inbox(inbox, self.env)
        self.assertEqual(self.tree(), before)
        (self.work / "agents" / "coder").mkdir()
        with redirect_stderr(io.StringIO()):
            self.assertEqual(fleet_config.prepare_inbox(inbox, self.env), inbox)
        self.assertTrue((inbox / "read").is_dir())
        self.assertEqual((inbox / ".gitignore").read_text(encoding="utf-8"), "*\n")
        unknown = self.work / "agents" / "ghost" / "_inbox"
        with self.assertRaisesRegex(fleet_config.FleetConfigError, "unknown agent inbox"):
            fleet_config.prepare_inbox(unknown, self.env)
        self.assertFalse(unknown.parent.exists())

    def test_public_check_config_path_accepts_current_and_refuses_legacy_names(self) -> None:
        fleet_config.check_config_path(self.work / "agents" / "fleet-config.yaml")
        with self.assertRaisesRegex(fleet_config.FleetConfigError, "agent-kinds.yaml"):
            fleet_config.check_config_path(self.work / "agents" / "agent-kinds.yaml")

    def test_missing_folder_inbox_read_and_gitignore_are_created_in_order(self) -> None:
        notes = io.StringIO()
        inbox = self.load().ensure_inbox("Coder", notes, create_home=True)
        home = self.work / "agents" / "coder"
        self.assertEqual(inbox, home / "_inbox")
        self.assertEqual((inbox / ".gitignore").read_text(encoding="utf-8"), "*\n")
        self.assertEqual(notes.getvalue().splitlines(), [
            f"Note: created {home}", f"Note: created {inbox}", f"Note: created {inbox / 'read'}",
            f"Note: created {inbox / '.gitignore'}"])

    def test_existing_inbox_gains_only_what_it_lacks(self) -> None:
        inbox = self.work / "agents" / "coder" / "_inbox"
        inbox.mkdir(parents=True)
        notes = io.StringIO()
        self.load().ensure_inbox("coder", notes)
        self.assertEqual(notes.getvalue().splitlines(), [
            f"Note: created {inbox / 'read'}", f"Note: created {inbox / '.gitignore'}"])
        (inbox / ".gitignore").write_text("kept\n", encoding="utf-8")
        again = io.StringIO()
        self.load().ensure_inbox("coder", again)
        self.assertEqual(again.getvalue(), "")
        self.assertEqual((inbox / ".gitignore").read_text(encoding="utf-8"), "kept\n")

    def test_dry_run_reports_and_creates_nothing(self) -> None:
        notes = io.StringIO()
        inbox = self.load().ensure_inbox("coder", notes, dry_run=True, create_home=True)
        self.assertFalse((self.work / "agents" / "coder").exists())
        self.assertEqual(notes.getvalue().splitlines()[0], f"Note: would create {self.work / 'agents' / 'coder'}")
        self.assertEqual(notes.getvalue().splitlines()[-1], f"Note: would create {inbox / '.gitignore'}")

    def test_missing_peer_folder_is_created_in_its_lane(self) -> None:
        inbox = self.load().ensure_inbox("juniper", io.StringIO(), create_home=True)
        self.assertEqual(inbox, self.work / "agents" / "+builders" / "juniper" / "_inbox")
        self.assertTrue((inbox / "read").is_dir())

    def test_custom_inbox_of_a_missing_peer_stays_in_its_lane(self) -> None:
        self.write(self.work / "agents" / "fleet-config.yaml", CONFIG + 'layout:\n  inbox: "{root}/{name}/mail/"\n')
        inbox = self.load().ensure_inbox("juniper", io.StringIO(), create_home=True)
        self.assertEqual(inbox, self.work / "agents" / "+builders" / "juniper" / "mail")
        self.assertTrue((inbox / "read").is_dir())
        self.assertFalse((self.work / "agents" / "juniper").exists())
        self.assertEqual(self.load().inbox_dir("juniper"), inbox)

    def test_a_folder_made_meanwhile_by_another_sender_is_not_an_error(self) -> None:
        real_mkdir = Path.mkdir
        real_open = Path.open

        def racing_mkdir(path, *args, **kwargs):
            real_mkdir(path, parents=True, exist_ok=True)  # another process wins the race
            return real_mkdir(path, *args, **kwargs)

        def racing_open(path, mode="r", *args, **kwargs):
            if mode == "x":
                real_open(path, "w", encoding="utf-8").close()
            return real_open(path, mode, *args, **kwargs)

        notes = io.StringIO()
        with mock.patch.object(Path, "mkdir", racing_mkdir), mock.patch.object(Path, "open", racing_open):
            inbox = self.load().ensure_inbox("coder", notes, create_home=True)
        self.assertTrue((inbox / "read").is_dir())
        self.assertTrue((inbox / ".gitignore").is_file())
        self.assertEqual(notes.getvalue(), "")

    def test_unknown_agent_and_lane_are_refused_creating_nothing(self) -> None:
        config = self.load()
        with self.assertRaisesRegex(fleet_config.FleetConfigError, "unknown agent 'ghost'"):
            config.ensure_inbox("ghost", io.StringIO())
        with self.assertRaisesRegex(fleet_config.FleetConfigError, "lane 'Builders'.*juniper"):
            config.ensure_inbox("Builders", io.StringIO())
        self.assertEqual(sorted(path.name for path in (self.work / "agents").iterdir()), ["fleet-config.yaml"])


class HomeLookupTests(ReaderCase):
    """An agent names only the other agent; the tools find its folder, and a stray one is never made."""

    def setUp(self) -> None:
        super().setUp()
        self.write(self.work / "agents" / "fleet-config.yaml", CONFIG)

    def tree(self) -> list[str]:
        return sorted(str(path.relative_to(self.work)) for path in self.work.rglob("*"))

    def test_a_lane_folder_without_an_agents_file_is_the_home(self) -> None:
        home = self.work / "agents" / "+builders" / "juniper"
        home.mkdir(parents=True)
        config = self.load()
        self.assertEqual(config.home("Juniper"), home)
        self.assertEqual(config.lane_dir("juniper"), home.parent)
        self.assertEqual(config.agents_file_path("juniper"), home / "AGENTS.md")
        inbox = config.ensure_inbox("juniper", io.StringIO())
        self.assertEqual(inbox, home / "_inbox")
        self.assertTrue((inbox / "read").is_dir())
        self.assertFalse((self.work / "agents" / "juniper").exists())

    def test_a_missing_home_is_an_error_naming_the_remedy_and_nothing_is_created(self) -> None:
        before = self.tree()
        config = self.load()
        for call in (config.home, config.inbox_dir, config.agents_file_path, config.ensure_inbox):
            with self.subTest(call=call.__name__), self.assertRaisesRegex(
                    fleet_config.FleetConfigError, r"no folder for agent 'coder'.*fleet_agents\.py add"):
                call("coder")
        self.assertIsNone(config.lane_dir("coder"))
        self.assertEqual(self.tree(), before)

    def test_two_folders_for_one_agent_are_an_error_listing_both_and_nothing_is_created(self) -> None:
        (self.work / "agents" / "juniper").mkdir()
        (self.work / "agents" / "+builders" / "juniper").mkdir(parents=True)
        before = self.tree()
        with self.assertRaisesRegex(fleet_config.FleetConfigError, r"duplicate agent folders: .*juniper and .*juniper"):
            self.load()
        config = fleet_config.FleetConfig(work_root=self.work, entries={"juniper": {}})
        with self.assertRaisesRegex(fleet_config.FleetConfigError,
                                    r"several folders: .*\+builders/juniper, .*agents/juniper; keep one"):
            config.ensure_inbox("juniper", io.StringIO())
        self.assertEqual(self.tree(), before)

    def test_a_configured_agent_without_a_home_is_noted_not_created(self) -> None:
        (self.work / "agents" / "coder").mkdir()
        notes = io.StringIO()
        self.load().ensure_agents(notes)
        self.assertIn("Note: no folder for agent juniper", notes.getvalue())
        self.assertTrue((self.work / "agents" / "coder" / "_inbox" / "read").is_dir())
        self.assertFalse((self.work / "agents" / "+builders").exists())


if __name__ == "__main__":
    unittest.main()

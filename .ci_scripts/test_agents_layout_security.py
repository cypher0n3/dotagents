"""Unsafe names and paths must fail before an inbox write."""

import io

from test_agents_layout_config import fleet_config
from fleet_config_test_support import ReaderCase


class LayoutSecurityTests(ReaderCase):
    def test_bad_agent_keys_are_rejected(self):
        for name in ("..", "/", str(self.base / "escape"), "a/b", "-option", "+lane"):
            with self.subTest(name=name), self.assertRaises(fleet_config.FleetConfigError):
                fleet_config.check_document(self.work / "config.yaml", {
                    "agents": {name: {"purpose": "Builds.", "kind": "codex"}}})

    def test_bad_lane_values_are_rejected(self):
        for name in ("..", "/", str(self.base / "escape"), "a/b", "-option"):
            with self.subTest(name=name), self.assertRaises(fleet_config.FleetConfigError):
                fleet_config.check_document(self.work / "config.yaml", {
                    "agents": {"peer": {"purpose": "Builds.", "kind": "codex", "lane": name}}})

    def test_unknown_agent_has_no_home_created(self):
        self.write(self.work / "agents" / "fleet-config.yaml", "agents: {}\n")
        with self.assertRaisesRegex(fleet_config.FleetConfigError, "unknown agent"):
            self.load().ensure_inbox("absent")
        self.assertFalse((self.work / "agents" / "absent").exists())

    def test_missing_home_of_a_known_agent_is_created_only_by_a_creating_command(self):
        self.write(self.work / "agents" / "fleet-config.yaml",
                   "agents:\n  absent:\n    purpose: Builds.\n    kind: codex\n")
        with self.assertRaisesRegex(fleet_config.FleetConfigError, "no folder for agent 'absent'"):
            self.load().ensure_inbox("absent", io.StringIO())
        self.assertFalse((self.work / "agents" / "absent").exists())
        self.load().ensure_inbox("absent", io.StringIO(), create_home=True)
        self.assertTrue((self.work / "agents" / "absent" / "_inbox" / "read").is_dir())

    def test_inbox_parts_symlinks_are_checked_before_any_creation(self):
        self.write(self.work / "agents" / "fleet-config.yaml",
                   "agents:\n  peer:\n    purpose: Builds.\n    kind: codex\n")
        inbox = self.work / "agents" / "peer" / "_inbox"
        inbox.mkdir(parents=True)
        for part in ("read", ".gitignore"):
            with self.subTest(part=part):
                target = self.base / ("outside-" + part)
                link = inbox / part
                link.symlink_to(target)
                notes = io.StringIO()
                with self.assertRaisesRegex(fleet_config.FleetConfigError, "outside"):
                    self.load().ensure_inbox("peer", notes)
                self.assertFalse(target.exists())
                self.assertEqual(notes.getvalue(), "")
                self.assertEqual(list(inbox.iterdir()), [link])
                link.unlink()

    def test_symlink_outside_agents_is_refused(self):
        outside = self.base / "outside"
        outside.mkdir()
        self.write(self.work / "agents" / "fleet-config.yaml",
                   "agents:\n  peer:\n    purpose: Builds.\n    kind: codex\n")
        (self.work / "agents" / "peer").symlink_to(outside, target_is_directory=True)
        with self.assertRaisesRegex(fleet_config.FleetConfigError, "outside.*agents"):
            self.load().ensure_inbox("peer")
        self.assertFalse((outside / "_inbox").exists())

    def test_inbox_symlink_and_layout_escape_are_refused(self):
        outside = self.base / "outside"
        outside.mkdir()
        self.write(self.work / "agents" / "fleet-config.yaml",
                   'layout:\n  inbox: "outside/{name}"\n')
        with self.assertRaisesRegex(fleet_config.FleetConfigError, "outside.*agents"):
            self.load().planned_inbox_dir("peer")

    def test_case_insensitive_names_keep_the_configured_spelling(self):
        fleet_config.check_document(self.work / "config.yaml", {
            "agents": {"Upper": {"purpose": "Builds.", "kind": "codex", "lane": "Builders"}}})

    def test_shared_data_symlink_cannot_escape_agents(self):
        outside = self.base / "outside"
        outside.mkdir()
        (self.work / "agents").mkdir()
        (self.work / "agents" / "_data").symlink_to(outside, target_is_directory=True)
        with self.assertRaisesRegex(fleet_config.FleetConfigError, "outside"):
            self.load().data_dir()

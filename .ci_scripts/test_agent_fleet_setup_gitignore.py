"""Tests for the agents/.gitignore template step of fleet_setup_check.py."""

from __future__ import annotations

import os
import unittest

from agent_fleet_setup_support import World, findings, item
from scratch_env import make_temp_dir


class GitignoreTemplateTest(unittest.TestCase):

    def setUp(self) -> None:
        self.world = World(make_temp_dir(self))

    def test_gitignore_created_with_template_entries(self) -> None:
        target = self.world.agents / ".gitignore"
        target.unlink(missing_ok=True)
        code, document, _, _ = self.world.run("--fleet", "demo")
        self.assertEqual(item(document, "work-root", "gitignore")["status"], "present")
        self.assertEqual(target.read_text(encoding="utf-8"), "*.lock\n*.lock.break\n_inbox/\ntmp/\n")
        self.assertIn("Note: added *.lock, *.lock.break, _inbox/, tmp/ to agents/.gitignore", document["notes"])
        self.assertEqual(code, 0, findings(document))

    def test_gitignore_keeps_existing_lines_and_adds_only_missing(self) -> None:
        target = self.world.agents / ".gitignore"
        target.write_text("# mine\n*.lock\nlocal/", encoding="utf-8")
        _, document, _, _ = self.world.run("--fleet", "demo")
        self.assertEqual(target.read_text(encoding="utf-8"), "# mine\n*.lock\nlocal/\n*.lock.break\n_inbox/\ntmp/\n")
        self.assertIn("Note: added *.lock.break, _inbox/, tmp/ to agents/.gitignore", document["notes"])

    def test_complete_gitignore_is_left_unchanged(self) -> None:
        target = self.world.agents / ".gitignore"
        target.write_text("tmp/\n_inbox/\n*.lock.break\n*.lock\n", encoding="utf-8")
        _, document, _, _ = self.world.run("--fleet", "demo")
        self.assertEqual(target.read_text(encoding="utf-8"), "tmp/\n_inbox/\n*.lock.break\n*.lock\n")
        self.assertFalse([note for note in document.get("notes", []) if "agents/.gitignore" in note])

    def test_gitignore_dry_run_reports_and_writes_nothing(self) -> None:
        target = self.world.agents / ".gitignore"
        target.unlink(missing_ok=True)
        _, document, _, _ = self.world.run("--fleet", "demo", "--dry-run")
        self.assertEqual(item(document, "work-root", "gitignore")["status"], "missing")
        self.assertIn("Note: would add *.lock, *.lock.break, _inbox/, tmp/ to agents/.gitignore", document["notes"])
        self.assertFalse(target.exists())

    def test_unreadable_gitignore_is_wrong(self) -> None:
        target = self.world.agents / ".gitignore"
        target.unlink()
        target.mkdir()
        code, document, _, _ = self.world.run("--fleet", "demo")
        entry = item(document, "work-root", "gitignore")
        self.assertEqual((code, entry["status"]), (3, "wrong"))
        self.assertIn("agents/.gitignore is unreadable", entry["detail"])

    @unittest.skipIf(os.geteuid() == 0, "root can write a read-only file")
    def test_unwritable_gitignore_is_wrong(self) -> None:
        target = self.world.agents / ".gitignore"
        target.write_text("*.lock\n", encoding="utf-8")
        target.chmod(0o444)
        self.addCleanup(target.chmod, 0o644)
        _, document, _, _ = self.world.run("--fleet", "demo")
        entry = item(document, "work-root", "gitignore")
        self.assertEqual(entry["status"], "wrong")
        self.assertIn("agents/.gitignore could not be written", entry["detail"])
        self.assertEqual(target.read_text(encoding="utf-8"), "*.lock\n")
        self.assertFalse([note for note in document.get("notes", []) if "agents/.gitignore" in note])

    def test_invalid_utf8_gitignore_is_wrong(self) -> None:
        (self.world.agents / ".gitignore").write_bytes(b"*.lock\n\xff\xfe\n")
        _, document, _, _ = self.world.run("--fleet", "demo")
        entry = item(document, "work-root", "gitignore")
        self.assertEqual(entry["status"], "wrong")
        self.assertIn("agents/.gitignore is unreadable", entry["detail"])

    def test_leading_space_pattern_does_not_count(self) -> None:
        target = self.world.agents / ".gitignore"
        target.write_text(" *.lock\n*.lock.break  \n_inbox/\ntmp/\n", encoding="utf-8")
        _, document, _, _ = self.world.run("--fleet", "demo")
        self.assertEqual(target.read_text(encoding="utf-8"), " *.lock\n*.lock.break  \n_inbox/\ntmp/\n*.lock\n")
        self.assertIn("Note: added *.lock to agents/.gitignore", document["notes"])


if __name__ == "__main__":
    unittest.main()

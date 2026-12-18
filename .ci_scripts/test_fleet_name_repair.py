#!/usr/bin/env python3
"""Safe automatic repairs for at signs in agent and fleet names."""

from __future__ import annotations

import io
from contextlib import contextmanager
from unittest import mock
import unittest

from fleet_config_test_support import ReaderCase
from yaml_lite_test_support import import_lib

fleet_config = import_lib("fleet_config")
repair = import_lib("fleet_config.name_repair")


class NameRepairTests(ReaderCase):
    def test_repairs_names_and_agent_references_with_notes(self) -> None:
        for watch_key in ("captain", "lead"):
            with self.subTest(watch_key=watch_key):
                path = self.write(self.work / "agents" / "fleet-config.yaml",
                                  "# keep this comment\nfleet: my@fleet\nagents:\n  Wr@en:\n    purpose: Plans.\n"
                                  "    kind: claude\n    role: captain\n  Ada:\n    purpose: Builds.\n    kind: codex\n"
                                  f"    {watch_key}: Wr@en\n")
                notes = io.StringIO()
                repair.repair_names(path, notes)
                config = self.load()
                self.assertIn("Wr_en", config.entries)
                self.assertEqual(config.entries["Ada"]["captain"], "Wr_en")
                self.assertEqual(config.fleet, "my_fleet")
                self.assertIn("Wr@en", notes.getvalue())
                self.assertIn("Wr_en", notes.getvalue())
                self.assertIn("# keep this comment", path.read_text())

    def test_dry_run_leaves_bytes_and_paths_unchanged(self) -> None:
        path = self.write(self.work / "agents" / "fleet-config.yaml", "fleet: my@fleet\n")
        before = path.read_bytes()
        notes = io.StringIO()
        repair.repair_names(path, notes, dry_run=True)
        self.assertEqual(path.read_bytes(), before)
        self.assertIn("would", notes.getvalue())
        self.assertEqual(list(path.parent.iterdir()), [path])

    def test_collision_refuses_every_change(self) -> None:
        path = self.write(self.work / "agents" / "fleet-config.yaml",
                          "fleet: my@fleet\nagents:\n  A@da: {}\n  a_da: {}\n")
        before = path.read_bytes()
        with self.assertRaisesRegex(fleet_config.FleetConfigError, "collision"):
            repair.repair_names(path, io.StringIO())
        self.assertEqual(path.read_bytes(), before)

    def test_multi_fleet_keys_are_repaired_without_losing_other_fleets(self) -> None:
        path = self.write(self.work / "agents" / "fleets.yaml", "fleets:\n  my@fleet: {}\n  other: {}\n")
        repair.repair_names(path, io.StringIO())
        document = import_lib("yaml_lite").load(path)
        self.assertEqual(set(document["fleets"]), {"my_fleet", "other"})

    def test_configuration_check_repairs_selected_file(self) -> None:
        self.write(self.work / "agents" / "fleet-config.yaml", "fleet: my@fleet\n")
        notes = io.StringIO()
        config = fleet_config.load(self.env, self.work, notes=notes)
        self.assertEqual(config.fleet, "my_fleet")
        self.assertIn("my@fleet", notes.getvalue())

    def test_unchanged_configuration_creates_no_lock_or_note(self) -> None:
        path = self.write(self.work / "agents" / "fleet-config.yaml", "fleet: home\n")
        before = path.stat()
        notes = io.StringIO()
        repair.repair_names(path, notes)
        self.assertEqual(list(path.parent.iterdir()), [path])
        self.assertEqual(path.read_text(), "fleet: home\n")
        self.assertEqual((path.stat().st_ino, path.stat().st_mtime_ns), (before.st_ino, before.st_mtime_ns))
        self.assertEqual(notes.getvalue(), "")

    def test_repair_rereads_the_file_after_acquiring_the_lock(self) -> None:
        path = self.write(self.work / "agents" / "fleet-config.yaml", "fleet: my@fleet\n")
        current = "# another writer completed the repair\nfleet: fixed\n"
        lock = repair.locked_file.locked

        @contextmanager
        def changed_before_acquisition(target):
            with lock(target) as resolved:
                target.write_text(current, encoding="utf-8")
                yield resolved

        notes = io.StringIO()
        with mock.patch.object(repair.locked_file, "locked", changed_before_acquisition):
            repair.repair_names(path, notes)
        self.assertEqual(path.read_text(), current)
        self.assertEqual(notes.getvalue(), "")

    def test_repair_revalidates_collisions_after_acquiring_the_lock(self) -> None:
        path = self.write(self.work / "agents" / "fleet-config.yaml", "fleet: my@fleet\n")
        current = "agents:\n  A@da: {}\n  a_da: {}\n"
        lock = repair.locked_file.locked

        @contextmanager
        def changed_before_acquisition(target):
            with lock(target) as resolved:
                target.write_text(current, encoding="utf-8")
                yield resolved

        notes = io.StringIO()
        with mock.patch.object(repair.locked_file, "locked", changed_before_acquisition):
            with self.assertRaisesRegex(fleet_config.FleetConfigError, "collision"):
                repair.repair_names(path, notes)
        self.assertEqual(path.read_text(), current)
        self.assertEqual(notes.getvalue(), "")


if __name__ == "__main__":
    unittest.main()

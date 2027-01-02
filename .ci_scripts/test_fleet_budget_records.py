"""Budget Records and Writing Records: append-only rules, scopes, repair, and writer serialization."""

from __future__ import annotations

import io
import multiprocessing
import os
import unittest
from datetime import timedelta, timezone
from unittest.mock import patch

from fleet_budget_test_support import NOW, lib, pool_entry, record_entry as entry
from scratch_env import make_temp_dir

records = lib("budget_records")
errors = lib("errors")
yamlio = lib("yamlio")
tools = lib("tools")


def writer(path):
    records.Store(path, io.StringIO()).add(entry(), NOW)


class RecordsCase(unittest.TestCase):
    def setUp(self):
        self.base = make_temp_dir(self)
        self.path = self.base / "budget-records.yaml"
        self.notes = io.StringIO()
        self.store = records.Store(self.path, self.notes)


class RecordsTests(RecordsCase):
    def test_superseded_ended_expired_and_unique_ids(self):
        first = self.store.add(entry(), NOW)
        second = self.store.add(entry(value=102), NOW)
        self.assertEqual(second["supersedes"], first["id"])
        self.assertTrue(second["id"].endswith("-2"))
        self.assertEqual(records.active(self.store.load(), NOW), [second])
        ended = self.store.end(second["id"], NOW, entry()["set_by"])
        self.assertEqual(ended["until"], "2026-12-12T12:00:00Z")
        self.assertEqual(records.active(self.store.load(), NOW), [])
        self.store.add(entry("grant", until="2026-12-12T13:00:00Z"), NOW)
        self.assertEqual(records.active(self.store.load(), NOW + timedelta(hours=1)), [])
        self.assertEqual(len(self.store.load()), 4)

    def test_record_id_uses_utc_with_a_local_clock(self):
        local = NOW.astimezone(timezone(timedelta(hours=-5)))
        saved = self.store.add(entry(), local)
        self.assertEqual(saved["id"], "pro-target-20261212T120000Z")
        self.assertEqual(saved["set_at"], "2026-12-12T12:00:00Z")

    def test_due_values_for_the_shared_line_calculation(self):
        self.assertEqual(records.due_value("start+95h"), timedelta(hours=95))
        self.assertEqual(records.due_value("2026-12-12T12:00:00Z"), NOW)
        self.assertIsNone(records.due_value(None))
        with self.assertRaises(ValueError):
            records.due_value("later")

    def test_future_day_and_fleet_precedence(self):
        self.store.add(entry("day-target", 50, day="2026-12-12", until="2026-12-13T00:00:00Z"), NOW)
        self.store.add(entry("day-target", 60, day="2026-12-13", until="2026-12-14T00:00:00Z"), NOW)
        self.assertEqual(len(records.active(self.store.load(), NOW)), 2)
        self.store.add(entry(value=100), NOW)
        self.store.add(entry(value=90, scope={"fleet": "alpha"}, due="start+95h"), NOW)
        self.store.add(entry("ceiling", 80, scope={"fleet": "beta"}), NOW)
        data = self.store.load()
        self.assertEqual(records.effective_target(data, "pro", NOW, fleet="alpha"), (90, "start+95h"))
        self.assertEqual(records.effective_target(data, "pro", NOW, fleet="beta"), (80, None))
        self.assertEqual(records.effective_target(data, "pro", NOW, fleet="other"), (100, None))
        self.assertEqual(records.day_target(data, "pro", "2026-12-13", NOW), 60)
        self.assertIsNone(records.effective_cap(data, "pro", NOW))
        self.assertEqual(records.effective_target([], "pro", NOW, unit="amount"), (None, None))

    def test_each_kind_rules(self):
        for kind in records.KINDS:
            with self.subTest(kind=kind):
                data = entry(kind)
                if kind in ("hold", "grant"):
                    data["until"] = "2026-12-13T00:00:00Z"
                if kind == "day-target":
                    data.update(day="2026-12-12", until="2026-12-13T00:00:00Z")
                if kind == "cost-hint":
                    data["scope"] = {"model": ["small"]}
                records.validate_record(data, pool_entry())
                if kind in ("target", "day-target", "ceiling", "cap"):
                    with self.assertRaises(errors.FleetError):
                        records.validate_record({**data, "scope": {"agent": "worker"}}, pool_entry())
        records.validate_record(entry("hold"), pool_entry())
        for data in (entry("grant"), entry("cost-hint"), entry("target", due="bad"),
                     entry("cap", day="2026-12-12"), {**entry("hold"), "value": 1}, entry(value=float("nan"))):
            with self.subTest(data=data), self.assertRaises(errors.FleetError):
                records.validate_record(data, pool_entry())
        with self.assertRaises(errors.FleetError):
            records.validate_record(entry("day-target", day="2026-12-12"), pool_entry(unit="amount"))

    def test_repair_and_ambiguous_unchanged(self):
        saved = self.store.add(entry(), NOW)
        text = yamlio.dump_yaml({"records": [saved]}).replace("kind: target", "kind: TARGET")
        self.path.write_text("\ufeff" + text, encoding="utf-8")
        self.assertEqual(self.store.load()[0]["kind"], "target")
        self.assertIn("Note:", self.notes.getvalue())
        bad = "records: []\nrecords:\n  - broken\n"
        self.path.write_text(bad, encoding="utf-8")
        with self.assertRaises(Exception):
            self.store.load()
        self.assertEqual(self.path.read_text(encoding="utf-8"), bad)

    def test_load_repairs_and_preserves_original_without_rewriting_clean_files(self):
        self.assertEqual(self.store.load(), [])
        self.assertEqual(list(self.base.iterdir()), [])
        saved = self.store.add(entry(), NOW)
        drift = "\ufeff" + yamlio.dump_yaml({"records": [saved]}).replace("kind: target", "kind: TARGET")
        self.path.write_text(drift, encoding="utf-8")
        with patch.dict(os.environ, {"TMPDIR": str(self.base)}):
            self.assertEqual(self.store.load(), [saved])
        self.assertEqual(self.path.read_text(encoding="utf-8"),
                         yamlio.dump_file({"records": [saved]}, tools.FLEET_BUDGET))
        copies = list((self.base / "agent-tool-repair" / "fleet-budget").iterdir())
        self.assertEqual(len(copies), 1)
        self.assertEqual(copies[0].read_bytes(), drift.encode("utf-8"))
        self.assertIn("repaired", self.notes.getvalue())
        self.assertNotIn("would repair", self.notes.getvalue())
        self.assertIn("saved the original", self.notes.getvalue())
        before = self.path.stat()
        self.notes.truncate(0)
        self.notes.seek(0)
        self.assertEqual(self.store.load(), [saved])
        after = self.path.stat()
        self.assertEqual((before.st_ino, before.st_mtime_ns), (after.st_ino, after.st_mtime_ns))
        self.assertEqual(self.notes.getvalue(), "")

    def test_ambiguity_prevents_partial_repair_or_copy(self):
        saved = self.store.add(entry(), NOW)
        drift = "\ufeff" + yamlio.dump_yaml({"records": [saved, saved]}).replace("kind: target", "kind: TARGET")
        self.path.write_text(drift, encoding="utf-8")
        before = set(self.base.iterdir())
        with patch.dict(os.environ, {"TMPDIR": str(self.base)}), self.assertRaises(records.cli_tolerance.ToolError):
            self.store.load()
        self.assertEqual(self.path.read_bytes(), drift.encode("utf-8"))
        self.assertEqual(set(self.base.iterdir()), before)
        self.assertEqual(self.notes.getvalue(), "")

    def test_two_writers(self):
        saved = self.store.add(entry(), NOW)
        drift = yamlio.dump_yaml({"records": [saved]}).replace("kind: target", "kind: TARGET")
        self.path.write_text(drift, encoding="utf-8")
        context = multiprocessing.get_context("fork")
        workers = [context.Process(target=writer, args=(self.path,)) for _ in range(2)]
        with patch.dict(os.environ, {"TMPDIR": str(self.base)}):
            for process in workers:
                process.start()
        for process in workers:
            process.join(10)
            self.assertEqual(process.exitcode, 0)
        self.assertEqual(len({row["id"] for row in self.store.load()}), 3)
        self.assertEqual(len(records.active(self.store.load(), NOW)), 1)
        copies = list((self.base / "agent-tool-repair" / "fleet-budget").iterdir())
        self.assertEqual(len(copies), 1)
        self.assertEqual(copies[0].read_text(encoding="utf-8"), drift)


class InvalidStoreTests(RecordsCase):
    def test_invalid_store_is_never_rewritten(self):
        saved = self.store.add(entry(), NOW)
        variants = [
            {"records": [saved, dict(saved)]},
            {"records": [{**saved, "id": "wrong-id"}]},
            {"records": [saved, {**saved, "id": saved["id"] + "-2"}]},
            {"records": [{**saved, "supersedes": "missing"}]},
            {"records": [{**saved, "source": {"text": "words", "date": "yesterday"}}]},
            {"records": [{**saved, "kind": "unknown"}]},
            {"records": [{**saved, "scope": {"model": ["small"]}}]},
            {"records": [{**saved, "due": "2026-12-13T12:00:00Z", "kind": "cap"}]},
            {"records": [{**saved, "until": "tomorrow"}]},
            {"records": [{**saved, "extra": "unknown"}]},
            {"records": ["broken"]},
            [],
            None,
        ]
        for data in variants:
            text = "null\n" if data is None else yamlio.dump_yaml(data)
            self.path.write_text(text, encoding="utf-8")
            with self.subTest(data=data), self.assertRaises(Exception):
                self.store.load()
            self.assertEqual(self.path.read_text(encoding="utf-8"), text)

    def test_invalid_store_error_names_the_file_and_remedy(self):
        self.path.write_text("records:\n  - unknown\n", encoding="utf-8")
        with self.assertRaises(Exception) as caught:
            self.store.load()
        self.assertIn(f"{self.path}:1:", str(caught.exception))
        self.assertIn("restore", str(caught.exception))

    def test_day_target_supersedes_only_same_day_and_scope(self):
        first = self.store.add(entry("day-target", 50, day="2026-12-12", until="2026-12-13T00:00:00Z"), NOW)
        future = self.store.add(entry("day-target", 60, day="2026-12-13", until="2026-12-14T00:00:00Z"), NOW)
        replacement = self.store.add(entry("day-target", 55, day="2026-12-12", until="2026-12-13T00:00:00Z"), NOW)
        self.assertEqual(replacement["supersedes"], first["id"])
        self.assertIn(future, records.active(self.store.load(), NOW))
        self.assertEqual(records.day_target(self.store.load(), "pro", "2026-12-12", NOW), 55)
        self.store.add(entry("cap", 110), NOW)
        self.store.add(entry("cap", 90, scope={"fleet": "alpha"}), NOW)
        self.assertEqual(records.effective_cap(self.store.load(), "pro", NOW, fleet="alpha"), 90)
        self.assertEqual(records.effective_cap(self.store.load(), "pro", NOW, fleet="beta"), 110)

    def test_end_missing_and_shorthand_ambiguity(self):
        for fleet in ("alpha", "beta"):
            self.store.add(entry(scope={"fleet": fleet}), NOW)
        with self.assertRaises(errors.FleetError) as caught:
            self.store.end("pro", NOW, entry()["set_by"], "target")
        self.assertIn("pro-target-20261212T120000Z", str(caught.exception))
        with self.assertRaises(errors.FleetError):
            self.store.end("missing", NOW, entry()["set_by"])


if __name__ == "__main__":
    unittest.main()

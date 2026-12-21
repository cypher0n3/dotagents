#!/usr/bin/env python3
"""Offline tests for the shared file_repair helper and each file's kind (docs/specs/file-repair.md)."""

from __future__ import annotations

import dataclasses
import io
import os
import stat
import unittest
from pathlib import Path
from unittest import mock

import scratch_env
from agent_fleet_test_support import lib
from decision_log_test_support import LogTestCase, yaml_lite
from test_decision_log_rules import VALID
from yaml_lite_test_support import import_lib
from scratch_env import make_temp_dir

scratch_env.isolate()

file_repair = import_lib("file_repair")
locked_file = import_lib("locked_file")
repair_kinds = lib("repair_kinds")

SCHEMA = {"type": "object", "additionalProperties": False,
          "properties": {"status": {"type": "string", "enum": ["open", "done"]},
                         "mode": {"type": "string", "enum": ["Ab", "aB", "x"]},
                         "created": {"type": "string"}, "tags": {"type": "array", "items": {"type": "string"}},
                         "n": {"type": "integer"}}}


def write_yaml(data: object, path: Path) -> None:
    locked_file.write_text_atomic(path, yaml_lite.dumps(data))


def kind(**extra: object) -> object:
    return file_repair.Kind(lock=locked_file.locked, write=write_yaml, schema=SCHEMA,
                            timestamp_keys=frozenset({"created"}),
                            timestamp_written=lambda value: value.endswith("Z") and "T" in value, **extra)


class HelperCase(unittest.TestCase):
    def setUp(self) -> None:
        temp = make_temp_dir(self)
        self.dir = temp / "repo"
        self.dir.mkdir()
        self.tmp = temp / "tmp"
        patcher = mock.patch.dict(os.environ, {"TMPDIR": str(self.tmp)})
        patcher.start()
        self.addCleanup(patcher.stop)
        self.path = self.dir / "file.yaml"

    def repair(self, text: str | bytes, file_kind: object = None, dry_run: bool = False) -> tuple[object, str]:
        if isinstance(text, str):
            self.path.write_text(text, encoding="utf-8", newline="")
        else:
            self.path.write_bytes(text)
        err = io.StringIO()
        data = file_repair.load_repaired(self.path, file_kind or kind(), "tool", err, dry_run)
        return data, err.getvalue()

    def copies(self) -> list[Path]:
        folder = self.tmp / "agent-tool-repair" / "tool"
        return sorted(folder.iterdir()) if folder.is_dir() else []


class DriftTests(HelperCase):
    def test_each_drift_class_is_repaired_and_reported(self) -> None:
        for text, expected, what in (
                ("status: Open\n", {"status": "open"}, "read status Open as open"),
                ("created: 2026-12-11 10:00\n", {"created": "2026-12-11T10:00:00Z"},
                 "read created 2026-12-11 10:00 as 2026-12-11T10:00:00Z"),
                ("tags: [a, b]\n", {"tags": ["a", "b"]}, "rewrote the inline collection at line 1 in block style"),
                ("n: 1\nstatus: open\nn: 1\n", {"n": 1, "status": "open"}, "dropped the repeated key n at line 3"),
                ("\ufeffn: 1\n", {"n": 1}, "dropped the byte order mark"),
                ("n: 1\r\nstatus: open\r\n", {"n": 1, "status": "open"}, "read CRLF line ends as LF")):
            with self.subTest(what=what):
                data, err = self.repair(text)
                self.assertEqual(data, expected)
                self.assertEqual(yaml_lite.load(self.path), expected)
                self.assertIn(f"Note: repaired {self.path}: {what}\n", err)
                self.assertNotIn("\r", self.path.read_text(encoding="utf-8", newline=""))
                self.assertNotIn("\ufeff", self.path.read_text(encoding="utf-8"))

    def test_a_clean_file_is_left_alone_with_no_copy_and_no_output(self) -> None:
        before = "status: open\ncreated: '2026-12-11T10:00:00Z'\n"
        data, err = self.repair(before)
        self.assertEqual((data, err), ({"status": "open", "created": "2026-12-11T10:00:00Z"}, ""))
        self.assertEqual(self.path.read_text(encoding="utf-8"), before)
        self.assertEqual(self.copies(), [])

    def test_keys_out_of_schema_order_are_reordered_with_unlisted_keys_last(self) -> None:
        schema = {"type": "object", "properties": {"a": {}, "b": {"properties": {"x": {}, "y": {}}}}}
        loose = file_repair.Kind(lock=locked_file.locked, write=write_yaml, schema=schema)
        data, err = self.repair("z: 0\nb:\n  y: 1\n  x: 2\na: 3\nw: 4\n", loose)
        self.assertEqual([list(data), list(data["b"])], [["a", "b", "z", "w"], ["x", "y"]])
        self.assertIn("put the keys of the top level in the schema order", err)
        self.assertIn("put the keys of b in the schema order", err)
        self.assertEqual(self.path.read_text(encoding="utf-8"), "a: 3\nb:\n  x: 2\n  y: 1\nz: 0\nw: 4\n")

    def test_dry_run_reports_and_writes_nothing(self) -> None:
        _, err = self.repair("status: DONE\n", dry_run=True)
        self.assertEqual(err, f"Note: would repair {self.path}: read status DONE as done\n")
        self.assertEqual(self.path.read_text(encoding="utf-8"), "status: DONE\n")
        self.assertEqual(self.copies(), [])

    def test_kind_extra_repairs_run_and_report(self) -> None:
        def extra(data: dict, _text: str) -> list[str]:
            if data.get("n") != 2:
                data["n"] = 2
                return ["set n to 2"]
            return []
        data, err = self.repair("n: 1\n", kind(normalise=extra))
        self.assertEqual(data, {"n": 2})
        self.assertIn("set n to 2", err)


class EditingTests(HelperCase):
    def counted_kind(self) -> tuple[object, list[Path]]:
        """A kind whose lock records each path it locks."""
        taken: list[Path] = []

        def lock(path: Path):
            taken.append(path)
            return locked_file.locked(path)
        return dataclasses.replace(kind(), lock=lock), taken

    def test_editing_takes_the_lock_once_and_yields_the_repaired_data_already_written(self) -> None:
        self.path.write_text("status: Open\n", encoding="utf-8")
        counted, taken = self.counted_kind()
        err = io.StringIO()
        with file_repair.editing(self.path, counted, "tool", err) as data:
            self.assertEqual(data, {"status": "open"})
            self.assertEqual(self.path.read_text(encoding="utf-8"), "status: open\n")
        self.assertEqual(taken, [self.path])
        self.assertIn(f"Note: repaired {self.path}: read status Open as open", err.getvalue())

    def test_editing_in_a_dry_run_writes_nothing(self) -> None:
        self.path.write_text("status: Open\n", encoding="utf-8")
        err = io.StringIO()
        with file_repair.editing(self.path, kind(), "tool", err, dry_run=True) as data:
            self.assertEqual(data, {"status": "open"})
        self.assertEqual(self.path.read_text(encoding="utf-8"), "status: Open\n")
        self.assertIn("would repair", err.getvalue())

    def test_load_held_repairs_without_taking_the_lock(self) -> None:
        self.path.write_text("status: Open\n", encoding="utf-8")
        counted, taken = self.counted_kind()
        data = file_repair.load_held(self.path, counted, "tool", io.StringIO())
        self.assertEqual((data, taken), ({"status": "open"}, []))
        self.assertEqual(self.path.read_text(encoding="utf-8"), "status: open\n")


class AmbiguityTests(HelperCase):
    def assert_refused(self, text: str, message: str, file_kind: object = None) -> None:
        with self.assertRaises(file_repair.RepairError) as caught:
            self.repair(text, file_kind)
        self.assertIn(message, str(caught.exception))
        self.assertTrue(str(caught.exception).startswith(f"{self.path}:"))
        self.assertEqual(self.path.read_text(encoding="utf-8"), text)
        self.assertEqual(self.copies(), [])

    def test_each_ambiguity_names_the_file_line_and_remedy(self) -> None:
        self.assert_refused("n: 1\nn: 2\n", "file.yaml:2: duplicate key 'n' at lines 1 and 2 differ; "
                                            "keep one of the two values of n and delete the other")
        self.assert_refused("status: Open\nextra: 1\n", "file.yaml:2: $: additional property 'extra' is not allowed")
        self.assert_refused("mode: AB\n", "file.yaml:1: mode: 'AB' equals Ab, aB once case is ignored")
        self.assert_refused("tags: [a\n", "file.yaml:1: multi-line flow collections are not supported")
        self.assert_refused("status: Open\n", "file.yaml:1: missing reference; edit that line",
                            kind(check=lambda _data: "missing reference"))

    def test_a_file_that_is_not_utf8_names_the_line_and_is_left_unchanged(self) -> None:
        original = b"status: open\nnote: caf\xe9\n"
        with self.assertRaises(file_repair.RepairError) as caught:
            self.repair(original)
        self.assertEqual(str(caught.exception),
                         f"{self.path}:2: the file is not UTF-8 text; rewrite that line in UTF-8")
        self.assertEqual(self.path.read_bytes(), original)
        self.assertEqual(self.copies(), [])

    def test_an_identical_line_in_a_sibling_mapping_does_not_mask_a_conflicting_duplicate(self) -> None:
        text = "tasks:\n- id: a\n  title: x\n- id: b\n  title: y\n  title: x\n"
        self.assert_refused(text, "file.yaml:6: duplicate key 'title' at lines 5 and 6 differ",
                            file_repair.Kind(lock=locked_file.locked, write=write_yaml))

    def test_duplicate_block_scalars_compare_by_value_and_never_merge(self) -> None:
        loose = file_repair.Kind(lock=locked_file.locked, write=write_yaml)
        self.assert_refused("notes: |\n  one\nnotes: |\n  two\n",
                            "file.yaml:3: duplicate key 'notes' at lines 1 and 3 differ", loose)
        self.assert_refused("a:\n  b: 1\na:\n  b: 2\n", "file.yaml:3: duplicate key 'a' at lines 1 and 3 differ",
                            loose)
        data, err = self.repair("notes: |\n  one\nnotes: |\n  one\nn: 1\n", loose)
        self.assertEqual(data, {"notes": "one\n", "n": 1})
        self.assertIn("dropped the repeated key notes at line 3", err)


class CopyTests(HelperCase):
    def test_the_copy_holds_the_original_bytes_in_the_temporary_directory_only(self) -> None:
        original = b"status: Open\r\n"
        _, err = self.repair(original)
        [copy] = self.copies()
        self.assertEqual(copy.read_bytes(), original)
        self.assertRegex(copy.name, r"^\d{8}T\d{6}Z-file\.yaml$")
        self.assertEqual(stat.S_IMODE(copy.stat().st_mode), 0o600)
        self.assertEqual(stat.S_IMODE(copy.parent.stat().st_mode), 0o700)
        self.assertEqual(stat.S_IMODE(copy.parent.parent.stat().st_mode), 0o700)
        self.assertEqual(sorted(p.name for p in self.dir.iterdir()), ["file.yaml", "file.yaml.lock"])
        self.assertTrue(err.endswith(f"Note: saved the original as {copy}; the temporary directory may be cleared, "
                                     "so move the copy to a permanent location if you want to keep it\n"))
        self.assertLess(err.index("repaired"), err.index("saved the original"))

    def test_a_taken_name_gets_a_number_suffix(self) -> None:
        with mock.patch.object(file_repair.repair, "datetime") as clock:
            clock.now.return_value.__format__ = lambda _self, _spec: "20261211T100000Z"
            self.repair("status: Open\n")
            self.repair("status: Done\n")
        self.assertEqual([p.name for p in self.copies()], ["20261211T100000Z-file.yaml",
                                                           "20261211T100000Z-file.yaml-1"])

    def test_a_copy_that_cannot_be_made_leaves_the_file_unchanged(self) -> None:
        self.tmp.write_text("not a directory", encoding="utf-8")
        with self.assertRaises(file_repair.RepairError) as caught:
            self.repair("status: Open\n")
        self.assertIn("cannot save a copy", str(caught.exception))
        self.assertEqual(self.path.read_text(encoding="utf-8"), "status: Open\n")


class DecisionLogKindTests(LogTestCase):
    def test_a_read_only_command_normalises_its_view_without_rewriting(self) -> None:
        text = VALID.replace("status: open", "status: Open").replace("last_ruling: 1", "last_ruling: 0")
        text = text.replace("created: '2026-12-11T10:00:00Z'\n  last_ruling",
                            "created: 2026-12-11 05:00-05:00\n  last_ruling")
        self.path.write_text(text, encoding="utf-8")
        code, _, err = self.run_cli("list")
        self.assertEqual(code, 0, err)
        self.assertIn("read open[0].status Open as open", err)
        self.assertIn("set meta.last_ruling to 1", err)
        self.assertIn("read meta.created 2026-12-11 05:00-05:00 as 2026-12-11T10:00:00Z", err)
        self.assertEqual(self.path.read_text(encoding="utf-8"), text)
        data = self.data()
        self.assertEqual((data["meta"]["last_ruling"], data["open"][0]["status"]), (0, "Open"))
        self.assertIn("would repair", self.run_cli("list")[2])

    def test_an_explicit_log_mutation_still_repairs_the_original(self) -> None:
        text = VALID.replace("status: open", "status: Open").replace("last_ruling: 1", "last_ruling: 0")
        self.path.write_text(text, encoding="utf-8")
        self.add("A further choice?")
        data = self.data()
        self.assertEqual((data["meta"]["last_ruling"], data["open"][0]["status"]), (1, "open"))
        self.assertNotEqual(self.path.read_text(encoding="utf-8"), text)

    def test_a_reference_to_a_missing_card_is_refused(self) -> None:
        self.path.write_text(VALID.replace("    key: k\n", "    key: k\n    follows: Q\n", 1).replace(
            "status: open", "status: OPEN"), encoding="utf-8")
        code, _, err = self.run_cli("list")
        self.assertEqual(code, 1)
        self.assertIn("follows unknown card Q", err)
        self.assertTrue(err.startswith(f"Error: {self.path}:"))


class FleetKindTests(HelperCase):
    def test_the_watch_list_collapses_a_repeated_agent(self) -> None:
        data, err = self.repair("captain:\n  - a\n  - b\n  - a\n", repair_kinds.WATCH)
        self.assertEqual(data, {"captain": ["a", "b"]})
        self.assertIn("collapsed a repeated agent under captain captain", err)

    def test_the_event_log_requotes_plain_and_single_quoted_items(self) -> None:
        data, err = self.repair("- \"2026 a\"\n- 2026 b\n- '2026 c'\n", repair_kinds.EVENTS)
        self.assertEqual(data, ["2026 a", "2026 b", "2026 c"])
        self.assertEqual(self.path.read_text(encoding="utf-8"), '- "2026 a"\n- "2026 b"\n- "2026 c"\n')
        self.assertIn("re-quoted the item at line 2 with double quotes", err)
        self.assertIn("re-quoted the item at line 3 with double quotes", err)

    def test_the_policy_refuses_an_unknown_field_while_repairing(self) -> None:
        policy = lib("policy")
        base = yaml_lite.dumps(policy.DEFAULT_POLICY)
        with self.assertRaises(file_repair.RepairError):
            self.repair((base + "bogus: 1\n").replace("\n", "\r\n"), repair_kinds.POLICY)
        self.assertEqual(self.copies(), [])

    def test_a_policy_the_store_wrote_is_not_drift(self) -> None:
        policy = lib("policy")
        store = policy.PolicyStore(self.dir)
        env = {"HOME": str(self.dir)}
        store.edit(lambda data: data["captains"].append(policy.new_captain("work_area", str(self.dir), env)))
        store.update("tick_seconds", 300, env)
        store.update("prompting.cooldown_seconds", 100, env)
        err = io.StringIO()
        file_repair.load_repaired(store.policy_path, repair_kinds.POLICY, "tool", err)
        self.assertEqual((err.getvalue(), self.copies()), ("", []))


if __name__ == "__main__":
    unittest.main()

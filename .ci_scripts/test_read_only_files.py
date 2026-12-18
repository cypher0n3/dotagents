"""Read commands preserve source bytes and resolve legacy policy paths without moving them."""

from __future__ import annotations

import dataclasses
import io
from unittest import mock

from agent_fleet_test_support import lib, make_work_root
from decision_log_test_support import LogTestCase, yaml_lite
from test_agent_fleet_policy import CliCase, NOW
from test_decision_log_rules import VALID
from test_file_repair import HelperCase, kind
from todos_test_support import FIXTURE, CliTestCase
from yaml_lite_test_support import import_lib

file_repair = import_lib("file_repair")
schema_lite = import_lib("schema_lite")
paths = lib("paths")
meter_cli = lib("meter_cli")


class PolicyReadTests(CliCase):
    """Policy display, queries and validation do not become implicit writers."""

    def policy_bytes(self) -> bytes:
        self.seed()
        data = yaml_lite.load(self.dir / "policy.yaml")
        data["prompting"] = dict(reversed(list(data["prompting"].items())))
        return ("\ufeff# operator note\r\n" + yaml_lite.dumps(data).replace("\n", "\r\n")).encode("utf-8")

    def test_each_policy_read_preserves_order_comments_and_line_endings(self) -> None:
        content = self.policy_bytes()
        path = self.dir / "policy.yaml"
        for command in (("show",), ("get", "prompting"), ("prompt",), ("check",),
                        ("watch", "show"), ("grant", "list")):
            with self.subTest(command=command):
                path.write_bytes(content)
                before = path.stat()
                code, _out, err = self.cli(*command)
                self.assertEqual(code, 0, err)
                self.assertEqual(path.read_bytes(), content)
                self.assertEqual((path.stat().st_ino, path.stat().st_mtime_ns),
                                 (before.st_ino, before.st_mtime_ns))
                self.assertNotIn("repaired", err)

    def test_policy_and_watch_reads_keep_tolerant_views_in_memory(self) -> None:
        content = self.policy_bytes() + b"notify:\r\n  desktop: Auto\r\n"
        path = self.dir / "policy.yaml"
        path.write_bytes(content)
        code, out, err = self.cli("get", "notify.desktop")
        self.assertEqual((code, out), (0, "auto\n"), err)
        self.assertIn("would repair", err)
        self.assertEqual(path.read_bytes(), content)
        watch = self.dir / "hang_watch.yaml"
        raw = b"captain: [coder, coder]\n"
        watch.write_bytes(raw)
        code, out, err = self.cli("watch", "show")
        self.assertEqual(code, 0, err)
        self.assertEqual(yaml_lite.loads(out), {"captain": ["coder"]})
        self.assertEqual(watch.read_bytes(), raw)

    def test_notional_gate_uses_the_read_only_normalized_policy(self) -> None:
        work = make_work_root(self.home, ("worker",))
        self.env["AGENT_WORK_ROOT"] = str(work)
        work.joinpath("agents", "fleet-config.yaml").write_text(
            "root: agents\nagents:\n  worker:\n    purpose: Checks work.\n    kind: pi\n", encoding="utf-8")
        content = self.policy_bytes() + b"notify:\r\n  desktop: Auto\r\n"
        path = self.dir / "policy.yaml"
        path.write_bytes(content)
        code, _out, err = self.cli("notional-gate", "worker", "--kind", "pi", "--model", "m", "--effort", "high")
        self.assertIn(code, (0, 3), err)
        self.assertNotIn("invalid policy", err)
        self.assertEqual(path.read_bytes(), content)

    def test_legacy_policy_lookup_does_not_move_or_change_the_file(self) -> None:
        content = self.policy_bytes()
        old = self.home / "cfg" / "fleet-monitor" / "alpha"
        old.parent.mkdir()
        self.dir.rename(old)
        (old / "policy.yaml").write_bytes(content)
        code, _out, err = self.cli("show")
        self.assertEqual(code, 0, err)
        self.assertTrue(old.is_dir())
        self.assertFalse(self.dir.exists())
        self.assertEqual((old / "policy.yaml").read_bytes(), content)

    def test_check_resolves_all_legacy_fleets_without_adopting_them(self) -> None:
        content = self.policy_bytes()
        old = self.home / "cfg" / "fleet-monitor" / "alpha"
        old.parent.mkdir()
        self.dir.rename(old)
        (old / "policy.yaml").write_bytes(content)
        peer = old.parent / "beta"
        peer.mkdir()
        (peer / "policy.yaml").write_bytes(content)
        code, _out, err = self.cli("check")
        self.assertEqual(code, 0, err)
        self.assertTrue(old.is_dir())
        self.assertTrue(peer.is_dir())
        self.assertFalse(self.dir.exists())
        self.assertFalse((self.dir.parent / "beta").exists())
        self.assertEqual((old / "policy.yaml").read_bytes(), content)
        self.assertEqual((peer / "policy.yaml").read_bytes(), content)

    def test_meter_and_notional_policy_lookup_only_resolves_the_path(self) -> None:
        content = self.policy_bytes()
        old = self.home / "cfg" / "fleet-monitor" / "alpha"
        old.parent.mkdir()
        self.dir.rename(old)
        (old / "policy.yaml").write_bytes(content)
        edges = meter_cli.Io(env=self.env, home=self.home, cwd=self.home, now=lambda: NOW,
                             out=io.StringIO(), err=io.StringIO())
        self.assertTrue(meter_cli.load_fleet("alpha", edges).policy)
        self.assertTrue(old.is_dir())
        self.assertFalse(self.dir.exists())
        self.assertEqual((old / "policy.yaml").read_bytes(), content)

    def test_explicit_fleet_move_preserves_policy_bytes_exactly(self) -> None:
        content = self.policy_bytes()
        old = self.home / "cfg" / "fleet-monitor" / "alpha"
        old.parent.mkdir()
        self.dir.rename(old)
        (old / "policy.yaml").write_bytes(content)
        self.assertEqual(paths.config_dir(self.env, self.home, "alpha", adopt=True), self.dir)
        self.assertFalse(old.exists())
        self.assertEqual((self.dir / "policy.yaml").read_bytes(), content)

    def test_watch_show_leaves_duplicate_entries_for_an_explicit_edit(self) -> None:
        self.seed()
        watch = self.dir / "hang_watch.yaml"
        content = b"# watch order\r\ncaptain:\r\n  - coder\r\n  - coder\r\n"
        watch.write_bytes(content)
        self.cli("watch", "show")
        self.assertEqual(watch.read_bytes(), content)

    def test_watch_edit_does_not_rewrite_the_policy_it_only_reads(self) -> None:
        content = self.policy_bytes()
        path = self.dir / "policy.yaml"
        path.write_bytes(content)
        code, _out, err = self.cli("watch", "add", "captain", "coder")
        self.assertEqual(code, 0, err)
        self.assertEqual(path.read_bytes(), content)
        self.assertIn("coder", (self.dir / "hang_watch.yaml").read_text(encoding="utf-8"))

    def test_an_explicit_policy_update_still_repairs_and_validates(self) -> None:
        content = self.policy_bytes()
        path = self.dir / "policy.yaml"
        path.write_bytes(content)
        code, _out, err = self.cli("set", "tick_seconds", "300")
        self.assertEqual(code, 0, err)
        self.assertIn("repaired", err)
        self.assertNotEqual(path.read_bytes(), content)
        self.assertEqual(yaml_lite.load(path)["tick_seconds"], 300)


class DecisionLogReadTests(LogTestCase):
    """A decision-log read can normalize its view without persisting that view."""

    def test_all_log_reads_leave_schema_order_and_bytes_unchanged(self) -> None:
        content = ("\ufeff# hand maintained\r\n" + VALID.replace("\n", "\r\n")).encode("utf-8")
        for command in (("list",), ("show", "A"), ("check", "A"), ("export", "--session", "example")):
            with self.subTest(command=command):
                self.path.write_bytes(content)
                before = self.path.stat()
                self.run_cli(*command)
                self.assertEqual(self.path.read_bytes(), content)
                self.assertEqual((self.path.stat().st_ino, self.path.stat().st_mtime_ns),
                                 (before.st_ino, before.st_mtime_ns))


class TodoReadTests(CliTestCase):
    """List and show keep inline notation and the original file on disk."""

    def test_task_list_and_show_are_read_only(self) -> None:
        content = ("\ufeff# tasks\r\n" + FIXTURE.replace("\n", "\r\n")).encode("utf-8")
        for command in (("list",), ("show", "parent"), ("meta", "--show"), ("meta",)):
            with self.subTest(command=command):
                self.path.write_bytes(content)
                code, _out, err = self.cli(*command)
                self.assertEqual(code, 0, err)
                self.assertEqual(self.path.read_bytes(), content)


class SharedReaderTests(HelperCase):
    """Parsing and preview normalisation never acquire a writer lock or invoke a writer."""

    def test_yaml_and_schema_reads_preserve_source_bytes(self) -> None:
        content = b"\xef\xbb\xbf# order\r\nn: 1\r\nstatus: open\r\n"
        self.path.write_bytes(content)
        data = yaml_lite.load(self.path)
        schema_lite.validate(data, {"type": "object"})
        self.assertEqual(self.path.read_bytes(), content)

    def test_repair_dry_run_never_takes_a_write_lock(self) -> None:
        content = b"status: Open\r\n"
        self.path.write_bytes(content)
        file_kind = kind()
        with mock.patch.object(file_repair.repair, "save_copy") as copy:
            lock = mock.Mock(side_effect=AssertionError("a read tried to take the write lock"))
            writer = mock.Mock(side_effect=AssertionError("a read tried to write"))
            file_kind = dataclasses.replace(file_kind, lock=lock, write=writer)
            data = file_repair.load_repaired(self.path, file_kind, "test", io.StringIO(), dry_run=True)
        self.assertEqual(data["status"], "open")
        self.assertEqual(self.path.read_bytes(), content)
        lock.assert_not_called()
        writer.assert_not_called()
        copy.assert_not_called()

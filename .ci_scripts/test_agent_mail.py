#!/usr/bin/env python3
"""Tests for agent_mail.py (docs/specs/agent-mail.md)."""

from __future__ import annotations

import importlib
import json
import os
import subprocess
import sys
import unittest
from pathlib import Path
from unittest import mock

from agent_fleet_test_support import SCRIPTS, agent, call_main, lib
from scratch_env import make_temp_dir

mail = lib("mail")
mail_cli = lib("mail_cli")
herdr = lib("herdr")
yaml_lite = lib("yamlio").yaml_lite
caller = importlib.import_module("fleet_config.caller")

SCRIPT = SCRIPTS / "agent_mail.py"
NOW = 1_797_585_000.0  # 2026-12-18T09:10:00Z
CONFIG = ("fleet: \"myfleet\"\nagents:\n  FleetLead:\n    purpose: Leads.\n    kind: codex\n"
          "  builder-1:\n    purpose: Builds.\n    kind: codex\n    lane: builders\n"
          "  builder-2:\n    purpose: Builds.\n    kind: codex\n    lane: builders\n")


class MailCase(unittest.TestCase):
    def setUp(self) -> None:
        self.root = make_temp_dir(self)
        self.work = self.root / "work"
        for home in ("fleetlead", "+builders/builder-1", "+builders/builder-2"):
            (self.work / "agents" / home).mkdir(parents=True)
        (self.work / "agents" / "fleet-config.yaml").write_text(CONFIG, encoding="utf-8")
        self.env = {"HOME": str(self.root / "home"), "XDG_CONFIG_HOME": str(self.root / "cfg"),
                    "AGENT_WORK_ROOT": str(self.work)}
        self.cwd = self.work
        self.clock = NOW
        self.agents = [agent("w1:p1", "fleetlead", workspace_id="w1")]
        self.herdr_calls: list[list[str]] = []
        self.notices: list[tuple[str, str, str, bool]] = []
        self.notice_result: tuple[bool, str] = (True, "")

    def herdr_run(self, argv: list[str]) -> str:
        self.herdr_calls.append(argv)
        if argv[:2] == ["agent", "get"]:
            found = [record for record in self.agents if record["pane_id"] == argv[2]]
            return json.dumps({"result": {"agent": found[0] if found else {}}})
        if argv[:2] == ["workspace", "list"]:
            return '{"result": {"workspaces": [{"workspace_id": "w1", "label": "Atlas"}]}}'
        raise herdr.HerdrUnavailable("herdr not found in PATH")

    def notify(self, recipient: str, sender: str, text: str, external: bool) -> tuple[bool, str]:
        """Stand in for the safe-send gate, which needs a live herdr pane; record the call and return the result."""
        self.notices.append((recipient, sender, text, external))
        return self.notice_result

    def mail(self, *argv: str) -> tuple[int, str, str]:
        return call_main(mail_cli.main, list(argv), lambda out, err: mail_cli.Io(
            env=self.env, cwd=self.cwd, now=lambda: self.clock, out=out, err=err, herdr_run=self.herdr_run,
            notifier=self.notify))

    def inbox(self, name: str = "fleetlead") -> Path:
        lane = "+builders/" if name.startswith("builder") else ""
        return self.work / "agents" / f"{lane}{name}" / "_inbox"

    def send(self, *argv: str) -> dict:
        code, out, err = self.mail("send", *argv)
        self.assertEqual(code, 0, err)
        return yaml_lite.loads(out)


class SendTests(MailCase):
    def test_send_writes_front_matter_and_creates_the_missing_inbox(self) -> None:
        code, out, err = self.mail("send", "Builder-1", "--from", "fleetlead", "--subject", "Review needed",
                                   "--text", "Please review.\\nThanks.")
        self.assertEqual(code, 0, err)
        result = yaml_lite.loads(out)
        inbox = self.inbox("builder-1")
        self.assertEqual(result, {"id": "20261218T091000Z-FleetLead",
                                  "path": str(inbox / "20261218T091000Z-FleetLead.md"), "notified": True})
        self.assertEqual((inbox / "20261218T091000Z-FleetLead.md").read_text(encoding="utf-8"),
                         '---\nfrom: "FleetLead@myfleet"\nto: "builder-1"\nsent: "2026-12-18T09:10:00Z"\n'
                         'subject: "Review needed"\n---\nPlease review.\nThanks.\n')
        for path in (inbox, inbox / "read", inbox / ".gitignore"):
            self.assertIn(f"Note: created {path}\n", err)
        self.assertIn("Note: read Builder-1 as builder-1", err)
        self.assertIn("Note: read fleetlead as FleetLead", err)

    def test_a_clash_adds_a_suffix_and_subject_is_optional(self) -> None:
        first = self.send("fleetlead", "--from", "FleetLead", "--text", "one")
        second = self.send("fleetlead", "--from", "FleetLead", "--text", "two")
        self.assertEqual(second["id"], first["id"] + "-2")
        self.assertNotIn("subject:", Path(second["path"]).read_text(encoding="utf-8"))
        self.assertEqual(Path(first["path"]).read_text(encoding="utf-8").rsplit("---\n", 1)[1], "one\n")

    def test_file_text_and_synonyms(self) -> None:
        source = self.root / "body.md"
        source.write_text("From a file.\n", encoding="utf-8")
        sent = self.send("--to", "fleetlead", "--from", "fleetlead", "--text-file", str(source), "--title", "T")
        self.assertTrue(Path(sent["path"]).read_text(encoding="utf-8").endswith('subject: "T"\n---\nFrom a file.\n'))
        sent = self.send("fleetlead", "--from", "fleetlead", "--msg", "short")
        self.assertTrue(Path(sent["path"]).read_text(encoding="utf-8").endswith("---\nshort\n"))

    def test_sender_from_the_agent_folder_then_the_pane(self) -> None:
        self.cwd = self.work / "agents" / "fleetlead"
        _, _, err = self.mail("send", "fleetlead", "--text", "x")
        self.assertIn("Note: defaulted --from to FleetLead@myfleet", err)
        self.cwd = self.work
        (self.work / "agents" / "fleet-config.yaml").write_text(CONFIG.replace('fleet: "myfleet"\n', ""),
                                                                encoding="utf-8")
        self.env["HERDR_PANE_ID"] = "w1:p1"
        sent = self.send("fleetlead", "--text", "x")
        self.assertIn('from: "FleetLead@atlas"', Path(sent["path"]).read_text(encoding="utf-8"))

    def test_no_sender_is_a_usage_error(self) -> None:
        code, _, err = self.mail("send", "fleetlead", "--text", "x")
        self.assertEqual(code, 2)
        self.assertIn("--from", err)
        self.env["HERDR_PANE_ID"] = "w9:p9"
        code, _, err = self.mail("send", "fleetlead", "--text", "x")
        self.assertEqual(code, 2)
        self.assertIn("pass --from", err)

    def test_a_near_name_is_refused_and_no_inbox_is_written(self) -> None:
        before = sorted(str(path) for path in self.work.rglob("*"))
        code, _, err = self.mail("send", "builder-11", "--from", "fleetlead", "--text", "x")
        self.assertEqual(code, 1)
        self.assertIn("unknown agent 'builder-11'; did you mean builder-1", err)
        self.assertEqual(sorted(str(path) for path in self.work.rglob("*")), before)

    def test_refused_names_create_nothing(self) -> None:
        cases = {("ghost",): "unknown agent 'ghost'", ("builders",): "lane 'builders' is not a message address",
                 ("fleetlead", "--from", "operator-x"): "reserved",
                 ("fleetlead", "--from", "stranger"): "unknown agent 'stranger'"}
        for argv, message in cases.items():
            with self.subTest(argv=argv):
                extra = () if "--from" in argv else ("--from", "fleetlead")
                code, _, err = self.mail("send", *argv, *extra, "--text", "x")
                self.assertEqual(code, 1, err)
                self.assertIn(message, err)
        self.assertFalse(self.inbox().exists())

    def test_daemon_may_send_as_fleet_monitor_outside_a_pane_only(self) -> None:
        sent = self.send("fleetlead", "--from", "fleet-monitor", "--text", "wake")
        self.assertIn('from: "fleet-monitor@myfleet"', Path(sent["path"]).read_text(encoding="utf-8"))
        self.env["HERDR_PANE_ID"] = "w1:p1"
        code, _, err = self.mail("send", "fleetlead", "--from", "fleet-monitor", "--text", "x")
        self.assertEqual(code, 1)
        self.assertIn("reserved", err)

    def test_text_usage_errors(self) -> None:
        for argv in (("--text", "  "), ()):
            with self.subTest(argv=argv):
                code, _, err = self.mail("send", "fleetlead", "--from", "fleetlead", *argv)
                self.assertEqual(code, 2, err)
        code, _, err = self.mail("send", "--from", "fleetlead", "--text", "x")
        self.assertEqual(code, 2)
        self.assertIn("AGENT", err)

    def test_more_usage_errors(self) -> None:
        cases = (("fleetlead", "--to", "builder-1", "--text", "x"), ("fleetlead", "--file", str(self.root / "none")))
        for argv in cases:
            with self.subTest(argv=argv):
                code, _, err = self.mail("send", *argv, "--from", "fleetlead")
                self.assertEqual(code, 2, err)
        self.env["HERDR_PANE_ID"] = "w1:p1"
        self.agents = []
        self.herdr_run = lambda argv: (_ for _ in ()).throw(herdr.HerdrUnavailable("down"))
        code, _, err = self.mail("send", "fleetlead", "--text", "x")
        self.assertEqual(code, 2)
        self.assertIn("herdr cannot name pane w1:p1: down; pass --from", err)

    def test_without_a_fleet_the_sender_is_the_bare_name(self) -> None:
        (self.work / "agents" / "fleet-config.yaml").write_text(CONFIG.replace('fleet: "myfleet"\n', ""),
                                                                encoding="utf-8")
        code, out, err = self.mail("send", "fleetlead", "--from", "fleetlead", "--text", "x")
        self.assertEqual(code, 0, err)
        self.assertIn("Note: no fleet name found, so the sender is written FleetLead", err)
        self.assertIn('from: "FleetLead"\n', Path(yaml_lite.loads(out)["path"]).read_text(encoding="utf-8"))
        self.env["HERDR_PANE_ID"] = "w1:p1"
        self.herdr_run = lambda argv: (_ for _ in ()).throw(herdr.HerdrUnavailable("down"))
        _, _, err = self.mail("send", "fleetlead", "--from", "fleetlead", "--text", "x")
        self.assertIn("no fleet name found", err)

    def test_dry_run_changes_nothing(self) -> None:
        code, out, err = self.mail("send", "builder-2", "--from", "fleetlead", "--text", "x", "--dry-run")
        self.assertEqual(code, 0, err)
        self.assertIn(f"Note: would create {self.inbox('builder-2')}", err)
        self.assertEqual(yaml_lite.loads(out)["dry_run"], True)
        self.assertFalse(self.inbox("builder-2").exists())


class ListReadDeleteTests(MailCase):
    def setUp(self) -> None:
        super().setUp()
        self.first = self.send("fleetlead", "--from", "fleetlead", "--subject", "First", "--text", "one")
        self.clock += 60
        self.second = self.send("fleetlead", "--from", "fleetlead", "--text", "two")
        self.wake = self.inbox() / "20261218T090000123456Z-0123456789ab-wake.md"
        self.wake.write_text("WAKE: idle\n", encoding="utf-8")
        os.utime(self.wake, (NOW - 600, NOW - 600))
        self.old = self.inbox() / "2026-12-11-fleetlead-task.md"
        self.old.write_text("old style\n", encoding="utf-8")

    def listing(self, *argv: str) -> list[dict]:
        code, out, err = self.mail("list", *argv)
        self.assertEqual(code, 0, err)
        return yaml_lite.loads(out)["items"]

    def test_list_shows_messages_wakes_and_old_files_oldest_first(self) -> None:
        shown = self.listing("FleetLead")
        self.assertEqual([item["kind"] for item in shown], ["message", "wake", "message", "message"])
        old, wake, first, second = shown
        self.assertEqual((old["from"], old["sent"], old["subject"]), ("FleetLead", "2026-12-11T00:00:00Z", "task"))
        self.assertEqual((wake["id"], wake["from"], wake["sent"]),
                         ("20261218T090000123456Z-0123456789ab", "fleet-monitor", "2026-12-18T09:00:00Z"))
        self.assertEqual((first["subject"], first["state"], first["from"]), ("First", "unread", "FleetLead@myfleet"))
        self.assertNotIn("subject", second)

    def test_an_unknown_inbox_owner_names_the_option_each_command_takes(self) -> None:
        for argv, given in ((("list",), "pass AGENT,"), (("read", self.first["id"]), "pass --agent AGENT,")):
            with self.subTest(command=argv[0]):
                code, _, err = self.mail(*argv)
                self.assertNotEqual(code, 0)
                self.assertIn(f"no inbox: {given} or run from an agent folder", err)

    def test_list_defaults_to_the_current_agent_and_all_adds_read(self) -> None:
        self.cwd = self.inbox().parent
        code, out, err = self.mail("list")
        self.assertEqual(code, 0, err)
        self.assertIn("Note: defaulted AGENT to FleetLead", err)
        self.assertEqual(len(yaml_lite.loads(out)["items"]), 4)
        self.mail("read", self.first["id"])
        self.assertEqual(len(self.listing()), 3)
        self.assertEqual([item["state"] for item in self.listing("--all")].count("read"), 1)
        self.cwd = self.work
        code, _, err = self.mail("list")
        self.assertEqual(code, 2)

    def test_list_is_one_mapping_capped_at_twenty_with_a_summary_key(self) -> None:
        for number in range(18):
            self.send("fleetlead", "--from", "fleetlead", "--text", f"more {number}")
        code, out, err = self.mail("list", "fleetlead")
        self.assertEqual(code, 0, err)
        shown = yaml_lite.loads(out)
        self.assertEqual(shown["Summary"], "22 items listed")
        self.assertEqual(len(shown["items"]), 21)
        self.assertEqual(shown["items"][-1], f"... 2 more; rerun with --all or read {self.inbox()}")
        self.assertTrue(out.endswith("Summary: 22 items listed\n"))
        self.assertEqual(self.mail("read", self.first["id"], "--agent", "fleetlead")[0], 0)
        for switch in ("--all", "--full"):
            with self.subTest(switch=switch):
                everything = yaml_lite.loads(self.mail("list", "fleetlead", switch)[1])
                self.assertEqual(len(everything["items"]), 22)
                self.assertEqual([item["state"] for item in everything["items"]].count("read"), 1)

    def test_an_empty_inbox_lists_no_items(self) -> None:
        for path in self.inbox().iterdir():
            if path.is_file() and not path.name.startswith("."):
                path.unlink()
        code, out, err = self.mail("list", "fleetlead")
        self.assertEqual(code, 0, err)
        self.assertEqual(yaml_lite.loads(out), {"items": [], "Summary": "no items match"})

    def test_read_prints_then_moves_and_keep_leaves_it(self) -> None:
        code, out, _ = self.mail("read", self.first["id"].lower()[:-3], "--agent", "fleetlead", "--keep")
        self.assertEqual(code, 0)
        shown = yaml_lite.loads(out)
        self.assertEqual((shown["text"], shown["state"]), ("one\n", "unread"))
        self.assertTrue(Path(self.first["path"]).exists())
        code, out, _ = self.mail("read", self.first["id"], "--agent", "fleetlead")
        moved = self.inbox() / "read" / Path(self.first["path"]).name
        self.assertEqual(yaml_lite.loads(out)["path"], str(moved))
        self.assertTrue(moved.exists())
        code, out, _ = self.mail("read", self.first["id"], "--agent", "fleetlead")
        self.assertEqual((code, yaml_lite.loads(out)["state"]), (0, "read"))

    def test_wake_files_read_and_delete_like_messages(self) -> None:
        code, out, _ = self.mail("read", "20261218T090000123456Z-0123456789ab-wake.md", "--agent", "fleetlead")
        self.assertEqual((code, yaml_lite.loads(out)["text"]), (0, "WAKE: idle\n"))
        self.assertTrue((self.inbox() / "read" / self.wake.name).exists())

    def test_ambiguous_and_missing_ids(self) -> None:
        code, _, err = self.mail("read", "2026121", "--agent", "fleetlead")
        self.assertEqual(code, 1)
        self.assertIn("matches 3 items", err)
        code, _, err = self.mail("delete", "nope", "--agent", "fleetlead")
        self.assertEqual(code, 1)
        self.assertIn("no message 'nope'", err)

    def test_delete_moves_and_force_removes(self) -> None:
        code, out, _ = self.mail("delete", self.second["id"], "--agent", "fleetlead")
        self.assertEqual((code, yaml_lite.loads(out)["result"]), (0, "moved"))
        self.assertFalse(Path(self.second["path"]).exists())
        code, out, _ = self.mail("delete", self.second["id"], "--agent", "fleetlead", "--force", "--dry-run")
        self.assertEqual(yaml_lite.loads(out)["result"], "would remove")
        self.assertTrue((self.inbox() / "read" / Path(self.second["path"]).name).exists())
        code, out, _ = self.mail("delete", self.second["id"], "--agent", "fleetlead", "--force")
        self.assertEqual((code, yaml_lite.loads(out)["result"]), (0, "removed"))
        self.assertFalse((self.inbox() / "read" / Path(self.second["path"]).name).exists())

    def test_a_name_already_in_read_gets_a_suffix(self) -> None:
        (self.inbox() / "read" / Path(self.first["path"]).name).write_text("older\n", encoding="utf-8")
        _, out, _ = self.mail("delete", self.first["id"], "--agent", "fleetlead")
        self.assertTrue(yaml_lite.loads(out)["path"].endswith("-FleetLead-2.md"))

    def test_read_dry_run_and_delete_of_a_read_item(self) -> None:
        code, out, err = self.mail("read", self.first["id"], "--agent", "fleetlead", "--dry-run")
        self.assertEqual((code, yaml_lite.loads(out)["state"]), (0, "unread"))
        self.assertIn("Note: would move", err)
        self.assertTrue(Path(self.first["path"]).exists())
        self.mail("read", self.first["id"], "--agent", "fleetlead")
        _, out, _ = self.mail("delete", self.first["id"], "--agent", "fleetlead")
        self.assertEqual(yaml_lite.loads(out)["result"], "already read")

    def test_unusual_file_names_still_list(self) -> None:
        (self.inbox() / "notes.md").write_text("plain\n", encoding="utf-8")
        (self.inbox() / "2026-12-11T10:30-builder-1-plan.md").write_text("old\n", encoding="utf-8")
        (self.inbox() / "20261210T101010Z-x.md").write_text("---\nfrom: [\n---\nbroken\n", encoding="utf-8")
        shown = {item["id"]: item for item in self.listing("fleetlead")}
        self.assertEqual(shown["notes"]["from"], "")
        self.assertEqual((shown["2026-12-11T10:30-builder-1-plan"]["from"], shown["2026-12-11T10:30-builder-1-plan"]
                          ["sent"]), ("builder-1", "2026-12-11T10:30:00Z"))
        self.assertEqual(shown["20261210T101010Z-x"]["sent"], "2026-12-10T10:10:10Z")

    def test_file_system_failures_are_errors(self) -> None:
        if os.name != "posix" or os.geteuid() == 0:
            self.skipTest("needs POSIX permissions that apply to this user")
        Path(self.first["path"]).chmod(0o000)
        code, _, err = self.mail("list", "fleetlead")
        Path(self.first["path"]).chmod(0o600)
        self.assertEqual(code, 1)
        self.assertIn("cannot read", err)
        read = self.inbox() / "read"
        read.chmod(0o500)
        self.addCleanup(read.chmod, 0o700)
        code, _, err = self.mail("delete", self.second["id"], "--agent", "fleetlead")
        self.assertEqual(code, 1)
        self.assertIn("cannot move", err)
        self.inbox().chmod(0o500)
        self.addCleanup(self.inbox().chmod, 0o700)
        for argv in (("delete", self.second["id"], "--agent", "fleetlead", "--force"),
                     ("send", "fleetlead", "--from", "fleetlead", "--text", "x")):
            with self.subTest(argv=argv):
                code, _, err = self.mail(*argv)
                self.assertEqual(code, 1, err)
                self.assertIn("cannot", err)
        self.inbox().chmod(0o000)
        code, _, err = self.mail("list", "fleetlead")
        self.assertEqual(code, 1)

    def test_read_needs_an_agent(self) -> None:
        code, _, err = self.mail("read", self.first["id"])
        self.assertEqual(code, 2)
        self.assertIn("--agent", err)


class DrainTests(MailCase):
    def setUp(self) -> None:
        super().setUp()
        self.ids = []
        for number in range(12):
            self.ids.append(self.send("fleetlead", "--from", "fleetlead", "--text", f"message {number}")["id"])
            self.clock += 60
        self.wake = self.inbox() / "20261218T080000123456Z-0123456789ab-wake.md"
        self.wake.write_text("WAKE: idle\n", encoding="utf-8")
        os.utime(self.wake, (NOW - 3600, NOW - 3600))

    def drain(self, *argv: str) -> tuple[int, list, str]:
        code, out, err = self.mail("drain", *argv)
        return code, yaml_lite.loads(out), err

    def unread(self) -> list[str]:
        return sorted(path.name for path in self.inbox().glob("*.md"))

    def test_drain_prints_the_oldest_ten_with_text_and_moves_them(self) -> None:
        code, drained, err = self.drain("FleetLead")
        self.assertEqual(code, 0, err)
        self.assertEqual([item["id"] for item in drained], ["20261218T080000123456Z-0123456789ab", *self.ids[:9]])
        self.assertEqual((drained[0]["kind"], drained[0]["text"]), ("wake", "WAKE: idle\n"))
        self.assertEqual((drained[1]["text"], drained[1]["state"]), ("message 0\n", "read"))
        self.assertTrue(Path(drained[1]["path"]).is_file())
        self.assertEqual(Path(drained[1]["path"]).parent, self.inbox() / "read")
        self.assertEqual(self.unread(), [f"{name}.md" for name in self.ids[9:]])
        self.assertIn("Note: 3 more unread messages; run drain again\n", err)
        code, drained, err = self.drain("fleetlead")
        self.assertEqual(([item["id"] for item in drained], self.unread()), (self.ids[9:], []))
        self.assertNotIn("more unread", err)
        self.assertEqual(self.drain("fleetlead")[1], [])

    def test_limit_flag_then_config_key_then_default(self) -> None:
        _, drained, err = self.drain("fleetlead", "--limit", "2")
        self.assertEqual(len(drained), 2)
        self.assertIn("Note: 11 more unread messages", err)
        config = self.work / "agents" / "fleet-config.yaml"
        config.write_text(CONFIG + "mail:\n  drain_limit: 4\n", encoding="utf-8")
        self.assertEqual(len(self.drain("fleetlead")[1]), 4)
        self.assertEqual(len(self.drain("fleetlead", "--limit", "1")[1]), 1)
        code, _, err = self.drain("fleetlead", "--limit", "0")
        self.assertEqual(code, 2)
        config.write_text(CONFIG + "mail:\n  drain_limit: 0\n", encoding="utf-8")
        code, _, err = self.drain("fleetlead")
        self.assertEqual(code, 1)
        self.assertIn("drain_limit", err)

    def test_dry_run_prints_and_moves_nothing(self) -> None:
        before = self.unread()
        code, drained, err = self.drain("fleetlead", "--dry-run")
        self.assertEqual((code, len(drained), self.unread()), (0, 10, before))
        self.assertEqual(drained[1]["state"], "unread")
        self.assertIn("Note: 3 more unread messages", err)

    def test_each_message_is_printed_before_it_is_moved(self) -> None:
        moved = []
        real = mail.move_to_read

        def move_then_fail(inbox, item, dry_run, target=None):
            if moved:
                raise mail.MailError("disk gone")
            moved.append(item.id)
            return real(inbox, item, dry_run, target)

        with mock.patch.object(mail, "move_to_read", move_then_fail):
            code, out_text, err = self.mail("drain", "fleetlead")
        self.assertEqual(code, 1)
        printed = yaml_lite.loads(out_text)
        self.assertEqual([item["id"] for item in printed], [moved[0], self.ids[0]])
        self.assertEqual(len(self.unread()), 12)
        self.assertIn("disk gone", err)

    def test_drain_defaults_to_the_current_agent(self) -> None:
        self.cwd = self.inbox().parent
        code, drained, err = self.drain("--limit", "1")
        self.assertEqual((code, len(drained)), (0, 1))
        self.assertIn("Note: defaulted AGENT to FleetLead", err)


class ScriptTests(MailCase):
    def run_script(self, *argv: str, piped: str | None = None) -> subprocess.CompletedProcess:
        stdin = {"input": piped} if piped is not None else {"stdin": subprocess.DEVNULL}
        env = {**self.env, "PATH": os.environ.get("PATH", ""), "DOTAGENTS_CLI_STDIN_WAIT_SECONDS": "5"}
        return subprocess.run([sys.executable, str(SCRIPT), *argv], cwd=self.work, env=env, text=True,
                              capture_output=True, check=False, timeout=60, **stdin)

    def test_a_document_sends_several_messages_after_checking_all(self) -> None:
        document = self.root / "ops.yaml"
        document.write_text('- send:\n    agent: "fleetlead"\n    from: "fleetlead"\n    text: "one"\n'
                            '    no-notify: true\n- send:\n    to: "builder-1"\n    from: "fleetlead"\n'
                            '    body: "two"\n    no-notify: true\n', encoding="utf-8")
        result = self.run_script("--input", str(document))
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual([entry["status"] for entry in yaml_lite.loads(result.stdout)["operations"]], ["done", "done"])
        self.assertEqual(len(list(self.inbox("builder-1").glob("*.md"))), 1)

    def test_a_bad_operation_stops_the_batch_before_any_send(self) -> None:
        result = self.run_script(piped='- send:\n    agent: "fleetlead"\n    from: "fleetlead"\n    text: "one"\n'
                                       '- send:\n    agent: "ghost"\n    from: "fleetlead"\n    text: "two"\n')
        self.assertEqual(result.returncode, 2)
        self.assertIn("unknown agent 'ghost'", result.stderr)
        self.assertFalse(self.inbox().exists())


class DeliverTests(MailCase):
    def test_deliver_matches_the_sender_key_and_keeps_its_fleet(self) -> None:
        config = mail.fleet_config.load(self.env, self.work)
        notes = []
        path = mail.deliver(config, "FLEETLEAD", "fleetlead@alpha", "long text", subject=None, now=NOW,
                            notes=type("N", (), {"write": lambda _self, text: notes.append(text)})())
        self.assertEqual(path.name, "20261218T091000Z-FleetLead.md")
        self.assertIn('from: "FleetLead@alpha"', path.read_text(encoding="utf-8"))

    def test_an_unsafe_sender_is_refused(self) -> None:
        with self.assertRaisesRegex(mail.MailError, "sender"):
            mail.sender_part("../x")

    def test_front_matter_edges(self) -> None:
        self.assertEqual(mail.front_matter("no front matter"), (None, "no front matter"))
        self.assertEqual(mail.front_matter("---\nunclosed"), (None, "---\nunclosed"))
        self.assertEqual(mail.front_matter("---\n- a\n---\nx"), (None, "---\n- a\n---\nx"))


class CallerSourceTests(MailCase):
    """current_agent reads every caller source through the shared resolver (skills/_lib/fleet_config/caller.py)."""

    def test_the_environment_names_an_agent_outside_its_folder(self) -> None:
        self.send("builder-1", "--from", "fleetlead", "--text", "x")
        self.env["AGENT_FLEET_AGENT"] = "builder-1"
        code, out, err = self.mail("list")
        self.assertEqual(code, 0, err)
        self.assertIn("Note: defaulted AGENT to builder-1", err)
        self.assertEqual(len(yaml_lite.loads(out)["items"]), 1)

    def test_the_environment_and_the_agent_folder_disagree_and_are_refused(self) -> None:
        self.cwd = self.work / "agents" / "fleetlead"
        self.env["AGENT_FLEET_AGENT"] = "builder-1"
        code, _, err = self.mail("list")
        self.assertEqual(code, 2)
        self.assertIn("the caller sources disagree", err)
        self.assertIn("AGENT_FLEET_AGENT: builder-1", err)
        self.assertIn("agent folder: FleetLead", err)

    def test_a_note_prints_when_herdr_cannot_name_the_pane(self) -> None:
        self.env["HERDR_PANE_ID"] = "w1:p1"
        with mock.patch.object(caller.shutil, "which", return_value=None):
            code, _, err = self.mail("list")
        self.assertEqual(code, 2)
        self.assertIn("Note: herdr could not name pane w1:p1; skipped", err)
        self.assertIn("no inbox", err)


if __name__ == "__main__":
    unittest.main()

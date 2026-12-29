#!/usr/bin/env python3
"""agent_mail.py send finds the recipient's folder itself and tells the recipient (docs/specs/agent-mail.md)."""

from __future__ import annotations

import io
import os
import unittest
from contextlib import redirect_stderr
from pathlib import Path
from unittest import mock

from agent_fleet_test_support import lib
from scratch_env import make_temp_dir
from test_agent_mail import CONFIG, MailCase

fleet_config = lib("mail").fleet_config
mail_notice = lib("mail_notice")
agent_live = lib("agent_live")
wakefile = lib("wakefile")
errors = lib("errors")

ENVOY_CONFIG = CONFIG + "  scout:\n    purpose: Relays.\n    kind: codex\n    role: envoy\n"


def tree(root: Path) -> list[tuple[str, bool]]:
    """Return every path under root, with whether it is a file, for a byte-for-byte unchanged check."""
    return sorted((str(path.relative_to(root)), path.is_file()) for path in root.rglob("*"))


class RoutingTests(MailCase):
    """The sender names only the agent; no folder is typed and none is invented."""

    def test_a_lane_agent_without_an_agents_file_gets_the_item_in_its_lane_folder(self) -> None:
        sent = self.send("builder-2", "--from", "fleetlead", "--text", "hello")
        self.assertEqual(Path(sent["path"]).parent, self.work / "agents" / "+builders" / "builder-2" / "_inbox")
        self.assertFalse((self.work / "agents" / "builder-2").exists())

    def test_an_agent_with_no_folder_is_an_error_and_the_tree_is_unchanged(self) -> None:
        (self.work / "agents" / "fleet-config.yaml").write_text(
            CONFIG + "  builder-3:\n    purpose: Builds.\n    kind: codex\n    lane: builders\n", encoding="utf-8")
        before = tree(self.work)
        code, _, err = self.mail("send", "builder-3", "--from", "fleetlead", "--text", "x")
        self.assertEqual(code, 1, err)
        self.assertIn("no folder for agent 'builder-3'", err)
        self.assertIn("fleet_agents.py add", err)
        self.assertEqual(tree(self.work), before)

    def test_an_agent_with_two_folders_is_an_error_naming_both_and_the_tree_is_unchanged(self) -> None:
        (self.work / "agents" / "builder-2").mkdir()
        before = tree(self.work)
        code, _, err = self.mail("send", "builder-2", "--from", "fleetlead", "--text", "x")
        self.assertEqual(code, 1, err)
        self.assertIn("duplicate agent folders", err)
        self.assertIn(str(self.work / "agents" / "builder-2"), err)
        self.assertIn(str(self.work / "agents" / "+builders" / "builder-2"), err)
        self.assertEqual(tree(self.work), before)

    def test_list_read_and_drain_never_create_a_folder_either(self) -> None:
        (self.work / "agents" / "fleet-config.yaml").write_text(
            CONFIG + "  builder-3:\n    purpose: Builds.\n    kind: codex\n    lane: builders\n", encoding="utf-8")
        before = tree(self.work)
        for argv in (("list", "builder-3"), ("drain", "builder-3"), ("read", "x", "--agent", "builder-3")):
            with self.subTest(argv=argv):
                code, _, err = self.mail(*argv)
                self.assertEqual(code, 1, err)
                self.assertIn("no folder for agent 'builder-3'", err)
        self.assertEqual(tree(self.work), before)


class NoticeTests(MailCase):
    def test_a_notice_follows_the_delivery_and_names_the_sender_subject_and_item(self) -> None:
        sent = self.send("builder-1", "--from", "fleetlead", "--subject", "Review needed", "--text", "x")
        self.assertEqual(sent["notified"], True)
        self.assertNotIn("notify_reason", sent)
        [(recipient, sender, text, external)] = self.notices
        self.assertEqual((recipient, sender, external), ("builder-1", "FleetLead@myfleet", True))
        self.assertIn("FleetLead@myfleet", text)
        self.assertIn("Review needed", text)
        self.assertIn(sent["path"], text)

    def test_a_sender_inside_a_pane_is_not_an_external_caller(self) -> None:
        self.env["HERDR_PANE_ID"] = "w1:p1"
        self.send("builder-1", "--from", "fleetlead", "--text", "x")
        self.assertFalse(self.notices[0][3])

    def test_no_notify_sends_no_notice_and_says_so(self) -> None:
        sent = self.send("builder-1", "--from", "fleetlead", "--text", "x", "--no-notify")
        self.assertEqual((sent["notified"], sent["notify_reason"]), (False, "no-notify"))
        self.assertEqual(self.notices, [])
        self.assertTrue(Path(sent["path"]).is_file())

    def test_an_envoy_by_role_is_skipped_unless_the_sender_asks(self) -> None:
        (self.work / "agents" / "fleet-config.yaml").write_text(ENVOY_CONFIG, encoding="utf-8")
        (self.work / "agents" / "scout").mkdir()
        skipped = self.send("scout", "--from", "fleetlead", "--text", "x")
        self.assertEqual((skipped["notified"], skipped["notify_reason"]), (False, "envoy"))
        self.assertEqual(self.notices, [])
        asked = self.send("scout", "--from", "fleetlead", "--text", "x", "--notify-envoy")
        self.assertEqual(asked["notified"], True)
        self.assertEqual([call[0] for call in self.notices], ["scout"])

    def test_an_envoy_found_by_the_legacy_name_is_skipped_too(self) -> None:
        (self.work / "agents" / "fleet-config.yaml").write_text(
            CONFIG + "  Envoy:\n    purpose: Relays.\n    kind: codex\n", encoding="utf-8")
        (self.work / "agents" / "envoy").mkdir()
        sent = self.send("envoy", "--from", "fleetlead", "--text", "x")
        self.assertEqual((sent["notified"], sent["notify_reason"]), (False, "envoy"))

    def test_notify_envoy_changes_nothing_for_another_recipient(self) -> None:
        sent = self.send("builder-1", "--from", "fleetlead", "--text", "x", "--notify-envoy")
        self.assertEqual(sent["notified"], True)
        self.assertEqual(len(self.notices), 1)

    def test_notify_envoy_with_no_notify_is_a_usage_error_and_delivers_nothing(self) -> None:
        code, _, err = self.mail("send", "builder-1", "--from", "fleetlead", "--text", "x", "--no-notify",
                                 "--notify-envoy")
        self.assertEqual(code, 2)
        self.assertIn("--notify-envoy", err)
        self.assertFalse(self.inbox("builder-1").exists())

    def test_a_notice_that_fails_leaves_the_item_delivered_and_reports_why(self) -> None:
        self.notice_result = (False, "target_busy")
        sent = self.send("builder-1", "--from", "fleetlead", "--text", "x")
        self.assertEqual((sent["notified"], sent["notify_reason"]), (False, "target_busy"))
        self.assertTrue(Path(sent["path"]).is_file())

    def test_a_dry_run_sends_nothing_and_reports_no_notice(self) -> None:
        sent = self.send("builder-1", "--from", "fleetlead", "--text", "x", "--dry-run")
        self.assertEqual(self.notices, [])
        self.assertNotIn("notified", sent)


class GateTests(unittest.TestCase):
    """The real adapter, with the safe-send command faked because it needs a live herdr pane."""

    def run_gate(self, report: dict, code: int, external: bool = True) -> tuple[bool, str, list]:
        calls = []

        def prompt(args, _runner):
            calls.append(args)
            return report, code
        with mock.patch.object(mail_notice.herdr_commands, "run_prompt", prompt):
            sent, reason = mail_notice.send_through_gate("builder-1", "lead@alpha", "New item", external)
        return sent, reason, calls

    def test_a_sent_report_is_a_notice_sent(self) -> None:
        sent, reason, [args] = self.run_gate({"result": "sent"}, 0)
        self.assertEqual((sent, reason), (True, ""))
        self.assertEqual((args.command, args.target, args.text, args.wait), ("prompt", "builder-1", "New item", 0))
        self.assertTrue(args.no_header)
        self.assertTrue(args.external_caller)
        self.assertEqual(args.from_name, "lead@alpha")

    def test_inside_a_pane_the_notice_is_not_external(self) -> None:
        *_, [args] = self.run_gate({"result": "sent"}, 0, external=False)
        self.assertFalse(args.external_caller)

    def test_a_refused_report_names_the_result_and_that_it_was_kept(self) -> None:
        sent, reason, _ = self.run_gate({"result": "timeout", "kept": True}, 12)
        self.assertEqual((sent, reason), (False, "timeout; kept for later delivery"))

    def test_a_gate_error_is_a_reason_not_an_exception(self) -> None:
        def refuse(_args, _runner):
            raise mail_notice.herdr_errors.SendError(20, "herdr not found in PATH")
        with mock.patch.object(mail_notice.herdr_commands, "run_prompt", refuse):
            sent, reason = mail_notice.send_through_gate("builder-1", "lead@alpha", "New item", True)
        self.assertFalse(sent)
        self.assertIn("herdr not found", reason)

    def test_the_skip_reason_follows_the_role_lookup(self) -> None:
        base = make_temp_dir(self)
        config = fleet_config.FleetConfig(work_root=base, entries={"a": {"role": "envoy"}, "b": {"role": "captain"}})
        for name, kwargs, expected in (("a", {}, "envoy"), ("a", {"notify_envoy": True}, None),
                                       ("b", {}, None), ("a", {"no_notify": True}, "no-notify")):
            with self.subTest(name=name, kwargs=kwargs):
                flags = {"no_notify": False, "notify_envoy": False, **kwargs}
                self.assertEqual(mail_notice.skip_reason(config, name, **flags), expected)


class LaunchAndWakeTests(unittest.TestCase):
    """The other writers of an agent's folders refuse a missing home too."""

    def setUp(self) -> None:
        self.base = make_temp_dir(self)
        self.work = self.base / "work"
        agents = self.work / "agents"
        agents.mkdir(parents=True)
        (agents / "fleet-config.yaml").write_text(
            "agents:\n  coder:\n    purpose: Builds.\n    kind: codex\n", encoding="utf-8")
        self.env = {"XDG_CONFIG_HOME": str(self.base / "xdg"), "HOME": str(self.base / "home")}
        self.config = fleet_config.load(self.env, self.work)

    def test_a_launch_refuses_a_home_that_is_not_on_disk_and_creates_nothing(self) -> None:
        before = tree(self.work)
        home = self.work / "agents" / "coder"
        target = agent_live.Target(self.config, {}, "coder", {}, {}, home)
        with self.assertRaisesRegex(errors.FleetError, r"does not exist.*fleet_agents\.py add"):
            agent_live.prepare_home(target)
        self.assertEqual(tree(self.work), before)

    def test_a_launch_accepts_an_existing_home(self) -> None:
        home = self.work / "agents" / "coder"
        home.mkdir()
        agent_live.prepare_home(agent_live.Target(self.config, {}, "coder", {}, {}, home))

    def test_a_wake_for_a_known_agent_without_a_folder_is_refused_and_creates_nothing(self) -> None:
        before = tree(self.work)
        with mock.patch.dict(os.environ, self.env), redirect_stderr(io.StringIO()):
            with self.assertRaisesRegex(fleet_config.FleetConfigError, "no folder for agent 'coder'"):
                wakefile.write_wake(self.work / "agents" / "coder" / "_inbox", "id", "WAKE\n", self.env)
        self.assertEqual(tree(self.work), before)


if __name__ == "__main__":
    unittest.main()


class NoticeTextTests(unittest.TestCase):
    """The notice stays short, so it never becomes a long message of its own."""

    def test_a_long_subject_is_cut_in_the_notice(self) -> None:
        text = lib("mail_notice").notice_text("lead", "s" * 5000, Path("/x/_inbox/item.md"))
        self.assertLess(len(text), 400)
        self.assertIn("s" * 197 + "...", text)
        self.assertNotIn("s" * 198, text)

#!/usr/bin/env python3
"""The atomic sender-name cutover rejects role flags and retires old saved messages."""

from __future__ import annotations

import contextlib
import io
import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from herdr_test_support import FakeHerdr, message
from fleet_config_test_support import ReaderCase
from herdr_lib import cli_tolerance, commands, pending
from herdr_lib.cli_parser import setup_arg_parser


class SenderNameTests(unittest.TestCase):
    def test_from_and_name_synonyms_use_sender_names(self) -> None:
        for flag in ("--from", "--sender", "--name"):
            with self.subTest(flag=flag):
                args = cli_tolerance.parse(setup_arg_parser(), ["prompt", "Ada", flag, "Wren@demo", "--text", "hi"])
                self.assertEqual(args.from_name, "Wren@demo")

    def test_old_role_flags_are_usage_errors(self) -> None:
        for flag in ("--from-role", "--role"):
            with self.subTest(flag=flag), contextlib.redirect_stderr(io.StringIO()):
                with self.assertRaises(SystemExit) as caught:
                    cli_tolerance.parse(setup_arg_parser(), ["prompt", "Ada", flag, "builder", "--text", "hi"])
                self.assertEqual(caught.exception.code, 2)

    def test_header_shows_name_fleet_role_and_pane(self) -> None:
        self.assertEqual(message.format_message("hi", "Ada@demo", "w1:p2", True, False, role="builder"),
                         "[agent Ada@demo (builder)@w1:p2, not operator, reply wanted] hi")
        self.assertEqual(message.format_message("hi", "fleet-monitor@demo", None, False, False, external=True),
                         "[agent fleet-monitor@demo@ext, not operator] hi")

    def test_cutover_drops_old_records_once_and_reports_count(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            store = pending.PaneStore("w1:p1", Path(temporary))
            store.save({"message_id": "old", "text": "old body", "from_role": "builder"})
            store.save({"message_id": "new", "text": "new body", "from_name": "Ada@demo"})
            notes = io.StringIO()
            self.assertEqual(pending.drop_role_records(Path(temporary), notes), 1)
            self.assertEqual([record["message_id"] for record in store.waiting()], ["new"])
            self.assertEqual(store.dead("old")["text"], "old body")
            self.assertIn("Note:", notes.getvalue())
            self.assertIn("1", notes.getvalue())
            self.assertEqual(pending.drop_role_records(Path(temporary), notes), 0)
            self.assertEqual(len(notes.getvalue().splitlines()), 1)

    def test_after_the_first_sweep_no_later_command_reads_the_stores(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary) / "state"
            self.assertEqual(pending.drop_role_records(root, io.StringIO()), 0)
            with mock.patch.object(pending, "all_pane_stores") as stores:
                self.assertEqual(pending.drop_role_records(root, io.StringIO()), 0)
            stores.assert_not_called()

    def test_formatter_never_emits_an_old_bare_sender_header(self) -> None:
        with self.assertRaises(message.MessageError):
            message.format_message("hello", "builder", "w1:p2", False, False)

    def test_role_metadata_cannot_add_lines_to_the_generated_header(self) -> None:
        for role in ("builder\nhelper", "builder\rhelper", "builder\thelper"):
            with self.subTest(role=role), self.assertRaises(message.MessageError):
                message.format_message("hello", "Ada@demo", "w1:p2", False, False, role=role)


class SenderIntegrationTests(ReaderCase):
    def setUp(self) -> None:
        super().setUp()
        for home in ("ada", "wren", "coder"):
            (self.work / "agents" / home).mkdir(parents=True)

    def test_default_sender_header_uses_configured_name_and_role(self) -> None:
        self.write(self.work / "agents" / "fleet-config.yaml",
                   "agents:\n  Ada:\n    purpose: Builds.\n    kind: codex\n    role: builder\n")
        herdr = FakeHerdr(agents=[
            {"pane_id": "w1:p9", "name": "ada", "agent": "codex"},
            {"pane_id": "w1:p1", "name": "coder", "agent": "claude"}])
        args = setup_arg_parser().parse_args(["prompt", "w1:p1", "--text", "hello", "--dry-run"])
        env = {**self.env, "AGENT_WORK_ROOT": str(self.work), "HERDR_ENV": "1", "HERDR_PANE_ID": "w1:p9"}
        with mock.patch.dict(os.environ, env, clear=True):
            report, code = commands.run_prompt(args, herdr)
        self.assertEqual(code, 0)
        self.assertEqual(report["text"], "[agent Ada@test (builder)@w1:p9, not operator] hello")
        self.assertEqual(herdr.sent, [])

    def test_unconfigured_caller_needs_explicit_from(self) -> None:
        (self.work / "agents").mkdir(exist_ok=True)
        herdr = FakeHerdr()
        args = setup_arg_parser().parse_args(["prompt", "coder", "--text", "hello", "--dry-run"])
        env = {**self.env, "AGENT_WORK_ROOT": str(self.work), "HERDR_ENV": "1", "HERDR_PANE_ID": "w1:p9"}
        with mock.patch.dict(os.environ, env, clear=True), self.assertRaisesRegex(commands.SendError, "--from"):
            commands.run_prompt(args, herdr)

    def test_full_target_address_selects_its_workspace(self) -> None:
        (self.work / "agents").mkdir(exist_ok=True)
        herdr = FakeHerdr()
        args = setup_arg_parser().parse_args(["prompt", "coder@test", "--text", "hello", "--dry-run",
                                             "--from", "Ada@test"])
        env = {**self.env, "AGENT_WORK_ROOT": str(self.work), "HERDR_ENV": "1", "HERDR_PANE_ID": "w1:p9"}
        with mock.patch.dict(os.environ, env, clear=True):
            report, code = commands.run_prompt(args, herdr)
        self.assertEqual(code, 0)
        self.assertEqual(report["target"]["pane_id"], "w1:p1")

    def test_default_fleet_uses_the_captains_workspace(self) -> None:
        self.write(self.work / "agents" / "fleet-config.yaml",
                   "agents:\n  Ada:\n    purpose: Builds.\n    kind: codex\n    role: builder\n"
                   "  Wren:\n    purpose: Dispatches.\n    kind: claude\n    role: captain\n")
        herdr = FakeHerdr(agents=[
            {"pane_id": "w1:p9", "name": "ada", "agent": "codex"},
            {"pane_id": "w2:p2", "name": "wren", "agent": "claude"},
            {"pane_id": "w1:p1", "name": "coder", "agent": "claude"}])
        herdr.workspaces = [{"workspace_id": "w1", "label": "Workers"}, {"workspace_id": "w2", "label": "FleetHome"}]
        args = setup_arg_parser().parse_args(["prompt", "w1:p1", "--text", "hello", "--dry-run"])
        env = {**self.env, "AGENT_WORK_ROOT": str(self.work), "HERDR_ENV": "1", "HERDR_PANE_ID": "w1:p9"}
        with mock.patch.dict(os.environ, env, clear=True):
            report, code = commands.run_prompt(args, herdr)
        self.assertEqual(code, 0)
        self.assertEqual(report["text"], "[agent Ada@fleethome (builder)@w1:p9, not operator] hello")

    def test_full_target_address_honors_a_configured_fleet_override(self) -> None:
        self.write(self.work / "agents" / "fleet-config.yaml",
                   "fleet: alias\nagents:\n  coder:\n    purpose: Builds.\n    kind: claude\n    role: builder\n")
        herdr = FakeHerdr(agents=[{"pane_id": "w1:p1", "name": "coder", "agent": "claude",
                                  "cwd": str(self.work / "agents" / "coder")}])
        args = setup_arg_parser().parse_args(["prompt", "coder@alias", "--text", "hello", "--dry-run",
                                             "--from", "Ada@alias"])
        env = {**self.env, "AGENT_WORK_ROOT": str(self.work), "HERDR_ENV": "1", "HERDR_PANE_ID": "w1:p9"}
        with mock.patch.dict(os.environ, env, clear=True):
            report, code = commands.run_prompt(args, herdr)
        self.assertEqual(code, 0)
        self.assertEqual(report["target"]["pane_id"], "w1:p1")

    def test_fleet_alias_uses_the_configured_home_when_names_repeat(self) -> None:
        self.write(self.work / "agents" / "fleet-config.yaml",
                   "fleet: alias\nagents:\n  coder:\n    purpose: Builds.\n    kind: claude\n")
        herdr = FakeHerdr(agents=[
            {"pane_id": "w1:p1", "name": "coder", "agent": "claude", "cwd": str(self.work / "agents" / "coder")},
            {"pane_id": "w9:p1", "name": "coder", "agent": "claude", "cwd": str(self.base / "other")},
        ])
        args = setup_arg_parser().parse_args(["prompt", "coder@alias", "--text", "hello", "--dry-run",
                                             "--from", "Ada@alias"])
        env = {**self.env, "AGENT_WORK_ROOT": str(self.work), "HERDR_ENV": "1", "HERDR_PANE_ID": "w1:p9"}
        with mock.patch.dict(os.environ, env, clear=True):
            report, code = commands.run_prompt(args, herdr)
        self.assertEqual(code, 0)
        self.assertEqual(report["target"]["pane_id"], "w1:p1")


if __name__ == "__main__":
    unittest.main()

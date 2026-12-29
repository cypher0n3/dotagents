#!/usr/bin/env python3
"""herdr_send.py writes long content through agent_mail's send path (docs/specs/agent-mail.md, Long Messages From
herdr_send.py; docs/specs/agent-fleet.md, Safe-Send Integration)."""

from __future__ import annotations

import contextlib
import io
import os
from datetime import datetime, timezone
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

from herdr_test_support import FakeHerdr
from test_herdr_multiline import MultiLineCase

from herdr_lib import long_message
from herdr_lib.exit_codes import EXIT_INVALID_INPUT, EXIT_SUCCESS, EXIT_USAGE_ERROR
from scratch_env import make_temp_dir

CONFIG = 'fleet: "alpha"\nagents:\n  Coder:\n    purpose: Writes code.\n    kind: claude\n'
LONG = "x" * (long_message.LIMIT + 1)


class LongMessageTests(MultiLineCase):
    def setUp(self) -> None:
        super().setUp()
        temp = make_temp_dir(self)
        self.work = temp / "work"
        (self.work / "agents" / "coder").mkdir(parents=True)
        (self.work / "agents" / "fleet-config.yaml").write_text(CONFIG, encoding="utf-8")
        os.environ.update(AGENT_WORK_ROOT=str(self.work), XDG_CONFIG_HOME=str(self.work.parent / "cfg"))
        self.inbox = self.work / "agents" / "coder" / "_inbox"
        clock = mock.patch.object(long_message, "time", self.clock)
        clock.start()
        self.addCleanup(clock.stop)

    def quiet(self, herdr: FakeHerdr, *argv: str) -> tuple[dict, int]:
        with contextlib.redirect_stderr(io.StringIO()):
            return self.run_cmd(herdr, *argv)

    def external(self, herdr: FakeHerdr, target: str, *flags: str) -> tuple[dict, int]:
        with mock.patch.dict(os.environ):
            os.environ.pop("HERDR_ENV", None)
            os.environ.pop("HERDR_PANE_ID", None)
            return self.quiet(herdr, "prompt", target, "--external-caller", "--from", "lead", "--text", LONG,
                              *flags)

    def workspace_default(self, home: bool = True) -> FakeHerdr:
        config = self.work / "agents" / "fleet-config.yaml"
        config.write_text(CONFIG.replace('fleet: "alpha"\n', ""), encoding="utf-8")
        herdr = FakeHerdr(agents=[{"pane_id": "w1:p1", "name": "coder", "agent": "claude",
                                  "cwd": str(self.work / "agents" / "coder" if home else self.work.parent / "other")}])
        herdr.workspaces = [{"workspace_id": "w1", "label": "alpha" if home else "other"}]
        return herdr

    def files(self) -> list[Path]:
        return sorted(self.inbox.glob("*.md")) if self.inbox.is_dir() else []

    def test_long_content_goes_to_the_inbox_and_a_pointer_is_sent(self) -> None:
        herdr = FakeHerdr()
        report, code, err = self.prompt(herdr, "--text", LONG + "\r\nend")
        self.assertEqual(code, EXIT_SUCCESS, report)
        [path] = self.files()
        moment = datetime.fromtimestamp(self.clock.now, timezone.utc)
        self.assertEqual(path.name, f"{moment:%Y%m%dT%H%M%SZ}-lead.md")
        self.assertEqual(path.read_text(encoding="utf-8"),
                         f'---\nfrom: "lead@alpha"\nto: "Coder"\nsent: "{moment:%Y-%m-%dT%H:%M:%SZ}"\n'
                         f"---\n{LONG}\nend\n")
        self.assertEqual(herdr.sent[0][3], f"[agent lead@alpha@w1:p9, not operator] REPORT: {path}")
        self.assertIn("Note: read carriage returns in --text as line feeds", err)
        self.assertIn(f"Note: created {self.inbox}", err)

    def test_qualified_foreign_namesake_never_receives_a_local_inbox_pointer(self) -> None:
        for flags in ((), ("--dry-run",)):
            with self.subTest(flags=flags):
                herdr = FakeHerdr(agents=[
                    {"pane_id": "w1:p1", "name": "coder", "agent": "claude",
                     "cwd": str(self.work / "agents" / "coder")},
                    {"pane_id": "w2:p1", "name": "coder", "agent": "claude", "cwd": str(self.work.parent / "other")}])
                herdr.workspaces = [{"workspace_id": "w1", "label": "alpha"}, {"workspace_id": "w2", "label": "other"}]
                before = set(self.work.rglob("*"))
                report, code = self.quiet(herdr, "prompt", "coder@other", "--from", "lead@alpha", "--text", LONG,
                                          *flags)
                self.assertEqual(code, EXIT_INVALID_INPUT, report)
                self.assertIn("other", report["last_refusal"]["detail"])
                self.assertEqual(set(self.work.rglob("*")), before)
                self.assertEqual(herdr.sent, [])

    def test_qualified_local_namesake_uses_the_selected_fleets_inbox(self) -> None:
        herdr = FakeHerdr(agents=[
            {"pane_id": "w1:p1", "name": "coder", "agent": "claude", "cwd": str(self.work / "agents" / "coder")},
            {"pane_id": "w2:p1", "name": "coder", "agent": "claude", "cwd": str(self.work.parent / "other")}])
        herdr.workspaces = [{"workspace_id": "w1", "label": "alpha"}, {"workspace_id": "w2", "label": "other"}]
        report, code = self.quiet(herdr, "prompt", "coder@alpha", "--from", "lead@alpha", "--text", LONG)
        self.assertEqual(code, EXIT_SUCCESS, report)
        [path] = self.files()
        self.assertIn(LONG, path.read_text())
        self.assertEqual(herdr.sent[0][2], "w1:p1")
        self.assertIn(str(path), herdr.sent[0][3])

    def test_foreign_pane_namesake_never_receives_a_local_inbox_pointer(self) -> None:
        herdr = FakeHerdr(agents=[{"pane_id": "w2:p1", "name": "coder", "agent": "claude",
                                  "cwd": str(self.work.parent / "other")}])
        herdr.workspaces = [{"workspace_id": "w1", "label": "alpha"}, {"workspace_id": "w2", "label": "other"}]
        before = set(self.work.rglob("*"))
        report, code = self.quiet(herdr, "prompt", "w2:p1", "--from", "lead@alpha", "--text", LONG)
        self.assertEqual(code, EXIT_INVALID_INPUT, report)
        self.assertEqual(set(self.work.rglob("*")), before)
        self.assertEqual(herdr.sent, [])

    def test_foreign_retry_cannot_reuse_a_local_pointer(self) -> None:
        herdr = FakeHerdr()
        self.prompt(herdr, "--text", LONG)
        before = {path: path.read_bytes() for path in self.files()}
        sent = len(herdr.sent)
        herdr.workspaces = [{"workspace_id": "w1", "label": "other"}]
        report, code = self.quiet(herdr, "prompt", "coder@other", "--from", "lead@alpha", "--text", LONG)
        self.assertEqual(code, EXIT_INVALID_INPUT, report)
        self.assertEqual({path: path.read_bytes() for path in self.files()}, before)
        self.assertEqual(len(herdr.sent), sent)

    def test_sender_outside_the_fleet_workspace_reaches_a_verified_recipient(self) -> None:
        herdr = self.workspace_default()
        herdr.workspaces.append({"workspace_id": "w3", "label": "owner"})
        with mock.patch.dict(os.environ, {"HERDR_PANE_ID": "w3:p9"}):
            report, code = self.quiet(herdr, "prompt", "coder", "--from", "envoy", "--text", LONG)
        self.assertEqual(code, EXIT_SUCCESS, report)
        [path] = self.files()
        self.assertIn(LONG, path.read_text(encoding="utf-8"))
        self.assertEqual(herdr.sent[0][2], "w1:p1")
        self.assertIn(str(path), herdr.sent[0][3])

    def test_sender_outside_the_fleet_workspace_cannot_reach_a_recipient_away_from_home(self) -> None:
        herdr = self.workspace_default(home=False)
        herdr.workspaces.append({"workspace_id": "w3", "label": "owner"})
        with mock.patch.dict(os.environ, {"HERDR_PANE_ID": "w3:p9"}):
            report, code = self.quiet(herdr, "prompt", "coder", "--from", "envoy", "--text", LONG)
        self.assertEqual(code, EXIT_INVALID_INPUT, report)
        self.assertEqual(self.files(), [])
        self.assertEqual(herdr.sent, [])

    def test_external_long_message_uses_verified_recipient_workspace_default(self) -> None:
        herdr = self.workspace_default()
        report, code = self.external(herdr, "w1:p1")
        self.assertEqual(code, EXIT_SUCCESS, report)
        [path] = self.files()
        self.assertIn('from: "lead@alpha"', path.read_text())
        self.assertIn(LONG, path.read_text())
        self.assertEqual(herdr.sent, [["agent", "prompt", "w1:p1",
                                      f"[agent lead@alpha@ext, not operator] REPORT: {path}"]])

    def test_recipient_fleet_is_the_label_of_a_label_only_workspace_row(self) -> None:
        herdr = FakeHerdr(agents=[{"pane_id": "w2:p1", "name": "coder", "agent": "claude",
                                  "cwd": str(self.work.parent / "elsewhere")}])
        herdr.workspaces = [{"workspace_id": "w1", "label": "alpha"}, {"workspace_id": "w2", "label": "Beta"}]
        target = SimpleNamespace(requested="coder", pane_id="w2:p1", name="coder", runner=herdr)
        config = SimpleNamespace(entry_key=lambda name: None)
        fleet = long_message._recipient_fleet(target, config, "alpha", "w1:p9")
        self.assertEqual(fleet, "beta")

    def test_external_long_message_dry_run_uses_verified_workspace_default(self) -> None:
        herdr = self.workspace_default()
        before = set(self.work.rglob("*"))
        report, code = self.external(herdr, "w1:p1", "--dry-run")
        self.assertEqual(code, EXIT_SUCCESS, report)
        self.assertIn(f"REPORT: {self.inbox}/", report["text"])
        self.assertEqual(set(self.work.rglob("*")), before)
        self.assertEqual(herdr.sent, [])

    def test_external_full_address_uses_verified_workspace_default(self) -> None:
        herdr = self.workspace_default()
        report, code = self.external(herdr, "coder@alpha")
        self.assertEqual(code, EXIT_SUCCESS, report)
        self.assertEqual(len(self.files()), 1)
        self.assertEqual(len(herdr.sent), 1)

    def test_external_foreign_home_without_override_is_still_refused(self) -> None:
        herdr = self.workspace_default(home=False)
        before = set(self.work.rglob("*"))
        report, code = self.external(herdr, "w1:p1")
        self.assertEqual(code, EXIT_INVALID_INPUT, report)
        self.assertEqual(set(self.work.rglob("*")), before)
        self.assertEqual(herdr.sent, [])

    def test_one_prompt_loads_the_fleet_configuration_once(self) -> None:
        herdr = FakeHerdr(agents=[{"pane_id": "w1:p1", "name": "coder", "agent": "claude",
                                  "cwd": str(self.work / "agents" / "coder")}])
        herdr.workspaces = [{"workspace_id": "w1", "label": "alpha"}]
        load = long_message.fleet_config.load
        with mock.patch.object(long_message.fleet_config, "load", wraps=load) as loads:
            report, code = self.quiet(herdr, "prompt", "coder@alpha", "--from", "lead", "--text", LONG)
        self.assertEqual(code, EXIT_SUCCESS, report)
        self.assertEqual(loads.call_count, 1)

    def test_the_daemons_fleet_selection_applies_to_the_address_as_well_as_the_sender(self) -> None:
        herdr = self.workspace_default()
        herdr.workspaces = [{"workspace_id": "w1", "label": "unnamed"}]
        with mock.patch.dict(os.environ, {"FLEET_MONITOR_FLEET": "alpha"}):
            report, code = self.external(herdr, "coder@alpha")
        self.assertEqual(code, EXIT_SUCCESS, report)
        [path] = self.files()
        self.assertIn('from: "lead@alpha"', path.read_text())

    def test_content_at_the_limit_stays_inline(self) -> None:
        herdr = FakeHerdr()
        _, code, _ = self.prompt(herdr, "--text", "y" * long_message.LIMIT)
        self.assertEqual(code, EXIT_SUCCESS)
        self.assertTrue(herdr.sent[0][3].endswith("y" * long_message.LIMIT))
        self.assertEqual(self.files(), [])

    def test_folded_paths_measure_the_folded_text(self) -> None:
        herdr = FakeHerdr(agents=[{"pane_id": "w1:p1", "name": "coder", "agent": "cursor",
                                   "agent_session": {"kind": "id"}}])
        text = "z" * (long_message.LIMIT - 4) + "\n\n\n\n"
        _, code, _ = self.prompt(herdr, "--text", text + "z")
        self.assertEqual(code, EXIT_SUCCESS)
        self.assertEqual(self.files(), [])
        self.assertTrue(herdr.sent[0][3].endswith(" / z"))

    def test_a_pane_id_target_uses_the_herdr_name(self) -> None:
        herdr = FakeHerdr()
        report, code = self.quiet(herdr, "prompt", "w1:p1", "--from", "lead", "--text", LONG)
        self.assertEqual(code, EXIT_SUCCESS, report)
        self.assertEqual(len(self.files()), 1)

    def test_dry_run_writes_and_creates_nothing(self) -> None:
        herdr = FakeHerdr()
        report, code, err = self.prompt(herdr, "--text", LONG, "--dry-run")
        self.assertEqual(code, EXIT_SUCCESS, report)
        self.assertFalse(self.inbox.exists())
        self.assertIn(f"Note: would create {self.inbox}", err)
        self.assertIn(f"REPORT: {self.inbox}/", report["text"])

    def test_short_dry_run_creates_no_inbox(self) -> None:
        _, code, err = self.prompt(FakeHerdr(), "--text", "short", "--dry-run")
        self.assertEqual(code, EXIT_SUCCESS)
        self.assertFalse(self.inbox.exists())
        self.assertIn("Note: would create", err)

    def test_no_fleet_inbox_refuses_long_content_without_sending(self) -> None:
        os.environ.pop("AGENT_WORK_ROOT")
        with mock.patch.object(long_message.Path, "cwd", return_value=self.work.parent):
            report, code, _ = self.prompt(FakeHerdr(), "--text", LONG)
        self.assertEqual(code, EXIT_INVALID_INPUT, report)
        self.assertIn("no fleet inbox", report["last_refusal"]["detail"])

    def test_missing_agent_fleet_skill_refuses_long_content(self) -> None:
        with mock.patch.object(long_message, "AGENT_FLEET_SCRIPTS", self.work / "absent"), \
                mock.patch.dict("sys.modules", {"agent_fleet_lib.mail": None}):
            report, code, _ = self.prompt(FakeHerdr(), "--text", LONG)
        self.assertEqual(code, EXIT_INVALID_INPUT, report)
        self.assertIn("agent-fleet skill", report["last_refusal"]["detail"])

    def test_a_repeated_long_prompt_reuses_its_file_and_is_not_delivered_again(self) -> None:
        herdr = FakeHerdr()
        self.prompt(herdr, "--text", LONG)
        self.clock.now += 30
        _, code, err = self.prompt(herdr, "--text", LONG)
        self.assertEqual(code, EXIT_SUCCESS)
        self.assertEqual(len(self.files()), 1)
        self.assertEqual(len(herdr.sent), 1)
        self.assertIn("returned the existing message", err)
        self.prompt(herdr, "--text", LONG, "--again")
        self.assertEqual((len(self.files()), len(herdr.sent)), (2, 2))
        self.clock.now += 120
        self.prompt(herdr, "--text", LONG)
        self.assertEqual(len(self.files()), 3)

    def test_long_repeat_matches_the_sender_ignoring_case(self) -> None:
        herdr = FakeHerdr()
        report, code = self.quiet(herdr, "prompt", "coder", "--from", "Builder", "--text", LONG)
        self.assertEqual(code, EXIT_SUCCESS, report)
        self.clock.now += 30
        report, code = self.quiet(herdr, "prompt", "coder", "--from", "builder", "--text", LONG)
        self.assertEqual(code, EXIT_SUCCESS, report)
        self.assertEqual((len(self.files()), len(herdr.sent)), (1, 1))

    def test_lead_and_captain_sender_names_remain_distinct(self) -> None:
        herdr = FakeHerdr()
        report, code = self.quiet(herdr, "prompt", "coder", "--from", "lead", "--text", LONG)
        self.assertEqual(code, EXIT_SUCCESS, report)
        [path] = self.files()
        self.assertTrue(path.name.endswith("-lead.md"))
        self.assertIn('from: "lead@alpha"', path.read_text(encoding="utf-8"))
        self.clock.now += 30
        report, code = self.quiet(herdr, "prompt", "coder", "--from", "captain", "--text", LONG)
        self.assertEqual(code, EXIT_SUCCESS, report)
        self.assertEqual((len(self.files()), len(herdr.sent)), (2, 2))
        captain = next(entry for entry in self.files() if entry.name.endswith("-captain.md"))
        self.assertIn('from: "captain@alpha"', captain.read_text(encoding="utf-8"))

    def test_other_content_or_sender_is_a_new_message(self) -> None:
        herdr = FakeHerdr()
        self.prompt(herdr, "--text", LONG)
        self.prompt(herdr, "--text", LONG + "!")
        self.quiet(herdr, "prompt", "coder", "--from", "builder", "--text", LONG)
        self.assertEqual(len(self.files()), 3)

    def test_a_header_refusal_leaves_no_inbox_file(self) -> None:
        report, code = self.quiet(FakeHerdr(), "prompt", "coder", "--from", "lead", "--no-header",
                                  "--text", LONG)
        self.assertEqual(code, EXIT_USAGE_ERROR, report)
        self.assertEqual(self.files(), [])

    def test_a_sender_is_required_and_an_unsafe_one_refused(self) -> None:
        self.assertEqual(self.quiet(FakeHerdr(), "prompt", "coder", "--no-header", "--text", "/x " + LONG)[1],
                         EXIT_USAGE_ERROR)
        report, code = self.quiet(FakeHerdr(), "prompt", "coder", "--from", "a/b", "--text", LONG)
        self.assertEqual(code, EXIT_USAGE_ERROR, report)
        self.assertEqual(self.files(), [])

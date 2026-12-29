"""Known-agent inbox completion at each fleet entry point, which never creates a missing home (R-PEER-010)."""

import contextlib
import io
import json
import os
from datetime import datetime
from unittest import mock

from agent_fleet_test_support import FakeHerdrRun, agent_list_json, lib
from fleet_config_test_support import ReaderCase
from yaml_lite_test_support import import_lib

fleet_config = import_lib("fleet_config")


class InboxCallerTests(ReaderCase):
    def setUp(self):
        super().setUp()
        self.write(self.work / "agents" / "fleet-config.yaml",
                   "agents:\n  coder:\n    purpose: Builds.\n    kind: codex\n")
        self.write(self.work / "agents" / "_data" / "todos.yaml", "todos: []\n")
        self.write(self.work / "agents" / "_data" / "decisions.yaml", "")
        self.home = self.work / "agents" / "coder"
        self.inbox = self.home / "_inbox"
        self.notes = io.StringIO()
        self.enterContext(mock.patch.dict(os.environ, self.env, clear=True))
        self.enterContext(contextlib.redirect_stderr(self.notes))

    def assert_complete(self):
        self.assertTrue(self.home.is_dir())
        self.assertTrue((self.inbox / "read").is_dir())
        self.assertEqual((self.inbox / ".gitignore").read_text(), "*\n")

    def test_daemon_wake_write_completes_the_inbox_of_a_known_home(self):
        self.home.mkdir()
        path = lib("wakefile").write_wake(self.inbox, "id", "WAKE: review\n")
        self.assertEqual(path.read_text(), "WAKE: review\n")
        self.assert_complete()
        self.assertEqual(self.notes.getvalue().count("Note: created"), 3)
        self.assertNotIn(f"Note: created {self.home}\n", self.notes.getvalue())

    def test_daemon_writes_refuse_a_known_agent_without_a_home_and_create_nothing(self):
        before = sorted(self.work.rglob("*"))
        for write, args in ((lib("wakefile").write_wake, ("id", "text")), (lib("alerts").write_alert, ("key", 1, "t"))):
            with self.subTest(write=write.__name__), self.assertRaisesRegex(
                    fleet_config.FleetConfigError, r"no folder for agent 'coder'.*fleet_agents\.py add"):
                write(self.inbox, *args)
        self.assertEqual(sorted(self.work.rglob("*")), before)

    def test_daemon_alert_write_completes_existing_inbox(self):
        self.inbox.mkdir(parents=True)
        path = lib("alerts").write_alert(self.inbox, "alert", 1, "Needs attention\n")
        self.assertIn("Needs attention", path.read_text())
        self.assert_complete()
        self.assertEqual(self.notes.getvalue().count("Note: created"), 2)

    def test_daemon_writes_refuse_unknown_agent_without_creating_paths(self):
        inbox = self.work / "agents" / "unknown" / "_inbox"
        for module, args in (("wakefile", ("id", "text")), ("alerts", ("key", 1, "text"))):
            with self.subTest(module=module), self.assertRaises(fleet_config.FleetConfigError):
                getattr(lib(module), "write_wake" if module == "wakefile" else "write_alert")(inbox, *args)
            self.assertFalse(inbox.parent.exists())

    def test_daemon_never_creates_unknown_paths_without_a_map_or_outside_custom_root(self):
        selected = self.work / "agents" / "fleet-config.yaml"
        for contents in (None, "root: agents/team\nagents: {}\n"):
            with self.subTest(contents=contents):
                if contents is None:
                    selected.unlink()
                else:
                    selected.write_text(contents)
                inbox = self.work / "agents" / "unknown" / "_inbox"
                with self.assertRaises(fleet_config.FleetConfigError):
                    lib("wakefile").write_wake(inbox, "id", "text", self.env)
                self.assertFalse(inbox.parent.exists())

    def test_daemon_never_creates_unknown_paths_when_the_agents_root_is_absent(self):
        inbox = self.base / "new-work" / "agents" / "unknown" / "_inbox"
        with self.assertRaises(fleet_config.FleetConfigError):
            lib("alerts").write_alert(inbox, "key", 1, "text", self.env)
        self.assertFalse(inbox.parent.exists())

    def assert_untouched(self, err: str):
        self.assertFalse(self.home.exists())
        self.assertIn("Note: no folder for agent coder", err)
        self.assertNotIn("Note: created", err)

    def test_audit_reports_missing_known_home_without_creating_it(self):
        notes = io.StringIO()
        result = lib("audit").raw_herdr_hits(self.load(), notes=notes)
        self.assertEqual(result["unexplained"], [])
        self.assert_untouched(notes.getvalue())

    def test_fleet_agents_validation_reports_missing_known_home_without_creating_it(self):
        module = lib("fleet_agents")
        out, err = io.StringIO(), io.StringIO()
        edges = module.Io(self.env, self.work, self.base / "home", lambda: 0, out, err)
        code = module.main(["entry", "validate", "--fleet", "demo"], edges)
        self.assertEqual(code, 0, err.getvalue())
        self.assert_untouched(err.getvalue())

    def test_agent_check_reports_missing_known_home_without_creating_it(self):
        module = lib("fleet_agents")
        out, err = io.StringIO(), io.StringIO()
        spaces = json.dumps({"result": {"workspaces": [{"workspace_id": "w1", "label": "demo"}]}})
        run = FakeHerdrRun({("agent", "list"): agent_list_json(), ("workspace", "list"): spaces})
        edges = module.Io(self.env, self.work, self.base / "home", lambda: 0, out, err, herdr_run=run)
        with mock.patch.object(lib("agent_live"), "seats", return_value=[]):
            module.main(["agent", "check", "--fleet", "demo"], edges)
        self.assert_untouched(err.getvalue())

    def test_kickoff_completes_known_inbox_and_hides_ignore_file(self):
        self.home.mkdir()
        module = lib("kickoff")
        out, err = io.StringIO(), io.StringIO()
        edges = module.Io(self.env, self.home, lib("herdr").Herdr(FakeHerdrRun()), lib("hygiene").git_runner,
                          datetime.now, out, err)
        self.assertEqual(module.main([], edges), 0, err.getvalue())
        self.assert_complete()
        self.assertNotIn('".gitignore"', out.getvalue())
        document = lib("yamlio").yaml_lite.loads(out.getvalue())
        self.assertEqual(document["inbox"]["unread"], [])

    def test_herdr_send_completes_known_agent_inbox(self):
        self.home.mkdir()
        checks = import_lib("herdr_lib.checks")
        runner = mock.Mock()
        runner.run.return_value = {"result": {"agents": [
            {"pane_id": "w1:p1", "name": "coder", "agent": "codex"}]}}
        with mock.patch.object(checks.Path, "cwd", return_value=self.work):
            self.assertEqual(checks.resolve_target(runner, "coder", None, None)[0], "w1:p1")
        self.assert_complete()

    def test_herdr_send_dry_run_does_not_create_paths(self):
        self.home.mkdir()
        checks = import_lib("herdr_lib.checks")
        runner = mock.Mock()
        runner.run.return_value = {"result": {"agents": [
            {"pane_id": "w1:p1", "name": "coder", "agent": "codex"}]}}
        with mock.patch.object(checks.Path, "cwd", return_value=self.work):
            checks.resolve_target(runner, "coder", None, None, dry_run=True)
        self.assertFalse(self.inbox.exists())

    def test_herdr_send_refuses_a_known_agent_without_a_home_and_creates_nothing(self):
        checks = import_lib("herdr_lib.checks")
        runner = mock.Mock()
        runner.run.return_value = {"result": {"agents": [
            {"pane_id": "w1:p1", "name": "coder", "agent": "codex"}]}}
        for dry_run in (False, True):
            with self.subTest(dry_run=dry_run), mock.patch.object(checks.Path, "cwd", return_value=self.work):
                with self.assertRaisesRegex(import_lib("herdr_lib.errors").SendError, "no folder for agent 'coder'"):
                    checks.resolve_target(runner, "coder", None, None, dry_run=dry_run)
            self.assertFalse(self.home.exists())

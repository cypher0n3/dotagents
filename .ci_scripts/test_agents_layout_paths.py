"""Shared records and inboxes for the approved agents folder layout."""

import io
from unittest import mock

from agent_fleet_test_support import lib
from fleet_config_test_support import ReaderCase
from test_todos_fleet_fields import io_ops
from decision_log_test_support import cli


class AgentsPathsTests(ReaderCase):
    def setUp(self):
        super().setUp()
        self.write(self.work / "agents" / "fleet-config.yaml",
                   "agents:\n  coder:\n    purpose: Writes code.\n    kind: codex\n")

    def test_shared_record_paths(self):
        config = self.load()
        self.assertEqual(config.data_dir(), self.work / "agents" / "_data")
        self.assertEqual(config.worklog_dir(), self.work / "agents" / "_data" / "worklog")
        self.assertEqual(cli.Context(self.env, self.work).log_path(None),
                         self.work / "agents" / "_data" / "decisions.yaml")
        self.assertEqual(lib("policy").board_path({"work": {}}, config), config.data_dir() / "todos.yaml")

    def test_todos_default_in_a_fleet(self):
        with (mock.patch.dict("os.environ", self.env, clear=True),
              mock.patch.object(io_ops.Path, "cwd", return_value=self.work)):
            self.assertEqual(io_ops.get_default_path(), self.work / "agents" / "_data" / "todos.yaml")

    def test_a_creating_command_gives_a_known_agent_a_home_and_complete_inbox(self):
        config = self.load()
        notes = io.StringIO()
        inbox = config.ensure_inbox("coder", notes, create_home=True)
        self.assertTrue(inbox.parent.is_dir())
        self.assertTrue((inbox / "read").is_dir())
        self.assertEqual((inbox / ".gitignore").read_text(), "*\n")
        expected = [inbox.parent, inbox, inbox / "read", inbox / ".gitignore"]
        self.assertEqual(notes.getvalue().splitlines(), [f"Note: created {path}" for path in expected])
        notes.seek(0)
        notes.truncate()
        config.ensure_inbox("coder", notes)
        self.assertEqual(notes.getvalue(), "")

    def test_other_commands_leave_a_missing_home_alone(self):
        with self.assertRaisesRegex(ValueError, "no folder for agent 'coder'"):
            self.load().ensure_inbox("coder", io.StringIO())
        self.assertFalse((self.work / "agents" / "coder").exists())

    def test_existing_inbox_gets_missing_parts(self):
        inbox = self.work / "agents" / "coder" / "_inbox"
        inbox.mkdir(parents=True)
        notes = io.StringIO()
        self.load().ensure_inbox("coder", notes)
        self.assertTrue((inbox / "read").is_dir())
        self.assertEqual((inbox / ".gitignore").read_text(), "*\n")
        self.assertEqual(notes.getvalue().splitlines(),
                         [f"Note: created {path}" for path in (inbox / "read", inbox / ".gitignore")])

    def test_missing_lane_home_uses_the_configured_template_and_dry_run(self):
        self.write(self.work / "agents" / "fleet-config.yaml",
                   'agents:\n  coder:\n    purpose: Builds.\n    kind: codex\n    lane: builders\n'
                   'layout:\n  agents_file: "{root}/{name}/instructions/AGENTS.md"\n')
        config = self.load()
        notes = io.StringIO()
        inbox = config.ensure_inbox("coder", notes, dry_run=True, create_home=True)
        self.assertFalse((self.work / "agents" / "+builders").exists())
        self.assertTrue(all(line.startswith("Note: would create ") for line in notes.getvalue().splitlines()))
        self.assertEqual(inbox, self.work / "agents" / "+builders" / "coder" / "instructions" / "_inbox")
        notes = io.StringIO()
        self.assertEqual(config.ensure_inbox("coder", notes, create_home=True), inbox)
        self.assertEqual((inbox / ".gitignore").read_text(), "*\n")
        (inbox / ".gitignore").write_text("keep my rules\n")
        config.ensure_inbox("coder", io.StringIO())
        self.assertEqual((inbox / ".gitignore").read_text(), "keep my rules\n")

    def test_non_directory_inbox_ancestor_is_refused_before_home_creation(self):
        path = self.work / "agents" / "fleet-config.yaml"
        path.write_text(path.read_text() + 'layout:\n  inbox: "{root}/blocked/{name}/"\n')
        self.write(self.work / "agents" / "blocked", "not a directory\n")
        for dry_run in (True, False):
            with self.subTest(dry_run=dry_run):
                notes = io.StringIO()
                with self.assertRaisesRegex(ValueError, "must be a directory"):
                    self.load().ensure_inbox("coder", notes, dry_run=dry_run, create_home=True)
                self.assertFalse((self.work / "agents" / "coder").exists())
                self.assertEqual(notes.getvalue(), "")

    def test_create_only_known_agent_inbox(self):
        config = self.load()
        (self.work / "agents" / "coder").mkdir()
        notes = io.StringIO()
        inbox = config.ensure_inbox("Coder", notes)
        self.assertEqual(inbox, self.work / "agents" / "coder" / "_inbox")
        self.assertTrue((inbox / "read").is_dir())
        self.assertIn(f"Note: created {inbox}", notes.getvalue())
        config.ensure_inbox("coder", notes)
        self.assertEqual(notes.getvalue().count("Note:"), 3)
        with self.assertRaisesRegex(ValueError, "unknown agent"):
            config.ensure_inbox("unknown", notes)
        self.assertFalse((config.root_dir() / "unknown").exists())

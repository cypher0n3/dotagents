#!/usr/bin/env python3
"""Tests for the settings layers and the config command (spec: task-management.md, Settings, Config Command)."""

from __future__ import annotations

import unittest

from todos_ref_test_support import RefCase, yaml_lite


class PrecedenceTest(RefCase):
    """Board over user file over built-ins (R-TODOS-099, R-TODOS-100, R-TODOS-101)."""

    def test_kinds_from_every_layer_are_combined(self) -> None:
        self.write_user("ref_kinds:\n  - beat\n")
        self.write(self.original.replace("config:\n", "config:\n  ref_kinds:\n    - faction\n"))
        code, _, err = self.cli("update", "other", "--add-ref", "beat:1", "faction:red", "epic:e")
        self.assertEqual(code, 0, err)

    def test_board_tracker_beats_the_user_file(self) -> None:
        self.write_user("trackers:\n  jira-acme:\n    type: jira\n    url: https://user.example.com/{id}\n")
        code, out, _ = self.cli("show", "fix")
        self.assertEqual(code, 0)
        self.assertIn("https://acme.atlassian.net/browse/CORE-1234", out)

    def test_user_file_beats_the_built_in(self) -> None:
        self.write_user("trackers:\n  github:\n    type: github\n"
                        "    url: https://ghe.example.com/{repo}/issues/{number}\n")
        code, out, _ = self.cli("show", "fix")
        self.assertEqual(code, 0)
        self.assertIn("https://ghe.example.com/cypher0n3/dotagents/issues/80", out)

    def test_bad_user_file_is_ignored_with_a_note(self) -> None:
        self.write_user("ref_kinds: 7\n")
        code, out, err = self.cli("show", "fix")
        self.assertEqual(code, 0, err)
        self.assertIn(f"Note: ignored {self.user_file}", err)
        self.assertIn("https://github.com/cypher0n3/dotagents/issues/80", out)

    def test_board_config_with_an_unknown_key_is_refused(self) -> None:
        self.write(self.original.replace("config:\n", "config:\n  colour: red\n"))
        code, _, err = self.cli("list")
        self.assertEqual(code, 1)
        self.assertIn("colour", err)


class ConfigCommandTest(RefCase):
    """config shows and edits the board and the user file (R-TODOS-102)."""

    def test_show_lists_every_layer(self) -> None:
        self.write_user("ref_kinds:\n  - beat\n")
        code, out, err = self.cli("config")
        self.assertEqual(code, 0, err)
        document = yaml_lite.loads(out)
        self.assertEqual(document["ref_kinds"]["user"], ["beat"])
        self.assertIn("epic", document["ref_kinds"]["built_in"])
        self.assertEqual(document["trackers"]["jira-acme"]["from"], "board")
        self.assertEqual(document["trackers"]["github"]["from"], "built-in")
        self.assertEqual(document["user_file"], str(self.user_file))
        self.assertIn("Summary:", out)

    def test_board_kinds_add_and_remove(self) -> None:
        code, out, err = self.cli("config", "--ref-kind", "Faction", "beat")
        self.assertEqual(code, 0, err)
        self.assertIn("Updated board config", out)
        self.assertEqual(self.data()["config"]["ref_kinds"], ["faction", "beat"])
        code, _, err = self.cli("config", "--remove-ref-kind", "faction", "beat")
        self.assertEqual(code, 0, err)
        self.assertNotIn("ref_kinds", self.data()["config"])

    def test_user_file_is_created_and_edited(self) -> None:
        code, out, err = self.cli("config", "--user", "--ref-kind", "beat", "--tracker", "jira-x", "--type", "jira",
                                  "--url", "https://x.example.com/browse/{id}")
        self.assertEqual(code, 0, err)
        self.assertIn("Updated user config", out)
        saved = yaml_lite.loads(self.user_file.read_text(encoding="utf-8"))
        self.assertEqual(saved, {"ref_kinds": ["beat"],
                                 "trackers": {"jira-x": {"type": "jira", "url": "https://x.example.com/browse/{id}"}}})
        self.assertEqual(self.path.read_text(encoding="utf-8"), self.original)
        code, _, err = self.cli("config", "--user", "--remove-tracker", "jira-x", "--remove-ref-kind", "beat")
        self.assertEqual(code, 0, err)
        self.assertEqual(yaml_lite.loads(self.user_file.read_text(encoding="utf-8")) or {}, {})

    def test_board_tracker_set_and_remove(self) -> None:
        code, _, err = self.cli("config", "--tracker", "gh", "--type", "GitHub")
        self.assertEqual(code, 0, err)
        self.assertEqual(self.data()["config"]["trackers"]["gh"], {"type": "github"})
        code, _, err = self.cli("config", "--remove-tracker", "gh", "jira-acme")
        self.assertEqual(code, 0, err)
        self.assertNotIn("config", self.data())

    def test_errors_change_nothing(self) -> None:
        cases = {
            ("--remove-ref-kind", "epic"): "built-in kinds cannot be removed",
            ("--remove-ref-kind", "zebra"): "Ref kind 'zebra' is not in board",
            ("--remove-tracker", "github"): "Tracker 'github' is not in board",
            ("--ref-kind", "9bad"): "Invalid name '9bad'",
            ("--type", "jira"): "--tracker",
            ("--tracker", "x"): "--type",
        }
        for argv, message in cases.items():
            with self.subTest(argv=argv):
                code, _, err = self.cli("config", *argv)
                self.assert_unchanged(code)
                self.assertIn(message, err)

    def test_unreadable_user_file_is_not_overwritten(self) -> None:
        self.write_user("ref_kinds: [unclosed\n")
        code, _, err = self.cli("config", "--user", "--ref-kind", "beat")
        self.assertEqual(code, 1)
        self.assertIn(str(self.user_file), err)
        self.assertEqual(self.user_file.read_text(encoding="utf-8"), "ref_kinds: [unclosed\n")

    def test_no_change(self) -> None:
        self.write(self.original.replace("config:\n", "config:\n  ref_kinds:\n    - faction\n"))
        code, out, _ = self.cli("config", "--ref-kind", "faction")
        self.assertEqual(code, 0)
        self.assertIn("No config changes", out)


if __name__ == "__main__":
    unittest.main()

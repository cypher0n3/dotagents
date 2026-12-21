#!/usr/bin/env python3
"""Tests for ref editing, kinds, trackers, inheritance in show, and move (spec: task-management.md, Refs)."""

from __future__ import annotations

import contextlib
import io
import json
import unittest

from todos_ref_test_support import RefCase, todos

from todos_lib import cli_tolerance


class RefEditTest(RefCase):
    """add --ref, update --add-ref, --remove-ref, and --clear-refs (R-TODOS-092, R-TODOS-093, R-TODOS-094)."""

    def test_add_takes_the_short_form_and_stores_a_mapping(self) -> None:
        code, _, err = self.cli("add", "Write chapter four", "--id", "ch4", "--parent", "book",
                                "--ref", "chapter:4", "scene:storm")
        self.assertEqual(code, 0, err)
        self.assertEqual(self.task("ch4")["refs"], [{"kind": "chapter", "id": "4"}, {"kind": "scene", "id": "storm"}])

    def test_short_form_with_tracker(self) -> None:
        code, _, err = self.cli("update", "other", "--add-ref", "epic@jira-acme:CORE-9")
        self.assertEqual(code, 0, err)
        self.assertEqual(self.task("other")["refs"], [{"kind": "epic", "tracker": "jira-acme", "id": "CORE-9"}])

    def test_add_skips_a_ref_already_held(self) -> None:
        code, out, err = self.cli("update", "ch3", "--add-ref", "chapter:3", "chapter:3b")
        self.assertEqual(code, 0, err)
        self.assertEqual(self.task("ch3")["refs"], [{"kind": "chapter", "id": "3"}, {"kind": "chapter", "id": "3b"}])
        self.assertIn("refs added", out)

    def test_remove_with_tracker_removes_only_that_tracker(self) -> None:
        code, _, err = self.cli("update", "fix", "--remove-ref", "issue@github:cypher0n3/dotagents#80")
        self.assertEqual(code, 0, err)
        self.assertEqual(self.task("fix")["refs"], [{"kind": "issue", "tracker": "jira-acme", "id": "CORE-1234"}])

    def test_remove_without_tracker_matches_any_tracker(self) -> None:
        code, _, err = self.cli("update", "fix", "--remove-ref", "issue:CORE-1234",
                                "issue:cypher0n3/dotagents#80")
        self.assertEqual(code, 0, err)
        self.assertNotIn("refs", self.task("fix"))

    def test_clear_refs(self) -> None:
        code, out, err = self.cli("update", "fix", "--clear-refs")
        self.assertEqual(code, 0, err)
        self.assertNotIn("refs", self.task("fix"))
        self.assertIn("refs cleared", out)

    def test_clear_then_add_replaces(self) -> None:
        code, _, err = self.cli("update", "fix", "--clear-refs", "--add-ref", "bug:login")
        self.assertEqual(code, 0, err)
        self.assertEqual(self.task("fix")["refs"], [{"kind": "bug", "id": "login"}])

    def test_remove_of_an_absent_ref_fails(self) -> None:
        code, _, err = self.cli("update", "fix", "--remove-ref", "issue:nope#1")
        self.assert_unchanged(code)
        self.assertIn("No ref 'issue:nope#1' on task 'fix'", err)

    def test_remove_of_an_inherited_ref_names_its_holder(self) -> None:
        code, _, err = self.cli("update", "scene2", "--remove-ref", "book:novel")
        self.assert_unchanged(code)
        self.assertIn("inherited from 'book'", err)

    def test_mapping_through_input_keeps_the_url(self) -> None:
        document = self.root / "input.yaml"
        document.write_text('add:\n  title: "Plan the budget"\n  id: "budget"\n  ref:\n'
                            '    - kind: "epic"\n      id: "fleet-budget"\n'
                            '      url: "https://example.com/epics/fleet-budget"\n'
                            '    - "chapter:9"\n', encoding="utf-8")
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = cli_tolerance.run_with_input(todos.main, ["--input", str(document), "--file", str(self.path)])
        self.assertEqual(code, 0, err.getvalue() + out.getvalue())
        self.assertEqual(self.task("budget")["refs"], [
            {"kind": "epic", "id": "fleet-budget", "url": "https://example.com/epics/fleet-budget"},
            {"kind": "chapter", "id": "9"}])

    def test_mapping_as_json_text_on_the_command_line(self) -> None:
        ref = json.dumps({"kind": "epic", "id": "e1", "url": "https://example.com/e1"})
        code, _, err = self.cli("update", "other", "--add-ref", ref)
        self.assertEqual(code, 0, err)
        self.assertEqual(self.task("other")["refs"], [{"kind": "epic", "id": "e1", "url": "https://example.com/e1"}])

    def test_malformed_refs_are_usage_errors(self) -> None:
        for ref in ("chapter", ":3", "chapter:", '{"kind": "epic"}', '{"kind": "epic", "id": "1", "x": "y"}',
                    "{not json"):
            with self.subTest(ref=ref):
                code, _, err = self.cli("update", "other", "--add-ref", ref)
                self.assertEqual(code, 2)
                self.assertEqual(self.path.read_text(encoding="utf-8"), self.original)
                self.assertIn("ref", err.lower())

    def test_stored_ref_with_an_unknown_key_is_refused_on_load(self) -> None:
        self.write(self.original.replace("        id: novel\n", "        id: novel\n        note: x\n"))
        code, _, err = self.cli("show", "book")
        self.assertEqual(code, 1)
        self.assertIn("note", err)

    def test_dry_run_writes_nothing(self) -> None:
        code, out, _ = self.cli("update", "other", "--add-ref", "bug:x", "--dry-run")
        self.assertEqual(code, 0)
        self.assertIn("Dry run", out)
        self.assertEqual(self.path.read_text(encoding="utf-8"), self.original)


class RefKindTest(RefCase):
    """Kind slips and unknown kinds (R-TODOS-089, R-TODOS-090, R-TODOS-091)."""

    def test_clear_typo_is_corrected_with_a_note(self) -> None:
        code, _, err = self.cli("update", "other", "--add-ref", "epci:budget")
        self.assertEqual(code, 0, err)
        self.assertEqual(self.task("other")["refs"], [{"kind": "epic", "id": "budget"}])
        self.assertIn("Note: read epci as epic", err)

    def test_case_is_folded(self) -> None:
        code, _, err = self.cli("update", "other", "--add-ref", "Chapter:1")
        self.assertEqual(code, 0, err)
        self.assertEqual(self.task("other")["refs"], [{"kind": "chapter", "id": "1"}])

    def test_unknown_kind_names_the_settings_and_other(self) -> None:
        code, _, err = self.cli("update", "other", "--add-ref", "zebra:1")
        self.assert_unchanged(code)
        self.assertIn("Unknown ref kind 'zebra'", err)
        self.assertIn("config --ref-kind", err)
        self.assertIn(str(self.user_file), err)
        self.assertIn("'other'", err)

    def test_other_is_built_in(self) -> None:
        code, _, err = self.cli("update", "other", "--add-ref", "other:anything")
        self.assertEqual(code, 0, err)

    def test_board_kind_is_accepted(self) -> None:
        self.write(self.original.replace("config:\n", "config:\n  ref_kinds:\n    - faction\n"))
        code, _, err = self.cli("update", "other", "--add-ref", "faction:red")
        self.assertEqual(code, 0, err)


class TrackerTest(RefCase):
    """Tracker names, inference, and ambiguity (R-TODOS-095, R-TODOS-097, R-TODOS-098)."""

    def test_unknown_tracker_fails(self) -> None:
        code, _, err = self.cli("update", "other", "--add-ref", "issue@zzzz:1")
        self.assert_unchanged(code)
        self.assertIn("Unknown tracker 'zzzz'", err)

    def test_tracker_typo_is_corrected(self) -> None:
        code, _, err = self.cli("update", "other", "--add-ref", "issue@githb:o/r#2")
        self.assertEqual(code, 0, err)
        self.assertEqual(self.task("other")["refs"], [{"kind": "issue", "tracker": "github", "id": "o/r#2"}])

    def test_jira_key_infers_the_one_jira_tracker(self) -> None:
        code, _, err = self.cli("update", "other", "--add-ref", "issue:CORE-77")
        self.assertEqual(code, 0, err)
        self.assertEqual(self.task("other")["refs"], [{"kind": "issue", "tracker": "jira-acme", "id": "CORE-77"}])
        self.assertIn("Note: inferred tracker jira-acme for issue:CORE-77", err)

    def test_forge_id_infers_the_one_configured_forge(self) -> None:
        self.write_user("trackers:\n  work:\n    type: gitlab\n"
                        "    url: https://git.example.com/{repo}/-/issues/{number}\n")
        code, _, err = self.cli("update", "other", "--add-ref", "issue:team/app#5")
        self.assertEqual(code, 0, err)
        self.assertEqual(self.task("other")["refs"], [{"kind": "issue", "tracker": "work", "id": "team/app#5"}])

    def test_forge_id_with_no_configured_forge_stores_no_tracker(self) -> None:
        code, _, err = self.cli("update", "other", "--add-ref", "issue:team/app#5")
        self.assertEqual(code, 0, err)
        self.assertEqual(self.task("other")["refs"], [{"kind": "issue", "id": "team/app#5"}])

    def test_two_candidates_are_ambiguous(self) -> None:
        self.write_user("trackers:\n  work:\n    type: github\n")
        self.write(self.original.replace("  trackers:\n", "  trackers:\n    oss:\n      type: gitlab\n"))
        self.original = self.path.read_text(encoding="utf-8")
        code, _, err = self.cli("update", "other", "--add-ref", "issue:team/app#5")
        self.assert_unchanged(code)
        self.assertIn("oss", err)
        self.assertIn("work", err)
        self.assertIn("issue@TRACKER:team/app#5", err)

    def test_given_tracker_is_not_inferred(self) -> None:
        self.write_user("trackers:\n  work:\n    type: github\n  more:\n    type: github\n")
        code, _, err = self.cli("update", "other", "--add-ref", "issue@work:team/app#5")
        self.assertEqual(code, 0, err)


class ShowRefsTest(RefCase):
    """show prints own and inherited refs, with links (R-TODOS-096, R-TODOS-103, R-TODOS-104)."""

    def test_inherited_refs_are_marked_with_their_holder(self) -> None:
        code, out, err = self.cli("show", "scene2")
        self.assertEqual(code, 0, err)
        self.assertIn("Refs:", out)
        self.assertIn("- chapter:3 (from ch3)", out)
        self.assertIn("- book:novel (from book)", out)

    def test_links_are_derived_and_not_stored(self) -> None:
        code, out, err = self.cli("show", "fix")
        self.assertEqual(code, 0, err)
        self.assertIn("- issue@github:cypher0n3/dotagents#80 https://github.com/cypher0n3/dotagents/issues/80", out)
        self.assertIn("- issue@jira-acme:CORE-1234 https://acme.atlassian.net/browse/CORE-1234", out)
        self.assertNotIn("https", self.path.read_text(encoding="utf-8").split("todos:")[1])

    def test_own_url_overrides_the_template(self) -> None:
        self.write(self.original.replace("        id: CORE-1234\n",
                                         "        id: CORE-1234\n        url: https://example.com/c\n"))
        code, out, _ = self.cli("show", "fix")
        self.assertEqual(code, 0)
        self.assertIn("- issue@jira-acme:CORE-1234 https://example.com/c", out)

    def test_subtasks_under_show_list_only_their_own_refs(self) -> None:
        code, out, _ = self.cli("show", "book")
        self.assertEqual(code, 0)
        self.assertNotIn("(from", out)
        self.assertIn("- chapter:3", out)

    def test_move_changes_what_is_inherited_without_an_edit(self) -> None:
        code, _, err = self.cli("move", "scene2", "--root")
        self.assertEqual(code, 0, err)
        self.assertNotIn("refs", self.task("scene2"))
        code, out, _ = self.cli("show", "scene2")
        self.assertNotIn("Refs:", out)
        code, _, err = self.cli("move", "scene2", "--parent", "fix")
        self.assertEqual(code, 0, err)
        code, out, _ = self.cli("show", "scene2")
        self.assertIn("- issue@github:cypher0n3/dotagents#80 https://github.com/cypher0n3/dotagents/issues/80 "
                      "(from fix)", out)
        self.assertNotIn("refs", self.task("scene2"))


if __name__ == "__main__":
    unittest.main()

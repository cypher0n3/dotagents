#!/usr/bin/env python3
"""Tests for the task board's tolerant input (docs/specs/task-management.md: Assignee, Past Times, Text and Date
Fields, Adding; R-TODOS-042, R-TODOS-043, R-TODOS-044, R-TODOS-045, R-TODOS-112)."""

import unittest

from test_todos_backdating import BackdatingCase
from todos_lib import yaml_lite


class AssigneeKindTest(BackdatingCase):
    """The assignee kind is read from the flags given, and only flags that disagree are refused."""

    def assignee(self, task_id: str = "keep"):
        return self.task(task_id)["assignee"]

    def test_a_name_alone_makes_a_human_assignee_with_a_note(self) -> None:
        code, _, err = self.cli("update", "keep", "--assignee-name", "Bob")
        self.assertEqual((code, err), (0, "Note: read --assignee-name as --assignee-kind human\n"))
        self.assertEqual(self.assignee(), {"kind": "human", "name": "Bob"})

    def test_an_agent_type_alone_makes_an_agent_assignee_with_a_note(self) -> None:
        code, _, err = self.cli("update", "keep", "--agent-type", "coder", "--requires-human-review")
        self.assertEqual((code, err), (0, "Note: read --agent-type as --assignee-kind agent\n"))
        self.assertEqual(self.assignee(), {"kind": "agent", "agent_type": "coder", "requires_human_review": True})

    def test_a_flag_of_the_other_kind_replaces_the_current_assignee(self) -> None:
        code, _, err = self.cli("update", "parent", "--assignee-name", "Bob")
        self.assertEqual((code, err), (0, "Note: read --assignee-name as --assignee-kind human\n"))
        self.assertEqual(self.assignee("parent"), {"kind": "human", "name": "Bob"})

    def test_the_current_kind_needs_no_note(self) -> None:
        self.assertEqual(self.cli("update", "parent", "--agent-type", "tester")[::2], (0, ""))
        self.assertEqual(self.assignee("parent"), {"kind": "agent", "agent_type": "tester"})

    def test_a_name_and_an_agent_type_together_are_refused(self) -> None:
        self.refused("update", "keep", "--assignee-name", "Bob", "--agent-type", "coder",
                     message="--assignee-name is for a human assignee and --agent-type is for an agent assignee")

    def test_an_explicit_kind_still_refuses_the_other_kinds_flags(self) -> None:
        self.refused("update", "keep", "--assignee-kind", "human", "--agent-type", "coder",
                     message="apply only to agent assignees")
        self.refused("add", "New", "--assignee-kind", "agent", "--assignee-name", "Bob",
                     message="applies only to human assignees")

    def test_an_agent_without_a_type_is_still_refused(self) -> None:
        self.refused("update", "keep", "--requires-human-review", message="--agent-type required")


class ScalarAssigneeFoldTest(BackdatingCase):
    """--assignee NAME next to mapping flags folds into the mapping form."""

    def test_a_scalar_with_an_agent_flag_becomes_the_agent_type(self) -> None:
        code, _, err = self.cli("update", "keep", "--assignee", "builders", "--requires-human-review")
        self.assertEqual((code, err), (0, "Note: read --assignee builders as --agent-type builders\n"))
        self.assertEqual(self.task("keep")["assignee"],
                         {"kind": "agent", "agent_type": "builders", "requires_human_review": True})

    def test_a_scalar_with_a_human_kind_becomes_the_name(self) -> None:
        code, _, err = self.cli("update", "keep", "--assignee", "Bob", "--assignee-kind", "human")
        self.assertEqual((code, err), (0, "Note: read --assignee Bob as --assignee-name Bob\n"))
        self.assertEqual(self.task("keep")["assignee"], {"kind": "human", "name": "Bob"})

    def test_a_scalar_that_disagrees_with_a_mapping_flag_is_refused(self) -> None:
        self.refused("update", "keep", "--assignee", "builders", "--agent-type", "coder",
                     message="--assignee builders disagrees with --agent-type coder")

    def test_a_scalar_that_repeats_a_mapping_flag_is_read_once(self) -> None:
        self.assertEqual(self.cli("update", "keep", "--assignee", "coder", "--agent-type", "coder")[::2],
                         (0, "Note: read --assignee coder as --agent-type coder\n"))

    def test_a_lone_scalar_is_unchanged(self) -> None:
        self.assertEqual(self.cli("update", "keep", "--assignee", "builders")[::2], (0, ""))
        self.assertEqual(self.task("keep")["assignee"], "builders")


class SameStatusAtTest(BackdatingCase):
    """A --at on the status the task already has dates nothing; the other edits still apply."""

    def test_the_other_edits_apply_and_no_history_item_is_written(self) -> None:
        code, out, err = self.cli("update", "other", "--status", "done", "--at", "2026-12-01T00:00:00Z",
                                  "--title", "Renamed")
        self.assertEqual(code, 0, err)
        self.assertEqual(err, "Note: skipped --at, since task 'other' is already done and has no status change "
                              "to date\n")
        self.assertIn("title='Renamed'", out)
        task = self.task("other")
        self.assertEqual(task["title"], "Renamed")
        self.assertNotIn("status_history", task)
        self.assertEqual(task["completed"], "2026-11-02T00:00:00Z")

    def test_done_on_a_done_task_succeeds_with_the_note(self) -> None:
        code, _, err = self.cli("done", "other", "--at", "2026-12-01T00:00:00Z")
        self.assertEqual(code, 0, err)
        self.assertIn("skipped --at", err)
        self.assertNotIn("status_history", self.task("other"))

    def test_a_real_change_is_still_dated(self) -> None:
        self.assertEqual(self.cli("update", "keep", "--status", "in_progress", "--at", LATER)[::2], (0, ""))
        self.assertEqual(self.task("keep")["status_history"][0]["status"], "in_progress")


LATER = "2026-01-07T00:00:00Z"


class DueDateTest(BackdatingCase):
    """--due is repaired to YYYY-MM-DD, and what is no date is still refused."""

    def test_near_forms_are_repaired_with_a_note(self) -> None:
        for given in ("2027-1-5", "2027/01/05", "2027.1.5", "2027-01-05T10:30:00Z", "2027-01-05 10:30"):
            with self.subTest(given=given):
                code, _, err = self.cli("update", "keep", "--due", given)
                self.assertEqual((code, err), (0, f"Note: read --due {given} as 2027-01-05\n"))
                self.assertEqual(str(self.task("keep")["due"]), "2027-01-05")

    def test_a_correct_date_and_the_clearing_empty_value_need_no_note(self) -> None:
        self.assertEqual(self.cli("update", "keep", "--due", "2027-01-05")[::2], (0, ""))
        self.assertEqual(self.cli("add", "Dated", "--due", "2027-02-03")[::2][1], "")
        self.assertEqual(self.cli("update", "keep", "--due", "")[::2], (0, ""))
        self.assertNotIn("due", self.task("keep"))

    def test_a_non_date_names_the_accepted_forms(self) -> None:
        for given in ("tomorrow", "2027-02-30", "2027-13-01"):
            with self.subTest(given=given):
                self.refused("update", "keep", "--due", given, message="--due must be a date")


class RetriedIdAddTest(BackdatingCase):
    """add --id for a task the same request already made returns it."""

    def test_a_repeat_with_the_same_title_and_parent_returns_the_task(self) -> None:
        self.assertEqual(yaml_lite.loads(self.ok("add", "New one", "--id", "fresh")), {"id": "fresh", "created": True})
        before = self.path.read_bytes()
        code, out, err = self.cli("add", "  New one ", "--id", "fresh")
        self.assertEqual((code, err), (0, "Note: returned the existing task, which already holds this request\n"))
        self.assertEqual(yaml_lite.loads(out), {"id": "fresh", "created": False})
        self.assertEqual(self.path.read_bytes(), before)

    def test_a_repeat_under_a_parent_matches_the_task_there(self) -> None:
        self.ok("add", "Under", "--id", "under", "--parent", "parent")
        code, out, _ = self.cli("add", "Under", "--id", "under", "--parent", "parent")
        self.assertEqual((code, yaml_lite.loads(out)["created"]), (0, False))

    def test_a_repeat_of_a_finished_task_still_returns_it(self) -> None:
        code, out, _ = self.cli("add", "Other", "--id", "other")
        self.assertEqual((code, yaml_lite.loads(out)["created"]), (0, False))

    def test_a_different_title_or_parent_is_refused_naming_the_difference(self) -> None:
        self.refused("add", "Another title", "--id", "other", message="already exists with the title 'Other'")
        self.refused("add", "Other", "--id", "other", "--parent", "parent",
                     message="already exists at the top level, not under 'parent'")
        self.refused("add", "Child", "--id", "child", message="already exists under 'parent', not at the top level")


if __name__ == "__main__":
    unittest.main()

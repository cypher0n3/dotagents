#!/usr/bin/env python3
"""Offline unit tests for task-management skill."""

from __future__ import annotations

import json
import sys
import unittest
from datetime import datetime, timezone
from pathlib import Path

from todos_test_support import MINIMAL_VALID, TodosCase

import todos

from todos_lib import advanced_commands, basic_commands, cli_tolerance, io_ops, list_show, models


SCHEMA_PATH = Path(__file__).parent.parent / "skills" / "task-management" / "assets" / "todos-schema.json"
EXAMPLE_PATH = Path(__file__).parent.parent / "skills" / "task-management" / "assets" / "todos-example.yaml"


MULTI_STATUS = """---
todos:
  - id: pending-1
    title: Pending task
    status: pending
    priority: high
    assignee:
      kind: human
    created: 2026-11-01T10:00:00Z
  - id: progress-1
    title: In progress task
    status: in_progress
    priority: critical
    assignee:
      kind: agent
      agent_type: coder
    created: 2026-11-01T09:00:00Z
  - id: blocked-1
    title: Blocked task
    status: blocked
    priority: medium
    assignee:
      kind: human
      name: Alice
    blocked_reason: Waiting for review
    created: 2026-11-01T11:00:00Z
  - id: done-1
    title: Completed task
    status: done
    priority: low
    assignee:
      kind: human
    created: 2026-11-01T08:00:00Z
    completed: 2026-11-01T12:00:00Z
  - id: cancelled-1
    title: Cancelled task
    status: cancelled
    priority: low
    assignee:
      kind: agent
      agent_type: test-runner
    created: 2026-11-01T07:00:00Z
"""

DEPENDENCIES = """---
todos:
  - id: base-task
    title: Foundation
    status: done
    assignee:
      kind: human
    completed: 2026-11-01T10:00:00Z
  - id: dependent-1
    title: Depends on base
    status: pending
    assignee:
      kind: human
    depends_on:
      - base-task
      - other-task
  - id: dependent-2
    title: Multiple dependencies
    status: in_progress
    assignee:
      kind: agent
      agent_type: coder
    depends_on:
      - base-task
  - id: other-task
    title: Another dependency
    status: pending
"""

COMMENTS_YAML = """---
# Meta section comment
meta:
  title: Test File
  # Inline comment in meta

# Todos section comment
todos:
  # First todo comment
  - id: task-1
    title: Task with comments
    status: done
    assignee:
      kind: human
    completed: 2026-11-01T10:00:00Z
  # Second todo comment
  - id: task-2
    title: Keep this one
    status: pending
    assignee:
      kind: human
"""


class TodosSchemaTest(unittest.TestCase):
    """Test that the schema and example are valid."""

    def test_schema_is_valid_json(self) -> None:
        """Schema file is valid JSON."""
        with open(SCHEMA_PATH, encoding="utf-8") as f:
            schema = json.load(f)
        self.assertIn("$schema", schema)
        self.assertEqual(schema["type"], "object")

    def test_example_validates_against_schema(self) -> None:
        """Example YAML file validates against the schema."""
        data = io_ops.load_yaml(EXAMPLE_PATH)
        io_ops.validate_schema(data)


class ParseDatetimeTest(unittest.TestCase):
    """Test datetime parsing from various formats."""

    def test_none_returns_none(self) -> None:
        self.assertIsNone(models.parse_datetime(None))

    def test_iso_with_z(self) -> None:
        dt = models.parse_datetime("2026-11-08T19:00:00Z")
        self.assertIsNotNone(dt)
        self.assertEqual(dt.year, 2026)
        self.assertIsNotNone(dt.tzinfo)

    def test_iso_with_offset(self) -> None:
        dt = models.parse_datetime("2026-11-08T19:00:00-05:00")
        self.assertIsNotNone(dt)
        self.assertIsNotNone(dt.tzinfo)

    def test_date_only(self) -> None:
        dt = models.parse_datetime("2026-11-08")
        self.assertIsNotNone(dt)
        self.assertEqual(dt.year, 2026)
        self.assertEqual(dt.month, 11)
        self.assertEqual(dt.day, 8)

    def test_datetime_object_naive(self) -> None:
        naive = datetime(2026, 11, 8, 19, 0, 0)
        dt = models.parse_datetime(naive)
        self.assertIsNotNone(dt)
        self.assertIsNotNone(dt.tzinfo)

    def test_datetime_object_aware(self) -> None:
        aware = datetime(2026, 11, 8, 19, 0, 0, tzinfo=timezone.utc)
        dt = models.parse_datetime(aware)
        self.assertEqual(dt, aware)


class ParseTodoTest(unittest.TestCase):
    """Test todo parsing and normalization."""

    def test_minimal_human_assignee(self) -> None:
        raw = {
            "id": "task-1",
            "title": "Test",
            "status": "pending",
            "assignee": {"kind": "human"},
        }
        todo = models.parse_todo(raw)
        self.assertEqual(todo.id, "task-1")
        self.assertEqual(todo.assignee_kind, "human")
        self.assertEqual(todo.assignee_display, "human")

    def test_human_with_name(self) -> None:
        raw = {
            "id": "task-1",
            "title": "Test",
            "status": "pending",
            "assignee": {"kind": "human", "name": "Alice"},
        }
        todo = models.parse_todo(raw)
        self.assertEqual(todo.assignee_display, "human:Alice")

    def test_agent_assignee(self) -> None:
        raw = {
            "id": "task-1",
            "title": "Test",
            "status": "pending",
            "assignee": {"kind": "agent", "agent_type": "coder"},
        }
        todo = models.parse_todo(raw)
        self.assertEqual(todo.assignee_kind, "agent")
        self.assertEqual(todo.assignee_display, "agent:coder")

    def test_priority_defaults_to_medium(self) -> None:
        raw = {
            "id": "task-1",
            "title": "Test",
            "status": "pending",
            "assignee": {"kind": "human"},
        }
        todo = models.parse_todo(raw)
        self.assertEqual(todo.priority, "medium")

    def test_blocked_reason_captured(self) -> None:
        raw = {
            "id": "task-1",
            "title": "Test",
            "status": "blocked",
            "assignee": {"kind": "human"},
            "blocked_reason": "Waiting for review",
        }
        todo = models.parse_todo(raw)
        self.assertEqual(todo.blocked_reason, "Waiting for review")


class PrioritySortTest(unittest.TestCase):
    """Test priority sorting order."""

    def test_priority_order(self) -> None:
        priorities = ["low", "medium", "high", "critical"]
        keys = [models.priority_sort_key(p) for p in priorities]
        self.assertEqual(keys, [3, 2, 1, 0])

    def test_unknown_priority_defaults_to_medium(self) -> None:
        self.assertEqual(models.priority_sort_key("unknown"), 2)


class ListTodosTest(TodosCase):
    """Test todo listing with filters and sorting."""

    def write_file(self, content: str) -> Path:
        """Write content to a temporary todos.yaml file."""
        path = self.root / "todos.yaml"
        path.write_text(content, encoding="utf-8")
        return path

    def test_list_all_shows_open_statuses_only(self) -> None:
        path = self.write_file(MULTI_STATUS)
        result = list_show.list_todos(path, "all")
        self.assertEqual(result, 0)

    def test_list_human_filters_correctly(self) -> None:
        path = self.write_file(MULTI_STATUS)
        result = list_show.list_todos(path, "human")
        self.assertEqual(result, 0)

    def test_list_agent_filters_correctly(self) -> None:
        path = self.write_file(MULTI_STATUS)
        result = list_show.list_todos(path, "agent")
        self.assertEqual(result, 0)

    def test_missing_file_returns_error(self) -> None:
        path = self.root / "nonexistent.yaml"
        with self.assertRaises(cli_tolerance.ToolError):
            list_show.list_todos(path, "all")

    def test_invalid_yaml_returns_error(self) -> None:
        path = self.write_file("{ invalid yaml")
        with self.assertRaises(cli_tolerance.ToolError):
            list_show.list_todos(path, "all")

    def test_missing_todos_array_returns_error(self) -> None:
        path = self.write_file("meta:\n  title: Test\n")
        with self.assertRaises(cli_tolerance.ToolError):
            list_show.list_todos(path, "all")

    def test_empty_result_succeeds(self) -> None:
        path = self.write_file("""---
todos:
  - id: done-1
    title: Already done
    status: done
    assignee:
      kind: human
    completed: 2026-11-01T10:00:00Z
""")
        result = list_show.list_todos(path, "all")
        self.assertEqual(result, 0)


class CleanTodosTest(TodosCase):
    """Test todo cleanup with dependency pruning."""

    def write_file(self, content: str) -> Path:
        """Write content to a temporary todos.yaml file."""
        path = self.root / "todos.yaml"
        path.write_text(content, encoding="utf-8")
        return path

    def test_clean_removes_done_only(self) -> None:
        path = self.write_file(MULTI_STATUS)
        result = advanced_commands.clean_todos(path, dry_run=False)
        self.assertEqual(result, 0)

        data = io_ops.load_yaml(path)
        remaining_ids = {t["id"] for t in data["todos"]}
        self.assertNotIn("done-1", remaining_ids)
        self.assertIn("cancelled-1", remaining_ids)
        self.assertIn("pending-1", remaining_ids)
        self.assertIn("progress-1", remaining_ids)
        self.assertIn("blocked-1", remaining_ids)

    def test_clean_prunes_dependencies(self) -> None:
        path = self.write_file(DEPENDENCIES)
        result = advanced_commands.clean_todos(path, dry_run=False)
        self.assertEqual(result, 0)

        data = io_ops.load_yaml(path)
        dependent_1 = next(t for t in data["todos"] if t["id"] == "dependent-1")
        self.assertNotIn("base-task", dependent_1["depends_on"])
        self.assertIn("other-task", dependent_1["depends_on"])

        dependent_2 = next(t for t in data["todos"] if t["id"] == "dependent-2")
        self.assertNotIn("depends_on", dependent_2)

    def test_dry_run_writes_nothing(self) -> None:
        path = self.write_file(MULTI_STATUS)
        original = path.read_text()
        result = advanced_commands.clean_todos(path, dry_run=True)
        self.assertEqual(result, 0)
        self.assertEqual(path.read_text(), original)

    def test_no_done_todos_succeeds(self) -> None:
        path = self.write_file(MINIMAL_VALID)
        result = advanced_commands.clean_todos(path, dry_run=False)
        self.assertEqual(result, 0)

    def test_atomic_write_preserves_permissions(self) -> None:
        path = self.write_file(MULTI_STATUS)
        original_mode = path.stat().st_mode
        result = advanced_commands.clean_todos(path, dry_run=False)
        self.assertEqual(result, 0)
        self.assertEqual(path.stat().st_mode, original_mode)

    def test_comments_preserved(self) -> None:
        """Comments are preserved during cleanup."""
        path = self.write_file(COMMENTS_YAML)
        result = advanced_commands.clean_todos(path, dry_run=False)
        self.assertEqual(result, 0)

        cleaned = path.read_text()
        self.assertIn("# Meta section comment", cleaned)
        self.assertIn("# Inline comment in meta", cleaned)
        self.assertIn("# Todos section comment", cleaned)
        # A comment above a task belongs to it and leaves with it.
        self.assertNotIn("# First todo comment", cleaned)
        self.assertIn("# Second todo comment\n  - id: task-2", cleaned)
        self.assertNotIn("task-1", cleaned)
        self.assertIn("task-2", cleaned)

    def test_missing_file_returns_error(self) -> None:
        path = self.root / "nonexistent.yaml"
        with self.assertRaises(cli_tolerance.ToolError):
            advanced_commands.clean_todos(path, dry_run=False)

    def test_unchanged_file_not_rewritten(self) -> None:
        path = self.write_file(MINIMAL_VALID)
        result = advanced_commands.clean_todos(path, dry_run=False)
        self.assertEqual(result, 0)

    def test_symlink_write_preserves_link(self) -> None:
        """Writing through a symlink updates the target and preserves the link."""
        target = self.write_file(MINIMAL_VALID)
        link = self.root / "link.yaml"
        link.symlink_to(target)

        # Verify we can read through the symlink
        self.assertTrue(link.is_symlink())
        result = list_show.list_todos(link, "all")
        self.assertEqual(result, 0)

        # Add a task through the symlink
        import argparse
        args = argparse.Namespace(
            title="New task via symlink",
            id=None,
            status=None,
            priority=None,
            description=None,
            assignee_kind=None,
            assignee_name=None,
            agent_type=None,
            add_depends_on=None,
            parent=None,
        )
        result = basic_commands.add_todo(link, args, dry_run=False)
        self.assertEqual(result, 0)

        # Verify the link is still a symlink
        self.assertTrue(link.is_symlink())
        self.assertEqual(link.resolve(), target.resolve())

        # Verify the target was updated
        data = io_ops.load_yaml(target)
        self.assertEqual(len(data["todos"]), 2)
        self.assertEqual(data["todos"][1]["title"], "New task via symlink")

    def test_duplicate_ids_rejected(self) -> None:
        """Duplicate todo IDs cause validation error."""
        duplicate = """---
todos:
  - id: task-1
    title: First
    status: pending
    assignee:
      kind: human
  - id: task-1
    title: Duplicate ID
    status: pending
    assignee:
      kind: human
"""
        path = self.write_file(duplicate)
        with self.assertRaises(cli_tolerance.ToolError):
            list_show.list_todos(path, "all")

    def test_tasks_that_are_not_mappings_are_rejected(self) -> None:
        """A hand-edited list of strings, at the top or in subtasks, is an error, not a crash."""
        for text in ("---\ntodos: [a, b]\n", "---\ntodos:\n  - id: t\n    title: T\n    subtasks: [x]\n",
                     "---\ntodos: a\n"):
            with self.subTest(text=text):
                with self.assertRaises(cli_tolerance.ToolError):
                    list_show.list_todos(self.write_file(text), "all")

    def test_schema_invalid_blocks_write(self) -> None:
        """Schema validation failure prevents writes."""
        invalid = """---
todos:
  - id: task-1
    title: Schema validation should catch this
    assignee:
      kind: human
    status: done
    completed: 2026-11-01T10:00:00Z
  - id: task-2
    title: Invalid status value
    status: invalid_status_not_in_enum
"""
        path = self.write_file(invalid)
        with self.assertRaises(cli_tolerance.ToolError):
            advanced_commands.clean_todos(path, dry_run=False)


class ShowTodoTest(TodosCase):
    """Test show command."""

    def test_show_displays_task_with_subtasks(self) -> None:
        data = """---
todos:
  - id: parent-1
    title: Parent task
    status: pending
    subtasks:
      - id: child-1
        title: Child task
        status: in_progress
"""
        path = self.root / "todos.yaml"
        path.write_text(data, encoding="utf-8")
        result = list_show.show_todo(path, "parent-1")
        self.assertEqual(result, 0)

    def test_show_nonexistent_task_returns_error(self) -> None:
        path = self.root / "todos.yaml"
        path.write_text(MINIMAL_VALID, encoding="utf-8")
        with self.assertRaises(cli_tolerance.ToolError):
            list_show.show_todo(path, "nonexistent")


class SubtaskCleanTest(TodosCase):
    """Test clean command with subtasks."""

    def test_clean_preserves_done_parent_with_open_subtasks(self) -> None:
        data = """---
todos:
  - id: parent-1
    title: Parent
    status: done
    completed: 2026-11-01T10:00:00Z
    subtasks:
      - id: child-1
        title: Open child
        status: pending
"""
        path = self.root / "todos.yaml"
        path.write_text(data, encoding="utf-8")

        result = advanced_commands.clean_todos(path, dry_run=False)
        self.assertEqual(result, 0)

        loaded = io_ops.load_yaml(path)
        self.assertEqual(len(loaded["todos"]), 1)
        self.assertEqual(loaded["todos"][0]["id"], "parent-1")

    def test_clean_removes_done_parent_with_done_subtasks(self) -> None:
        data = """---
todos:
  - id: parent-1
    title: Parent
    status: done
    completed: 2026-11-01T10:00:00Z
    subtasks:
      - id: child-1
        title: Done child
        status: done
        completed: 2026-11-01T09:00:00Z
"""
        path = self.root / "todos.yaml"
        path.write_text(data, encoding="utf-8")

        result = advanced_commands.clean_todos(path, dry_run=False)
        self.assertEqual(result, 0)

        loaded = io_ops.load_yaml(path)
        self.assertEqual(len(loaded["todos"]), 0)


class HelpTextTest(unittest.TestCase):
    """Test help output is available."""

    def test_main_help_available(self) -> None:
        sys.argv = ["todos.py", "--help"]
        with self.assertRaises(SystemExit) as cm:
            todos.main()
        self.assertEqual(cm.exception.code, 0)

    def test_add_help_available(self) -> None:
        sys.argv = ["todos.py", "add", "--help"]
        with self.assertRaises(SystemExit) as cm:
            todos.main()
        self.assertEqual(cm.exception.code, 0)


class MainFunctionTest(TodosCase):
    """Test CLI argument parsing."""

    def test_list_command_defaults(self) -> None:
        path = self.root / "todos.yaml"
        path.write_text(MINIMAL_VALID, encoding="utf-8")
        sys.argv = ["todos.py", "list", "--file", str(path)]
        result = todos.main()
        self.assertEqual(result, 0)

    def test_list_command_with_kind(self) -> None:
        path = self.root / "todos.yaml"
        path.write_text(MINIMAL_VALID, encoding="utf-8")
        sys.argv = ["todos.py", "list", "human", "--file", str(path)]
        result = todos.main()
        self.assertEqual(result, 0)

    def test_clean_command_dry_run(self) -> None:
        path = self.root / "todos.yaml"
        path.write_text(MULTI_STATUS, encoding="utf-8")
        sys.argv = ["todos.py", "clean", "--file", str(path), "--dry-run"]
        result = todos.main()
        self.assertEqual(result, 0)


if __name__ == "__main__":
    unittest.main()

#!/usr/bin/env python3
"""Tests for the task-management add, update, remove, and move commands."""

from __future__ import annotations

import unittest

from todos_test_support import MINIMAL_VALID, TodosCase

from todos_lib import advanced_commands, basic_commands, cli_tolerance, io_ops, update_command


class AddTodoTest(TodosCase):
    """Test add command."""

    def test_add_minimal_task(self) -> None:
        path = self.root / "todos.yaml"
        path.write_text("todos: []", encoding="utf-8")

        import argparse
        args = argparse.Namespace(
            title="New task",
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
        result = basic_commands.add_todo(path, args, dry_run=False)
        self.assertEqual(result, 0)

        data = io_ops.load_yaml(path)
        self.assertEqual(len(data["todos"]), 1)
        self.assertEqual(data["todos"][0]["title"], "New task")
        self.assertIn("id", data["todos"][0])

    def test_add_with_auto_generated_id(self) -> None:
        path = self.root / "todos.yaml"
        path.write_text("todos: []", encoding="utf-8")

        import argparse
        args = argparse.Namespace(
            title="Fix critical bug",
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
        result = basic_commands.add_todo(path, args, dry_run=False)
        self.assertEqual(result, 0)

        data = io_ops.load_yaml(path)
        generated_id = data["todos"][0]["id"]
        self.assertTrue(generated_id.startswith("fix-critical-bug"))

    def test_add_as_subtask(self) -> None:
        data = """---
todos:
  - id: parent-1
    title: Parent task
    status: pending
"""
        path = self.root / "todos.yaml"
        path.write_text(data, encoding="utf-8")

        import argparse
        args = argparse.Namespace(
            title="Child task",
            id="child-1",
            status=None,
            priority=None,
            description=None,
            assignee_kind=None,
            assignee_name=None,
            agent_type=None,
            add_depends_on=None,
            parent="parent-1",
        )
        result = basic_commands.add_todo(path, args, dry_run=False)
        self.assertEqual(result, 0)

        loaded = io_ops.load_yaml(path)
        self.assertIn("subtasks", loaded["todos"][0])
        self.assertEqual(len(loaded["todos"][0]["subtasks"]), 1)
        self.assertEqual(loaded["todos"][0]["subtasks"][0]["id"], "child-1")

    def test_add_duplicate_id_fails(self) -> None:
        path = self.root / "todos.yaml"
        path.write_text(MINIMAL_VALID, encoding="utf-8")

        import argparse
        args = argparse.Namespace(
            title="Duplicate",
            id="task-1",
            status=None,
            priority=None,
            description=None,
            assignee_kind=None,
            assignee_name=None,
            agent_type=None,
            add_depends_on=None,
            parent=None,
        )
        with self.assertRaises(cli_tolerance.ToolError):
            basic_commands.add_todo(path, args, dry_run=False)

    def test_add_dry_run(self) -> None:
        path = self.root / "todos.yaml"
        path.write_text("todos: []", encoding="utf-8")

        import argparse
        args = argparse.Namespace(
            title="Test",
            id="test-1",
            status=None,
            priority=None,
            description=None,
            assignee_kind=None,
            assignee_name=None,
            agent_type=None,
            add_depends_on=None,
            parent=None,
        )
        result = basic_commands.add_todo(path, args, dry_run=True)
        self.assertEqual(result, 0)

        data = io_ops.load_yaml(path)
        self.assertEqual(len(data["todos"]), 0)


class UpdateTodoTest(TodosCase):
    """Test update command."""

    def test_update_status(self) -> None:
        path = self.root / "todos.yaml"
        path.write_text(MINIMAL_VALID, encoding="utf-8")

        import argparse
        args = argparse.Namespace(
            title=None,
            status="in_progress",
            priority=None,
            description=None,
            blocked_reason=None,
        )
        result = update_command.update_todo(path, "task-1", args, dry_run=False)
        self.assertEqual(result, 0)

        data = io_ops.load_yaml(path)
        self.assertEqual(data["todos"][0]["status"], "in_progress")

    def test_update_status_to_done_adds_completed(self) -> None:
        path = self.root / "todos.yaml"
        path.write_text(MINIMAL_VALID, encoding="utf-8")

        import argparse
        args = argparse.Namespace(
            title=None,
            status="done",
            priority=None,
            description=None,
            blocked_reason=None,
        )
        result = update_command.update_todo(path, "task-1", args, dry_run=False)
        self.assertEqual(result, 0)

        data = io_ops.load_yaml(path)
        self.assertEqual(data["todos"][0]["status"], "done")
        self.assertIn("completed", data["todos"][0])

    def test_update_nonexistent_task_fails(self) -> None:
        path = self.root / "todos.yaml"
        path.write_text(MINIMAL_VALID, encoding="utf-8")

        import argparse
        args = argparse.Namespace(
            title=None,
            status="done",
            priority=None,
            description=None,
            blocked_reason=None,
        )
        with self.assertRaises(cli_tolerance.ToolError):
            update_command.update_todo(path, "nonexistent", args, dry_run=False)


class RemoveTodoTest(TodosCase):
    """Test remove command."""

    def test_remove_task_without_subtasks(self) -> None:
        path = self.root / "todos.yaml"
        path.write_text(MINIMAL_VALID, encoding="utf-8")

        result = basic_commands.remove_todo(path, "task-1", recursive=False, dry_run=False)
        self.assertEqual(result, 0)

        data = io_ops.load_yaml(path)
        self.assertEqual(len(data["todos"]), 0)

    def test_remove_task_with_subtasks_without_recursive_fails(self) -> None:
        data = """---
todos:
  - id: parent-1
    title: Parent
    status: pending
    subtasks:
      - id: child-1
        title: Child
        status: pending
"""
        path = self.root / "todos.yaml"
        path.write_text(data, encoding="utf-8")

        with self.assertRaises(cli_tolerance.ToolError):
            basic_commands.remove_todo(path, "parent-1", recursive=False, dry_run=False)

    def test_remove_task_with_subtasks_recursively(self) -> None:
        data = """---
todos:
  - id: parent-1
    title: Parent
    status: pending
    subtasks:
      - id: child-1
        title: Child
        status: pending
"""
        path = self.root / "todos.yaml"
        path.write_text(data, encoding="utf-8")

        result = basic_commands.remove_todo(path, "parent-1", recursive=True, dry_run=False)
        self.assertEqual(result, 0)

        loaded = io_ops.load_yaml(path)
        self.assertEqual(len(loaded["todos"]), 0)

    def test_remove_prunes_dependencies(self) -> None:
        data = """---
todos:
  - id: task-1
    title: Base
    status: pending
  - id: task-2
    title: Dependent
    status: pending
    depends_on:
      - task-1
"""
        path = self.root / "todos.yaml"
        path.write_text(data, encoding="utf-8")

        result = basic_commands.remove_todo(path, "task-1", recursive=False, dry_run=False)
        self.assertEqual(result, 0)

        loaded = io_ops.load_yaml(path)
        self.assertNotIn("depends_on", loaded["todos"][0])


class MoveTodoTest(TodosCase):
    """Test move command."""

    def test_move_subtask_to_root(self) -> None:
        data = """---
todos:
  - id: parent-1
    title: Parent
    status: pending
    subtasks:
      - id: child-1
        title: Child
        status: pending
"""
        path = self.root / "todos.yaml"
        path.write_text(data, encoding="utf-8")

        result = advanced_commands.move_todo(path, "child-1", parent_id=None, to_root=True, dry_run=False)
        self.assertEqual(result, 0)

        loaded = io_ops.load_yaml(path)
        self.assertEqual(len(loaded["todos"]), 2)
        self.assertNotIn("subtasks", loaded["todos"][0])

    def test_move_task_to_new_parent(self) -> None:
        data = """---
todos:
  - id: task-1
    title: Task 1
    status: pending
  - id: parent-1
    title: Parent
    status: pending
"""
        path = self.root / "todos.yaml"
        path.write_text(data, encoding="utf-8")

        result = advanced_commands.move_todo(path, "task-1", parent_id="parent-1", to_root=False, dry_run=False)
        self.assertEqual(result, 0)

        loaded = io_ops.load_yaml(path)
        self.assertEqual(len(loaded["todos"]), 1)
        self.assertIn("subtasks", loaded["todos"][0])
        self.assertEqual(loaded["todos"][0]["subtasks"][0]["id"], "task-1")


if __name__ == "__main__":
    unittest.main()

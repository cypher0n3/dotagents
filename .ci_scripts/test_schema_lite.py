#!/usr/bin/env python3
"""Offline unit tests for the schema_lite JSON Schema subset validator in skills/_lib."""

from __future__ import annotations

import json
import unittest

from yaml_lite_test_support import REPO, schema_lite, yaml_lite

TODOS_SCHEMA = json.loads((REPO / "skills/task-management/assets/todos-schema.json").read_text(encoding="utf-8"))


def messages(instance: object, schema: dict) -> list[str]:
    return [str(error) for error in schema_lite.iter_errors(instance, schema)]


class ResolveTest(unittest.TestCase):
    def test_follows_local_refs_until_a_schema_names_no_other(self) -> None:
        root = {"$defs": {"a/b": {"$ref": "#/$defs/c"}, "c": {"type": "string"}}}
        self.assertEqual(schema_lite.resolve({"$ref": "#/$defs/a~1b"}, root), {"type": "string"})
        self.assertEqual(schema_lite.resolve({"type": "integer"}, root), {"type": "integer"})

    def test_a_ref_that_is_not_local_or_does_not_resolve_is_a_schema_error(self) -> None:
        for ref in ("http://x", "#/$defs/none"):
            with self.subTest(ref=ref), self.assertRaises(schema_lite.SchemaError):
                schema_lite.resolve({"$ref": ref}, {"$defs": {}})


class KeywordTest(unittest.TestCase):
    def test_passing_and_failing_values(self) -> None:
        cases = [
            ({"type": "string"}, "x", 1),
            ({"type": ["string", "null"]}, None, 2),
            ({"type": "integer"}, 3.0, 3.5),
            ({"type": "integer"}, 3, True),
            ({"type": "number"}, 1.5, False),
            ({"type": "boolean"}, True, 1),
            ({"type": "object"}, {}, []),
            ({"type": "array"}, [], {}),
            ({"enum": ["a", 1]}, 1.0, True),
            ({"const": False}, False, 0),
            ({"minLength": 2}, "ab", "a"),
            ({"maxLength": 2}, "ab", "abc"),
            ({"pattern": "^a[0-9]$"}, "a1", "b1"),
            ({"minimum": 60}, 60, 59),
            ({"maximum": 5}, 5, 6),
            ({"uniqueItems": True}, [1, "1", True], [{"a": 1}, {"a": 1.0}]),
            ({"items": {"type": "string"}}, ["a"], ["a", 2]),
            ({"required": ["a"]}, {"a": 1}, {"b": 1}),
            ({"properties": {"a": {"type": "string"}}}, {"a": "x", "b": 1}, {"a": 1}),
            ({"properties": {"a": {}}, "additionalProperties": False}, {"a": 1}, {"a": 1, "b": 2}),
            ({"additionalProperties": {"type": "integer"}}, {"b": 2}, {"b": "x"}),
            ({"oneOf": [{"type": "string"}, {"minLength": 1}]}, 5, "x"),
            ({"$defs": {"s": {"type": "string"}}, "$ref": "#/$defs/s"}, "x", 1),
            ({"items": False}, [], [1]),
            ({"uniqueItems": True, "additionalProperties": False}, [[1], [True]], [[1], [1.0]]),
        ]
        for schema, good, bad in cases:
            with self.subTest(schema=schema):
                self.assertEqual(messages(good, schema), [])
                self.assertEqual(len(messages(bad, schema)), 1, bad)

    def test_annotations_never_fail(self) -> None:
        schema = {"$schema": "x", "$id": "y", "$comment": "c", "title": "t", "description": "d",
                  "default": 1, "examples": [1], "format": "date-time", "items": True}
        self.assertEqual(messages("not a date", schema), [])

    def test_validate_raises_the_first_error_with_its_path(self) -> None:
        schema = {"properties": {"a": {"items": {"type": "integer"}}}}
        with self.assertRaises(schema_lite.SchemaValidationError) as caught:
            schema_lite.validate({"a": [1, "x", "y"]}, schema)
        self.assertEqual(caught.exception.path, "$.a[1]")
        self.assertIn("is not of type integer", caught.exception.message)

    def test_bad_schemas_are_reported(self) -> None:
        for schema in ({"anyOf": []}, {"type": "text"}, {"$ref": "http://x"}, {"$ref": "#/$defs/none"},
                       {"required": True}, {"enum": "a"}, {"properties": []}, {"items": [{}]},
                       {"oneOf": {}}, {"properties": {"a": 3}}):
            with self.subTest(schema=schema), self.assertRaises(schema_lite.SchemaError):
                schema_lite.iter_errors({"a": 1}, schema)


class TodosSchemaTest(unittest.TestCase):
    def test_example_file_is_valid(self) -> None:
        data = yaml_lite.load(REPO / "skills/task-management/assets/todos-example.yaml")
        self.assertEqual(messages(data, TODOS_SCHEMA), [])

    def test_invalid_todos_are_reported(self) -> None:
        data = {"todos": [{"title": ""}, {"title": "x", "status": "maybe"},
                          {"title": "y", "assignee": {"kind": "agent"}}, {"id": "z"}]}
        self.assertEqual(messages(data, TODOS_SCHEMA), [
            '$.todos[0].title: "" is shorter than 1',
            '$.todos[1].status: "maybe" is not one of ["pending", "in_progress", "blocked", "done", "cancelled"]',
            '$.todos[2].assignee: {"kind": "agent"} matches 0 of the oneOf schemas, not one',
            "$.todos[3]: 'title' is a required property",
        ])


if __name__ == "__main__":
    unittest.main()

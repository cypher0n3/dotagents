#!/usr/bin/env python3
"""Offline unit tests for the yaml_lite round-trip YAML subset library in skills/_lib."""

from __future__ import annotations

import math
import tempfile
import unittest
from pathlib import Path

from yaml_lite_test_support import REPO, yaml_lite

ROUND_TRIP_FILES = (
    "skills/task-management/assets/todos-example.yaml",
    "skills/agent-fleet/references/agent-kinds.yaml",
    "skills/agent-fleet/references/policy-schema.yaml",
)

# The layout ruamel.yaml gave todos files: indentless sequences and quoted timestamps.
RUAMEL_TODOS = """meta:
  title: 'T: x'
  created: '2026-12-11T07:45:50.677668+00:00'
todos:
- id: a
  title: "A 'quoted' # title"
  description: "multi\\nline\\n"
  due: '2026-12-01'
  assignee:
    kind: agent
    agent_type: coder
  tags:
  - x
  subtasks:
  - id: b
    title: yes
    files:
    - path: p.py
      op: create
"""

COMMENTED = """# yaml-language-server: $schema=todos-schema.json
---
# top comment
meta:
  title: Demo  # trailing
  # before created
  created: 2026-11-08T19:00:00Z

todos:
  # first task
  - id: one   # first key
    tags:
      - a  # item comment
      - 'b'
    notes: |
      line one
        indented
    folded: >-
      folded
      text
  - id: two
    empty: []
    nothing:
    map: {}
# footer
"""


def round_trip(text: str) -> str:
    return yaml_lite.dumps(yaml_lite.loads(text))


class RoundTripTest(unittest.TestCase):
    def test_repository_files_round_trip_byte_for_byte(self) -> None:
        for relative in ROUND_TRIP_FILES:
            with self.subTest(path=relative):
                text = (REPO / relative).read_text(encoding="utf-8")
                self.assertEqual(round_trip(text), text)

    def test_ruamel_written_todos_round_trip(self) -> None:
        self.assertEqual(round_trip(RUAMEL_TODOS), RUAMEL_TODOS)
        data = yaml_lite.loads(RUAMEL_TODOS)
        self.assertEqual(data["todos"][0]["subtasks"][0]["title"], "yes")
        self.assertEqual(data["todos"][0]["description"], "multi\nline\n")

    def test_comments_and_styles_round_trip(self) -> None:
        self.assertEqual(round_trip(COMMENTED), COMMENTED)
        data = yaml_lite.loads(COMMENTED)
        task = data["todos"][0]
        self.assertEqual(task["notes"], "line one\n  indented\n")
        self.assertEqual(task["folded"], "folded text")
        self.assertEqual(data["todos"][1], {"id": "two", "empty": [], "nothing": None, "map": {}})

    def test_edit_keeps_unrelated_comments(self) -> None:
        data = yaml_lite.loads(COMMENTED)
        data["meta"]["title"] = "Changed"
        del data["meta"]["created"]
        data["todos"][0]["tags"].append("c")
        out = yaml_lite.dumps(data)
        self.assertIn("  title: Changed  # trailing\n", out)
        self.assertNotIn("before created", out)
        self.assertIn("      - a  # item comment\n      - 'b'\n      - c\n", out)
        self.assertTrue(out.startswith("# yaml-language-server"))
        self.assertTrue(out.endswith("# footer\n"))

    def test_moved_item_keeps_its_comments(self) -> None:
        data = yaml_lite.loads(COMMENTED)
        first = data["todos"].pop(0)
        data["todos"].append(first)
        out = yaml_lite.dumps(data)
        self.assertLess(out.index("- id: two"), out.index("# first task"))
        self.assertEqual(yaml_lite.loads(out)["todos"][1]["id"], "one")

    def test_new_entries_follow_the_file_sequence_style(self) -> None:
        data = yaml_lite.loads(RUAMEL_TODOS)
        data["todos"].append({"id": "c", "tags": ["p"], "body": "a\nb\n"})
        out = yaml_lite.dumps(data)
        self.assertIn("- id: c\n  tags:\n  - p\n  body: |\n    a\n    b\n", out)
        self.assertEqual(yaml_lite.loads(out), data)

    def test_plain_data_dumps_canonically(self) -> None:
        data = {"a": {"b": [1, {"c": None, "d": True}]}, "e": [], "f": {}}
        self.assertEqual(yaml_lite.dumps(data), "a:\n  b:\n    - 1\n    - c: null\n      d: true\ne: []\nf: {}\n")
        self.assertEqual(yaml_lite.dumps([]), "[]\n")
        self.assertEqual(yaml_lite.dumps({}), "{}\n")

    def test_load_and_dump_files(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp) / "x.yaml"
            yaml_lite.dump({"k": "v"}, path, yaml_lite.Tool("edge-skill", "edge.py"))
            self.assertEqual(yaml_lite.load(path), {"k": "v"})

    def test_loading_a_file_that_is_not_utf8_raises_yaml_lite_error(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp) / "x.yaml"
            path.write_bytes(b"a: \xff\n")
            with self.assertRaisesRegex(yaml_lite.YamlLiteError, "not UTF-8"):
                yaml_lite.load(path)

    def test_root_sequence_and_block_scalar_before_blank_lines(self) -> None:
        text = "- a\n- k: |\n    body\n\n\n  n: 1\n"
        self.assertEqual(round_trip(text), text)
        self.assertEqual(yaml_lite.loads(text), ["a", {"k": "body\n", "n": 1}])

    def test_empty_document_is_none(self) -> None:
        self.assertIsNone(yaml_lite.loads("# only a comment\n\n"))


class ScalarTest(unittest.TestCase):
    def test_core_schema_resolution(self) -> None:
        cases = {
            "null": None, "~": None, "NULL": None, "true": True, "False": False, "12": 12, "-3": -3,
            "0o17": 15, "0x1F": 31, "1.5": 1.5, "1e3": 1000.0, ".inf": math.inf, "-.inf": -math.inf,
            "yes": "yes", "2026-11-09": "2026-11-09", "http://x": "http://x", "a #b": "a", "a#b": "a#b",
        }
        for text, expected in cases.items():
            with self.subTest(text=text):
                self.assertEqual(yaml_lite.loads(f"k: {text}\n")["k"], expected)
        self.assertTrue(math.isnan(yaml_lite.loads("k: .nan\n")["k"]))

    def test_quoted_scalars(self) -> None:
        data = yaml_lite.loads("a: 'it''s # x'\nb: \"t\\tq\\\"\\x41\\u00e9\\U0001F600\\N\"\n'c d': 1\n")
        self.assertEqual(data, {"a": "it's # x", "b": "t\tq\"A\u00e9\U0001F600\x85", "c d": 1})

    def test_block_scalar_chomping_and_folding(self) -> None:
        cases = {
            "|-\n  a\n  b\n": "a\nb", "|+\n  a\n\n": "a\n\n", ">\n  a\n  b\n\n  c\n   d\n  e\n": "a b\nc\n d\ne\n",
            "|\n": "", ">+\n\n": "",
        }
        for body, expected in cases.items():
            with self.subTest(body=body):
                self.assertEqual(yaml_lite.loads(f"k: {body}")["k"], expected)

    def test_every_written_value_reads_back_with_its_type(self) -> None:
        values = [
            None, True, False, 0, -7, 2.5, 1e20, math.inf, -math.inf, "", " pad", "yes", "No", "null", "12",
            "1.0", "2026-01-01", "2026-01-01T00:00:00Z", "a: b", "a #b", "- x", "#x", "x:", "'q'", '"q"',
            "tab\there", "bell\a", "line\nbreak", "end\n", "two\n\n", "\n", " lead\nx", "trail \n", "é",
            "\U0001F600\x00", "\u2028\U000E0001", "a\n  \nb",
            "{}", "[]", "&a", "*a", "!t", "%d", "@x", "`x", "|", ">", "?", "~",
        ]
        for value in values:
            with self.subTest(value=value):
                self.assertEqual(yaml_lite.loads(yaml_lite.dumps({"k": value, "l": [value]})),
                                 {"k": value, "l": [value]})
        self.assertTrue(math.isnan(yaml_lite.loads(yaml_lite.dumps({"k": math.nan}))["k"]))

    def test_keys_are_quoted_when_needed(self) -> None:
        for key in ("1", "true", "a: b", "", "yes", "-x"):
            with self.subTest(key=key):
                self.assertEqual(yaml_lite.loads(yaml_lite.dumps({key: 1})), {key: 1})

    def test_unwritable_values_are_rejected(self) -> None:
        for data in ({"k": object()}, {1: "x"}, {"k": [[1]]}, "scalar"):
            with self.subTest(data=data), self.assertRaises(yaml_lite.YamlLiteError):
                yaml_lite.dumps(data)


class RejectionTest(unittest.TestCase):
    CASES = {
        "a: &x 1\n": (1, "anchors"),
        "a: *x\n": (1, "aliases"),
        "a: !t 1\n": (1, "tags"),
        "%YAML 1.2\n---\na: 1\n": (1, "directives"),
        "a: 1\n---\nb: 2\n": (2, "documents"),
        "a: 1\n...\n": (2, "documents"),
        "a:\n\tb: 1\n": (2, "tabs"),
        "a: 1\n  b: 2\n": (2, "indentation"),
        "a: one\n  two\n": (2, "indentation"),
        "a: b: c\n": (1, "': '"),
        "a: 'x' y\n": (1, "drop text after the closing quote"),
        "a: \"x\" y\n": (1, "after closing quote"),
        "a: \"x\n": (1, "double-quoted"),
        "a: \"x\n  y\"\n": (1, "use a block scalar (`key: |` or `key: >-`)"),
        "a: 'x\n  y'\n": (1, "use a block scalar (`key: |` or `key: >-`)"),
        "a: 'it's'\n": (1, "write '' for a quote"),
        "a: \"\\q\"\n": (1, "escape"),
        "a: 1\na: 2\n": (2, "duplicate"),
        "1: x\n": (1, "not a string"),
        "a: |2\n  x\n": (1, "block scalar header"),
        "a: |\n    x\n  y\n": (3, "indented less"),
        "- - a\n": (1, "nested sequences"),
        "- [x]\n": (1, "nested sequences"),
        "-\n  a: 1\n": (2, "bare '-'"),
        "? a\n": (1, "unsupported"),
        "just text\n": (1, "expected 'key: value'"),
        "  a: 1\n": (1, "column 0"),
        "a:\n  b: 1\n  - c\n": (3, "expected 'key: value'"),
        "a: @x\n": (1, "reserved"),
        "- a\nb: 1\n": (2, "indentation"),
        "\"a: 1\n": (1, "double-quoted"),
    }

    def test_unsupported_yaml_names_the_line(self) -> None:
        for text, (line, message) in self.CASES.items():
            with self.subTest(text=text):
                with self.assertRaises(yaml_lite.YamlLiteError) as caught:
                    yaml_lite.loads(text)
                self.assertEqual(caught.exception.line, line)
                self.assertIn(message, str(caught.exception))


MIXED = """# kept
meta:
  title: Mixed  # note
todos:
- id: one
  tags: [a, 'b, c']  # tail
  assignee: {kind: agent, agent_type: coder}
  files:
  - {path: src/a.py, op: update}
- id: two
  depends_on: []
"""

MIXED_REPAIRED = """# kept
meta:
  title: Mixed  # note
todos:
- id: one
  tags:  # tail
  - a
  - b, c
  assignee:
    kind: agent
    agent_type: coder
  files:
  - path: src/a.py
    op: update
- id: two
  depends_on: []
"""


class FlowRepairTest(unittest.TestCase):
    def test_mixed_file_repairs_flow_and_keeps_block_content(self) -> None:
        data = yaml_lite.loads(MIXED)
        self.assertEqual(data.yaml_repairs, [6, 7, 9])
        self.assertEqual(yaml_lite.dumps(data), MIXED_REPAIRED)
        again = yaml_lite.loads(MIXED_REPAIRED)
        self.assertEqual(again, data)
        self.assertEqual(again.yaml_repairs, [])
        self.assertEqual(yaml_lite.dumps(again), MIXED_REPAIRED)

    def test_block_only_files_report_no_repairs(self) -> None:
        self.assertEqual(yaml_lite.loads(COMMENTED).yaml_repairs, [])

    def test_quoted_edge_cases(self) -> None:
        text = """k: ['a, b', "c: d", '[x]', "{y}", 'it''s', "q\\"r", '# not a comment', plain words]  # c\n"""
        self.assertEqual(yaml_lite.loads(text)["k"],
                         ["a, b", "c: d", "[x]", "{y}", "it's", 'q"r', "# not a comment", "plain words"])

    def test_scalar_types_and_trailing_comma(self) -> None:
        data = yaml_lite.loads("k: [1, 2.5, true, null, ~, '1', ]\nm: {a: , b: x}\n")
        self.assertEqual(data, {"k": [1, 2.5, True, None, None, "1"], "m": {"a": None, "b": "x"}})

    def test_nested_flows(self) -> None:
        data = yaml_lite.loads("a: {b: [1, {c: d}], e: {}}\nl:\n  - {x: [w], z: []}  # item\n")
        self.assertEqual(data, {"a": {"b": [1, {"c": "d"}], "e": {}}, "l": [{"x": ["w"], "z": []}]})
        out = yaml_lite.dumps(data)
        self.assertIn("  - x:  # item\n      - w\n    z: []\n", out)
        self.assertEqual(yaml_lite.loads(out), data)

    def test_unparseable_flows_raise_with_the_line(self) -> None:
        cases = {
            "a: [x, [y]]\n": "nested sequences",
            "a: [[x]]\n": "nested sequences",
            "a: [x\n": "multi-line",
            "a: ['x\n": "multi-line",
            "a: {b}\n": "expected ':'",
            "a: {b:c}\n": "plain value",
            'a: {"b":c}\n': "expected a space",
            "a: [b: c]\n": "pair inside a flow sequence",
            "a: [x, , y]\n": "empty entry",
            "a: {b: 1, b: 2}\n": "duplicate",
            "a: {1: x}\n": "not a string",
            "a: [x] y\n": "unexpected text",
            "a: [x y]\n": None,
            "a: [&x]\n": "anchors",
            "a: [http://x]\n": "may not contain ':'",
            "a: [x}\n": "expected ','",
            "a: ['x' y]\n": "expected ','",
        }
        for text, message in cases.items():
            with self.subTest(text=text):
                if message is None:
                    self.assertEqual(yaml_lite.loads(text)["a"], ["x y"])
                    continue
                with self.assertRaises(yaml_lite.YamlLiteError) as caught:
                    yaml_lite.loads("ok: 1\n" + text)
                self.assertEqual(caught.exception.line, 2)
                self.assertIn(message, str(caught.exception))


if __name__ == "__main__":
    unittest.main()

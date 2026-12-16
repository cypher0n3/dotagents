#!/usr/bin/env python3
"""Offline tests for agent_front_matter.py."""

from __future__ import annotations

import textwrap
import unittest

from agent_front_matter import SourceError, parse_front_matter, parse_yaml_document


class ParserTest(unittest.TestCase):
    """The front matter parser reads its YAML subset and rejects everything else."""

    def parse(self, front: str) -> dict:
        text = "---\n" + textwrap.dedent(front) + "---\n# T\n"
        return parse_front_matter(text, "test")[0]

    def test_scalars_lists_and_comments(self) -> None:
        data = self.parse(
            """\
            # a comment
            a: plain text, with commas  # trailing comment
            b: "quoted: # not a comment"
            c: 'it''s'
            d: 42
            e: true
            f: [x, "y, z", 'w']
            g:
              - one
              - two
            """
        )
        expected = {
            "a": "plain text, with commas",
            "b": "quoted: # not a comment",
            "c": "it's",
            "d": 42,
            "e": True,
            "f": ["x", "y, z", "w"],
            "g": ["one", "two"],
        }
        self.assertEqual(data, expected)

    def test_backslash_escapes_in_double_quotes(self) -> None:
        # An escaped quote does not close the string, and an escaped backslash
        # before a quote does not escape that quote.
        data = self.parse(
            r"""
            a: ["x\", y", z]
            b: "ends with a backslash\\"  # comment
            """
        )
        self.assertEqual(data, {"a": ['x", y', "z"], "b": "ends with a backslash\\"})

    def test_nested_model_block_at_any_indent(self) -> None:
        for step in ("  ", "    "):
            with self.subTest(indent=len(step)):
                front = (
                    "model:\n"
                    f"{step}claude: opus\n"
                    f"{step}xorc:\n"
                    f"{step * 2}- ollama-local/a:1b\n"
                    f"{step * 2}- ollama-local/b:2b\n"
                    f"{step}tier: strong\n"
                )
                expected = {
                    "claude": "opus",
                    "xorc": ["ollama-local/a:1b", "ollama-local/b:2b"],
                    "tier": "strong",
                }
                self.assertEqual(self.parse(front)["model"], expected)

    def test_list_may_sit_at_its_keys_indent(self) -> None:
        data = self.parse("model:\n  xorc:\n  - a\n  - b\n")
        self.assertEqual(data["model"], {"xorc": ["a", "b"]})

    def test_rejects_unsupported_syntax(self) -> None:
        unsupported = (
            "a: &anchor x\n",
            "a: *alias\n",
            "a: !tag x\n",
            "a: |\n  text\n",
            "a: {b: c}\n",
            "a: 1\na: 2\n",  # duplicate key
            "a: yes\n",  # a YAML 1.1 boolean
            "a:\n",  # no value
            "a:\n\t- x\n",  # tab indentation
        )
        for front in unsupported:
            with self.subTest(front=front), self.assertRaises(SourceError):
                parse_front_matter("---\n" + front + "---\n# T\n", "test")

    def test_list_items_may_be_mappings(self) -> None:
        data = self.parse(
            """\
            sources:
              - name: team
                path: ~/src/team  # comment
                exclude: [scratch]
              - name: vendor
                url: https://example.com/v.git
              - plain
            """
        )
        expected = [
            {"name": "team", "path": "~/src/team", "exclude": ["scratch"]},
            {"name": "vendor", "url": "https://example.com/v.git"},
            "plain",
        ]
        self.assertEqual(data["sources"], expected)

    def test_list_item_mapping_rejects_bad_indentation(self) -> None:
        for front in ("s:\n  - a: 1\n     b: 2\n", "s:\n  - a: 1\n    - b\n", "s:\n  - a: 1\n    a: 2\n"):
            with self.subTest(front=front), self.assertRaises(SourceError):
                self.parse(front)

    def test_whole_document_without_delimiters(self) -> None:
        self.assertEqual(parse_yaml_document("# c\nschema: 1\nsources: []\n", "cfg"), {"schema": 1, "sources": []})
        for text in ("", "# only a comment\n", "- a\n", "  a: 1\n"):
            with self.subTest(text=text), self.assertRaisesRegex(SourceError, "^cfg"):
                parse_yaml_document(text, "cfg")

    def test_requires_front_matter(self) -> None:
        with self.assertRaises(SourceError):
            parse_front_matter("# No front matter\n", "test")


if __name__ == "__main__":
    unittest.main()

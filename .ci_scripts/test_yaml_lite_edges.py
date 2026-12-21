#!/usr/bin/env python3
"""Offline tests for yaml_lite edge cases: encodings, line ends, deletion, newlines, and ambiguous scalars."""

from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from yaml_lite_test_support import yaml_lite


class EncodingTest(unittest.TestCase):
    def test_bom_is_dropped_on_read_and_not_written_back(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp) / "f.yaml"
            path.write_bytes("\ufeffa: 1\n".encode("utf-8"))
            data = yaml_lite.load(path)
            self.assertEqual(data, {"a": 1})
            yaml_lite.dump(data, path)
            self.assertEqual(path.read_bytes(), b"a: 1\n")
        self.assertEqual(yaml_lite.loads("\ufeff# c\nb: x\n"), {"b": "x"})

    def test_crlf_is_read_and_kept(self) -> None:
        text = "# head\r\na: 1  # note\r\nb: |\r\n  x\r\n  y\r\nc:\r\n  - p\r\n"
        data = yaml_lite.loads(text)
        self.assertEqual(data, {"a": 1, "b": "x\ny\n", "c": ["p"]})
        self.assertEqual(yaml_lite.dumps(data), text)
        data["d"] = 2
        self.assertTrue(yaml_lite.dumps(data).endswith("d: 2\r\n"))

    def test_crlf_file_round_trips_through_files(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp) / "f.yaml"
            path.write_bytes(b"a: 1\r\nb: 2\r\n")
            yaml_lite.dump(yaml_lite.load(path), path)
            self.assertEqual(path.read_bytes(), b"a: 1\r\nb: 2\r\n")

    def test_lf_is_the_default(self) -> None:
        self.assertEqual(yaml_lite.dumps({"a": 1}), "a: 1\n")


class DeletionTest(unittest.TestCase):
    SOURCE = "x: 0\n# about a\na: 1  # a note\n# about b\nb: 2\nc: 3  # c note\n"

    def test_del_and_pop_drop_comments(self) -> None:
        data = yaml_lite.loads(self.SOURCE)
        del data["a"]
        self.assertEqual(yaml_lite.dumps(data), "x: 0\n# about b\nb: 2\nc: 3  # c note\n")
        data["a"] = 9
        self.assertEqual(yaml_lite.dumps(data), "x: 0\n# about b\nb: 2\nc: 3  # c note\na: 9\n")
        data = yaml_lite.loads(self.SOURCE)
        self.assertEqual(data.pop("b"), 2)
        self.assertEqual(data.pop("missing", "dflt"), "dflt")
        with self.assertRaises(KeyError):
            data.pop("missing")
        data["b"] = 5
        self.assertEqual(yaml_lite.dumps(data), "x: 0\n# about a\na: 1  # a note\nc: 3  # c note\nb: 5\n")

    def test_popitem_and_clear_drop_comments(self) -> None:
        data = yaml_lite.loads(self.SOURCE)
        self.assertEqual(data.popitem(), ("c", 3))
        data["c"] = 4
        self.assertTrue(yaml_lite.dumps(data).endswith("b: 2\nc: 4\n"))
        data.clear()
        data["a"] = 1
        self.assertEqual(yaml_lite.dumps(data), "a: 1\n")


class TrailingNewlineTest(unittest.TestCase):
    def test_strings_with_trailing_newlines_round_trip(self) -> None:
        for value in ("x\n", "x\n\n", "x\n\n\n", "x\ny\n\n", "\n\n"):
            for data in ({"a": value, "b": 1}, {"a": value}, {"s": [value, "z"]}):
                with self.subTest(value=value, data=data):
                    self.assertEqual(yaml_lite.loads(yaml_lite.dumps(data)), data)

    def test_keep_block_with_following_blank_line(self) -> None:
        data = yaml_lite.loads("a: x\n\n# about b\nb: 1\n")
        data["a"] = "x\n\n"
        self.assertEqual(yaml_lite.loads(yaml_lite.dumps(data)), {"a": "x\n\n", "b": 1})


class SpacingTest(unittest.TestCase):
    def test_space_before_key_colon(self) -> None:
        data = yaml_lite.loads("a : 1\nb  :\n  - x\n")
        self.assertEqual(data, {"a": 1, "b": ["x"]})
        self.assertEqual(yaml_lite.dumps(data), "a : 1\nb  :\n  - x\n")

    def test_tab_before_comment(self) -> None:
        data = yaml_lite.loads("a: b\t# note\nc: d # e\n")
        self.assertEqual(data, {"a": "b", "c": "d"})

    def test_whitespace_only_lines_in_blocks(self) -> None:
        self.assertEqual(yaml_lite.loads("a: |\n  x\n  \n  y\n"), {"a": "x\n\ny\n"})
        self.assertEqual(yaml_lite.loads("a: |\n  x\n \n  y\n"), {"a": "x\n\ny\n"})
        for text in ("a: |\n  x\n     \n  y\n", "a: |\n  x\n \t\n  y\n", "a: |\n     \n  x\n"):
            with self.subTest(text=text):
                with self.assertRaises(yaml_lite.YamlLiteError) as caught:
                    yaml_lite.loads(text)
                self.assertIn("whitespace-only", str(caught.exception))


class SequencePositionTest(unittest.TestCase):
    SOURCE = "s:\n  - k: v\n  - 'quoted'  # q\n  - plain\n"

    def test_entries_align_after_a_mapping_item(self) -> None:
        data = yaml_lite.loads(self.SOURCE)
        self.assertEqual(yaml_lite.dumps(data), self.SOURCE)
        data["s"][2] = "changed"
        self.assertEqual(yaml_lite.dumps(data), "s:\n  - k: v\n  - 'quoted'  # q\n  - changed\n")

    def test_removing_the_mapping_item_drops_stale_styles(self) -> None:
        data = yaml_lite.loads(self.SOURCE)
        del data["s"][0]
        out = yaml_lite.dumps(data)
        self.assertEqual(yaml_lite.loads(out), {"s": ["quoted", "plain"]})
        self.assertNotIn("# q\n  - plain", out.replace("'quoted'  # q", ""))

    def test_repaired_flow_item_keeps_positions(self) -> None:
        data = yaml_lite.loads("s:\n  - {k: v}\n  - 'x'  # c\n")
        self.assertEqual(yaml_lite.dumps(data), "s:\n  - k: v\n  - 'x'  # c\n")


class SpecAlignmentTest(unittest.TestCase):
    def test_spaced_empty_flows_count_as_repairs(self) -> None:
        data = yaml_lite.loads("a: [ ]\nb: { }\nc: []\n")
        self.assertEqual(data, {"a": [], "b": {}, "c": []})
        self.assertEqual(data.yaml_repairs, [1, 2])

    def test_colon_without_space_loads_plain(self) -> None:
        self.assertEqual(yaml_lite.loads("u: https://example.com/a:b\n"), {"u": "https://example.com/a:b"})

    def test_backslash_tab_escape(self) -> None:
        self.assertEqual(yaml_lite.loads('a: "x\\\ty"\n'), {"a": "x\ty"})


class Yaml11NumberTest(unittest.TestCase):
    def test_yaml11_numbers_are_quoted(self) -> None:
        for value in ("1_000", "0b101", "1:30", "190:20:30", "-1:30.5", "1_0.5", "0x_ff", ".5_0"):
            with self.subTest(value=value):
                text = yaml_lite.dumps({"a": value})
                self.assertEqual(text, f"a: '{value}'\n")
                self.assertEqual(yaml_lite.loads(text), {"a": value})

    def test_ordinary_strings_stay_plain(self) -> None:
        for value in ("a:b", "http://x.y/z", "v1_0", "1.2.3", "12:3x"):
            with self.subTest(value=value):
                self.assertEqual(yaml_lite.dumps({"a": value}), f"a: {value}\n")


def seeded_strings(seed: int, count: int) -> list[str]:
    """Return count short strings of YAML-significant characters from a fixed linear congruential sequence."""
    alphabet = " \t\nab:#-\"'|>{}[],&*!%@`?"
    state, values = seed, []
    for _ in range(count):
        state = (state * 6364136223846793005 + 1442695040888963407) % 2**64
        length = (state >> 33) % 11
        value = ""
        for _ in range(length):
            state = (state * 6364136223846793005 + 1442695040888963407) % 2**64
            value += alphabet[(state >> 33) % len(alphabet)]
        values.append(value)
    return values


class LeadingBlankLineTest(unittest.TestCase):
    def test_indented_first_content_line_after_blank_lines_is_double_quoted(self) -> None:
        for value in ("\n b", "\n\n  x\ny", "\n\tz"):
            with self.subTest(value=value):
                text = yaml_lite.dumps({"k": value})
                self.assertTrue(text.startswith('k: "'), text)
                self.assertEqual(yaml_lite.loads(text), {"k": value})

    def test_seeded_strings_round_trip(self) -> None:
        for value in seeded_strings(20261211, 500):
            for doc in ({"k": value}, {"k": [value]}, [{"k": value, "j": 1}]):
                with self.subTest(doc=doc):
                    self.assertEqual(yaml_lite.loads(yaml_lite.dumps(doc)), doc)


class EmptyRootTest(unittest.TestCase):
    def test_empty_roots_round_trip(self) -> None:
        for empty, kind, text in (({}, yaml_lite.CommentedMap, "{}\n"), ([], yaml_lite.CommentedSeq, "[]\n")):
            with self.subTest(text=text):
                self.assertEqual(yaml_lite.dumps(empty), text)
                loaded = yaml_lite.loads(text)
                self.assertIsInstance(loaded, kind)
                self.assertEqual(loaded, empty)
                self.assertEqual(yaml_lite.dumps(loaded), text)

    def test_empty_root_between_comments_loads(self) -> None:
        text = "# head\n{}\n# foot\n"
        loaded = yaml_lite.loads(text)
        self.assertEqual(loaded, {})
        self.assertEqual(yaml_lite.dumps(loaded), text)

    def test_content_after_an_empty_root_is_rejected(self) -> None:
        for text in ("{}\n  a: 1\n", "[]\n- 1\n"):
            with self.subTest(text=text), self.assertRaises(yaml_lite.YamlLiteError):
                yaml_lite.loads(text)


if __name__ == "__main__":
    unittest.main()

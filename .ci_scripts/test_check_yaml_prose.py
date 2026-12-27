"""Tests for check_yaml_prose.py."""
import io
import os
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout

import check_yaml_prose


class CheckLineTests(unittest.TestCase):
    def test_two_sentences_on_one_line_fail(self):
        self.assertTrue(check_yaml_prose.check_line("# One thing. Another thing."))
        self.assertTrue(check_yaml_prose.check_line("  notes: First sentence. Second one."))

    def test_one_sentence_per_line_passes(self):
        self.assertEqual(check_yaml_prose.check_line("      First sentence; with a clause."), [])
        self.assertEqual(check_yaml_prose.check_line("# Checked on grok 2.0.25 at 3.0s."), [])

    def test_long_quoted_string_fails(self):
        line = '  notes: "' + "word " * 30 + '"'
        self.assertTrue(check_yaml_prose.check_line(line))

    def test_short_quoted_string_and_escaped_data_pass(self):
        self.assertEqual(check_yaml_prose.check_line('  title: "{name} - grok"'), [])
        data = '  text: "' + "a\\n\\tb " * 40 + '"'
        self.assertEqual(check_yaml_prose.check_line(data), [])


class MultilineQuoteTests(unittest.TestCase):
    def _problems(self, text):
        return list(check_yaml_prose.check_file(text.splitlines(keepends=True)))

    def test_double_and_single_quoted_strings_across_lines_fail(self):
        for text, line in (('a: "first part\n  second part"\n', 1), ("a: 'first part\n  second part'\n", 1),
                           ('- "first part\n  second part"\n', 1), ('list:\n  - key: "first\n    second"\n', 2)):
            with self.subTest(text=text):
                self.assertEqual(self._problems(text), [(line, check_yaml_prose.MULTILINE_QUOTED)])

    def test_a_quoted_key_with_an_open_quoted_value_fails(self):
        self.assertEqual(self._problems('"key": "first\n  second"\n'), [(1, check_yaml_prose.MULTILINE_QUOTED)])

    def test_closed_quotes_escapes_and_doubled_single_quotes_pass(self):
        for text in ('a: "one \\" two"\n', "a: 'it''s fine'\n", '"key": "value"\n', "a: \"x\" # 'note\n"):
            with self.subTest(text=text):
                self.assertEqual(self._problems(text), [])

    def test_quotes_inside_block_scalars_and_comments_pass(self):
        text = "notes: >-\n  He said \"start\n  and stop.\nnext: |\n  'open\n# a \"comment\nend: 1\n"
        self.assertEqual(self._problems(text), [])

    def test_an_escaped_backslash_closes_the_quote_and_later_quotes_are_checked(self):
        text = 'a: "x\n  y\\\\"\nb: "open\n  close"\n'
        self.assertEqual([n for n, _ in self._problems(text)], [1, 3])

    def test_a_continuation_line_ending_in_the_other_quote_does_not_close(self):
        text = "a: \"first\n  the dogs'\n  bark\"\nb: \"open\n  close\"\n"
        self.assertEqual([n for n, _ in self._problems(text)], [1, 4])

    def test_a_quote_on_a_plain_scalar_continuation_line_passes(self):
        self.assertEqual(self._problems('a: this is plain\n  "continued text\nb: 1\n'), [])

    def test_sibling_keys_of_a_sequence_item_block_are_checked(self):
        text = '- run: |\n    echo\n  name: "open\n    close"\n'
        self.assertEqual(self._problems(text), [(3, check_yaml_prose.MULTILINE_QUOTED)])

    def test_keys_with_colons_or_a_leading_dash_are_checked(self):
        for text in ('a:b: "open\n  c"\n', '-x: "open\n  c"\n'):
            with self.subTest(text=text):
                self.assertEqual(self._problems(text), [(1, check_yaml_prose.MULTILINE_QUOTED)])

    def test_items_after_a_block_in_a_nested_sequence_are_checked(self):
        self.assertEqual(self._problems('- - |\n    x\n  - "o\n    c"\n'), [(3, check_yaml_prose.MULTILINE_QUOTED)])

    def test_a_quote_after_an_anchor_or_tag_is_checked(self):
        for text in ('a: &x "o\n  c"\n', 'a: !!str "o\n  c"\n'):
            with self.subTest(text=text):
                self.assertEqual(self._problems(text), [(1, check_yaml_prose.MULTILINE_QUOTED)])

    def test_lines_after_a_block_scalar_are_checked_again(self):
        text = "notes: |\n  body\nb: \"open\n  close\"\n"
        self.assertEqual(self._problems(text), [(3, check_yaml_prose.MULTILINE_QUOTED)])


class MainTests(unittest.TestCase):
    def _run(self, text):
        with tempfile.NamedTemporaryFile("w", suffix=".yaml", delete=False, encoding="utf-8") as handle:
            handle.write(text)
        self.addCleanup(os.unlink, handle.name)
        out, err = io.StringIO(), io.StringIO()
        with redirect_stdout(out), redirect_stderr(err):
            code = check_yaml_prose.main(["check_yaml_prose.py", handle.name])
        return code, out.getvalue()

    def test_reports_file_and_line(self):
        code, out = self._run("a: 1\n# One. Two.\n")
        self.assertEqual(code, 1)
        self.assertIn(":2: more than one sentence", out)

    def test_clean_file_exits_zero(self):
        code, _ = self._run("notes: >-\n  One sentence.\n  Another sentence.\n")
        self.assertEqual(code, 0)


if __name__ == "__main__":
    unittest.main()

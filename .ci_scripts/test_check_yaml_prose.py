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

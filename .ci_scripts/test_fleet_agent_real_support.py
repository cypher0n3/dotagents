"""Offline checks for the real lifecycle fixture's controls and recorded evidence."""

import tempfile
import unittest
from pathlib import Path

from fleet_agent_real_support import RealRunCase


class RealSupportTests(unittest.TestCase):
    """Read fixture records without starting any dependency."""

    def test_missing_records_have_no_calls_or_deliveries(self):
        with tempfile.TemporaryDirectory() as name:
            case = RealRunCase()
            case.herdr_root = Path(name)
            self.assertEqual(case.calls(), [])
            self.assertEqual(case.starts(), [])
            self.assertEqual(case.sends, [])

    def test_records_distinguish_help_from_actual_starts(self):
        with tempfile.TemporaryDirectory() as name:
            case = RealRunCase()
            case.herdr_root = Path(name)
            (case.herdr_root / 'herdr-calls.jsonl').write_text(
                '["agent", "start", "--help"]\n["agent", "start", "coder"]\n', encoding='utf-8')
            (case.herdr_root / 'stub-input.jsonl').write_text(
                '{"kind":"pi","text":"/quit"}\n', encoding='utf-8')
            self.assertEqual(case.starts(), [['agent', 'start', 'coder']])
            self.assertEqual(case.sends, [{'kind': 'pi', 'text': '/quit'}])

    def test_controls_merge_without_losing_the_ready_screen(self):
        with tempfile.TemporaryDirectory() as name:
            case = RealRunCase()
            case.herdr_root = Path(name)
            case.configure_stub('codex', session='old')
            first = (case.herdr_root / 'codex.json').read_text(encoding='utf-8')
            case.configure_stub('codex', session='new')
            second = (case.herdr_root / 'codex.json').read_text(encoding='utf-8')
            self.assertEqual(first.replace('old', 'new'), second)
            self.assertIn('screen', second)

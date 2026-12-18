"""Documented last-resort sends are joined to retained fleet events, never hidden."""

import tempfile
import unittest
from pathlib import Path
from unittest import mock

from agent_fleet_test_support import lib, make_work_root, NO_XDG_ENV


class ExceptionAuditTests(unittest.TestCase):
    """Only a complete final event documents an exceptional raw send."""

    def test_event_reconciliation_and_retained_rotation(self):
        audit, eventlog = lib('audit'), lib('eventlog')
        with tempfile.TemporaryDirectory() as tmp:
            root = make_work_root(Path(tmp))
            config = lib('workroot').config_for(NO_XDG_ENV, root)
            notes = root / 'agents/coder/notes.md'
            notes.write_text('herdr agent prompt captain hi # herdr_send.py fleet-send-exception: attempt-1\n')
            log = root / 'event_log.yaml'
            self.assertEqual(len(audit.raw_herdr_hits(config, log)['unexplained']), 1)
            record = ('fleet-send-exception: "attempt-1"; target: "captain"; '
                      'wrapper_error: "missing; wrapper"; result: "unknown"')
            eventlog.append(log, record, 1, eventlog.Limits(1))
            self.assertEqual(len(audit.raw_herdr_hits(config, log)['unexplained']), 1)
            eventlog.append(log, record.replace('"unknown"', '"delivered"'), 2, eventlog.Limits(1))
            eventlog.append(log, 'other event', 3, eventlog.Limits(1))
            result = audit.raw_herdr_hits(config, log)
            self.assertEqual(result['unexplained'], [])
            self.assertEqual(result['documented_exceptions'][0]['id'], 'attempt-1')
            notes.write_text('herdr pane run w1:p1 echo hi # fleet-send-exception: attempt-1.other\n')
            self.assertEqual(len(audit.raw_herdr_hits(config, log)['unexplained']), 1)

    def test_incomplete_malformed_and_unknown_records_stay_unexplained(self):
        audit, eventlog = lib('audit'), lib('eventlog')
        with tempfile.TemporaryDirectory() as tmp:
            root = make_work_root(Path(tmp))
            config = lib('workroot').config_for(NO_XDG_ENV, root)
            (root / 'agents/coder/notes.md').write_text(
                'herdr pane send-text w1:p1 hi # fleet-send-exception: a\n')
            log = root / 'events.yaml'
            records = [
                'fleet-send-exception: a; target: captain; wrapper_error: missing; result: delivered',
                r'fleet-send-exception: "\q"; target: "captain"; wrapper_error: "missing"; result: "delivered"',
                'fleet-send-exception: "a"; target: "captain"; wrapper_error: ""; result: "delivered"',
                'fleet-send-exception: "a"; target: "captain"; wrapper_error: "missing"; result: "unknown"',
                'fleet-send-exception: "a"; target: "captain"; result: "delivered"',
                'fleet-send-exception: "a"; target: "captain"; wrapper_error: "missing"; '
                'result: "delivered"; argv: "x"',
            ]
            for record in records:
                with self.subTest(record=record):
                    log.write_text(eventlog.quoted_line(f'2026-01-01T00:00:00Z {record}'))
                    result = audit.raw_herdr_hits(config, log)
                    self.assertEqual(len(result['unexplained']), 1)
                    self.assertEqual(result['documented_exceptions'], [])
            log.write_text('not a YAML list\n')
            self.assertEqual(len(audit.raw_herdr_hits(config, log)['unexplained']), 1)

    def test_failed_event_append_does_not_document_a_call(self):
        audit, eventlog = lib('audit'), lib('eventlog')
        with tempfile.TemporaryDirectory() as tmp:
            root = make_work_root(Path(tmp))
            config = lib('workroot').config_for(NO_XDG_ENV, root)
            (root / 'agents/coder/notes.md').write_text(
                'herdr agent prompt captain hi # fleet-send-exception: a\n')
            log = root / 'events.yaml'
            record = 'fleet-send-exception: "a"; target: "captain"; wrapper_error: "missing"; result: "not-delivered"'
            with mock.patch.object(eventlog, 'atomic_write', side_effect=OSError('disk full')):
                with self.assertRaises(OSError):
                    eventlog.append(log, record, 1, eventlog.Limits())
            self.assertEqual(len(audit.raw_herdr_hits(config, log)['unexplained']), 1)

"""Offline tests for the --since and --until bounds of decision-log list (decision-log.md, list; R-FLEET-121)."""

from datetime import timedelta

from decision_log_test_support import NOW, LogTestCase, cards


class DateFilterTests(LogTestCase):
    """Bounds match each card's latest recorded change, not its evidence time, and combine with other filters."""

    def setUp(self):
        super().setUp()
        self.ok('init')
        self.add('Dispatch choice?', '--key', 'dispatch')

    def letters(self, *args, now=NOW):
        """Return the letters list prints for args."""
        return [card['letter'] for card in self.cards('list', *args, now=now)]

    def test_timestamp_boundaries_are_inclusive_and_default_status_stays_open(self):
        at = cards.timestamp(NOW)
        self.assertEqual(self.letters('--since', at, '--until', at), ['A'])
        self.assertEqual(self.cards('list', '--since', at)[0]['changed_at'], at)
        self.assertEqual(self.letters('--since', cards.timestamp(NOW + timedelta(seconds=1))), [])
        self.assertEqual(self.letters('--until', cards.timestamp(NOW - timedelta(seconds=1))), [])
        self.ok('answer', 'A', '--option', 'A')
        self.assertEqual(self.letters('--since', at), [])
        self.assertEqual(self.letters('--status', 'answered', '--since', at), ['A'])

    def test_plain_dates_cover_the_whole_utc_day(self):
        self.assertEqual(self.letters('--since', '2026-12-11', '--until', '2026-12-11'), ['A'])
        self.assertEqual(self.letters('--since', '2026-12-12'), [])
        self.assertEqual(self.letters('--until', '2026-12-10'), [])
        self.assertEqual(self.letters('--until', '9999-12-31'), ['A'])
        self.assertEqual(self.letters('--until', '0999-12-31'), [])

    def test_duration_means_ago_for_both_bounds(self):
        later = NOW + timedelta(hours=24)
        self.assertEqual(self.letters('--since', '24h', '--until', '24h', now=later), ['A'])
        self.assertEqual(self.letters('--since', '23h', now=later), [])
        self.assertEqual(self.letters('--until', '25h', now=later), [])
        far_future = NOW.replace(year=9999, month=12, day=31)
        self.assertEqual(self.letters('--until', '1d', now=far_future), ['A'])

    def test_every_shared_timestamp_form_is_accepted(self):
        for value in ('2026-12-11 10:00', '2026-12-11T11:00:00+01:00', '2026-12-11t10:00:00.123z'):
            with self.subTest(value=value):
                self.assertEqual(self.letters('--since', value, '--until', value), ['A'])

    def test_revised_answer_and_archive_use_the_revision_recording_time(self):
        first, revised = NOW + timedelta(hours=1), NOW + timedelta(hours=2)
        self.ok('answer', 'A', '--option', 'A', now=first)
        self.ok('answer', 'A', '--revise', '--option', 'B', now=revised)
        self.ok('archive', 'A', now=revised + timedelta(hours=1))
        rows = self.cards('list', '--status', 'answered', '--since', cards.timestamp(revised))
        self.assertEqual([row['letter'] for row in rows], ['A'])
        self.assertEqual(rows[0]['changed_at'], cards.timestamp(revised))
        self.assertEqual(rows[0]['section'], 'answered')
        self.assertEqual(self.letters('--status', 'answered', '--until', cards.timestamp(first)), [])
        self.assertEqual(self.letters('--ruling', '1', '--since', cards.timestamp(revised)), ['A'])

    def test_withdrawn_and_superseded_cards_use_their_closing_time(self):
        self.add('Replace this?')
        self.add('Replacement?')
        closed = NOW + timedelta(hours=2)
        self.ok('close', 'A', '--reason', 'No longer needed', now=closed)
        self.ok('close', 'B', '--reason', 'Replaced', '--superseded-by', 'C', now=closed)
        self.ok('archive', 'A', 'B')
        self.assertEqual(self.letters('--status', 'all', '--since', cards.timestamp(closed),
                                      '--until', cards.timestamp(closed)), ['A', 'B'])
        self.assertEqual(self.letters('--status', 'withdrawn', '--since', cards.timestamp(closed)), ['A'])
        self.assertEqual(self.letters('--status', 'superseded', '--until', cards.timestamp(NOW)), [])

    def test_bounds_combine_with_every_other_filter(self):
        self.ok('answer', 'A', '--option', 'A')
        self.assertEqual(self.letters('--status', 'answered', '--key', 'dispatch', '--search', 'choice',
                                      '--ruling', '1', '--type', 'decision', '--since', '24h', '--until', '0h'), ['A'])
        self.ok('add', 'Question?', '--type', 'question', '--owner', 'research', '--context', 'Check it',
                '--session', 'session-a')
        self.assertEqual(self.letters('--session', 'session-a', '--type', 'question', '--since', '0h'), ['B'])
        self.add('Overdue?', '--deadline', '1h')
        self.assertEqual(self.letters('--overdue', '--since', '24h', now=NOW + timedelta(hours=2)), ['C'])

    def test_bad_values_are_usage_errors_with_accepted_forms(self):
        for switch in ('--since', '--until'):
            for value in ('yesterday', '2026-99-11', '2026-12-11T10:00:00.', '9' * 50 + 'h'):
                with self.subTest(switch=switch, value=value):
                    error = self.arg_fails('list', switch, value, message=switch)
                    self.assertIn('YYYY-MM-DD', error)
                    self.assertIn('24h', error)

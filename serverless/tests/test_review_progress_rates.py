"""Synthetic durable-event timing; never writes to a real review campaign."""
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
import unittest

from serverless.cloud_benchmark.review_progress_rates import (
    calculate_rates, read_campaign_start, read_checkpoint_times, utc_timestamp,
)


class FakeClient:
    def __init__(self, entries):
        self.entries, self.calls = entries, []

    def get_paginator(self, name):
        assert name == 'list_objects_v2'
        return self

    def paginate(self, **kwargs):
        self.calls.append(kwargs)
        # Two pages prove the loader does not stop after its first page.
        items = [row for row in self.entries if row['Key'].startswith(kwargs['Prefix'])]
        yield {'Contents': items[:1]}
        yield {'Contents': items[1:]}


class ProgressRateTests(unittest.TestCase):
    def setUp(self):
        self.start = datetime(2026, 12, 9, tzinfo=timezone.utc)

    def test_rates_use_saved_events_and_full_campaign_wall_clock(self):
        now = self.start + timedelta(hours=30)
        saved = {str(n): self.start + timedelta(hours=offset)
                 for n, offset in enumerate((0, 5, 6, 24, 25, 29, 29.5, 30))}
        rates = calculate_rates(saved, self.start, now)
        self.assertAlmostEqual(8 / 30, rates.all_time)
        self.assertEqual({3600: 2, 21600: 4, 86400: 5}, rates.counts)
        self.assertEqual(2, rates.rolling[3600])
        self.assertAlmostEqual(4 / 6, rates.rolling[21600])
        self.assertAlmostEqual(5 / 24, rates.rolling[86400])

    def test_young_run_uses_full_rolling_windows_and_dispatch_elapsed_all_time(self):
        now = self.start + timedelta(minutes=30)
        rates = calculate_rates({'a': now, 'b': self.start}, self.start, now)
        self.assertEqual(4, rates.all_time)
        self.assertEqual({3600: 2, 21600: 2 / 6, 86400: 2 / 24}, rates.rolling)

    def test_idle_time_decays_rates_without_observation_history(self):
        saved = {'a': self.start + timedelta(hours=1)}
        first = calculate_rates(saved, self.start, self.start + timedelta(hours=1))
        later = calculate_rates(saved, self.start, self.start + timedelta(hours=3))
        self.assertEqual(1, first.all_time)
        self.assertAlmostEqual(1 / 3, later.all_time)
        self.assertEqual(0, later.rolling[3600])

    def test_missing_or_inconsistent_timestamps_withhold_rates(self):
        now = self.start + timedelta(hours=1)
        for stamp in (None, 'bad', now.replace(tzinfo=None), now + timedelta(seconds=1),
                      self.start - timedelta(seconds=1)):
            rates = calculate_rates({'a': stamp}, self.start, now)
            self.assertIsNone(rates.all_time)
            self.assertEqual(1, rates.unknown_timestamps)
            self.assertTrue(all(value is None for value in rates.rolling.values()))

    def test_unknown_start_or_zero_elapsed_is_unavailable_and_empty_run_is_zero(self):
        for started, now in ((None, self.start), (self.start, self.start),
                             (self.start, self.start - timedelta(seconds=1))):
            self.assertIsNone(calculate_rates({}, started, now).all_time)
        self.assertEqual(0, calculate_rates({}, self.start, self.start + timedelta(hours=1)).all_time)

    def test_timezones_are_normalized_and_invalid_windows_rejected(self):
        self.assertEqual(self.start, utc_timestamp('2026-12-08T19:00:00-05:00'))
        for window in (0, -1, float('inf'), float('nan'), True):
            with self.assertRaises(ValueError):
                calculate_rates({}, self.start, self.start, (window,))

    def test_listing_counts_only_canonical_known_checkpoints_once(self):
        entries = [{'Key': 'reviews/x/checkpoints/' + key, 'LastModified': self.start}
                   for key in ('a.json', 'b.json', 'a.json', 'a.json/extra', 'unknown.json')]
        client = FakeClient(entries)
        result = read_checkpoint_times(SimpleNamespace(client=client, prefix='reviews/x/'), ('a', 'b'))
        self.assertEqual({'a': self.start, 'b': self.start}, result.saved_at)
        self.assertEqual(2, result.unexpected)
        self.assertEqual(1, len(client.calls))

    def test_campaign_start_is_first_dispatch_including_failed_attempts(self):
        prefix = 'reviews/x/'
        client = FakeClient([
            {'Key': prefix + 'agent-dispatches/a/reservation.json', 'LastModified': self.start},
            {'Key': prefix + 'agent-dispatches/a/terminal.json', 'LastModified': self.start},
            {'Key': prefix + 'agent-dispatches/b/reservation.json', 'LastModified': self.start + timedelta(hours=2)},
            {'Key': prefix + 'agent-dispatches/unknown/reservation.json', 'LastModified': self.start - timedelta(days=1)},
        ])
        vault = SimpleNamespace(client=client, prefix=prefix)
        self.assertEqual(self.start, read_campaign_start(vault, ('a', 'b')))
        self.assertEqual(1, len(client.calls))
        client.entries[0].pop('LastModified')
        self.assertIsNone(read_campaign_start(vault, ('a', 'b')))


if __name__ == '__main__':
    unittest.main()

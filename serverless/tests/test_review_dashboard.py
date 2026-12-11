"""Operator-facing progress, status priority and terminal behavior."""
from dataclasses import replace
from datetime import datetime, timedelta, timezone
import io
import json
from threading import Event
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from serverless.cloud_benchmark import review_dashboard as dashboard
from serverless.cloud_benchmark.review_progress_health import Health
from serverless.cloud_benchmark.review_progress_rates import CheckpointTimes, calculate_rates
from serverless.cloud_benchmark.review_r2 import Vault, sha
from serverless.tests.test_watch_review import ReadOnlyR2, ScreenModel, Terminal, fixture


class ReviewDashboardTests(unittest.TestCase):
    def setUp(self):
        self.now = datetime.now(timezone.utc)
        self.started = self.now - timedelta(hours=12)
        _, self.index = fixture()
        saved = dict.fromkeys(list(self.index.rows)[:10], self.now - timedelta(minutes=2))
        self.progress = dashboard.Progress(self.index, CheckpointTimes(saved),
                                          calculate_rates(saved, self.started, self.now),
                                          self.started, self.now)
        self.health = Health('running', 'reviewing', 'Reviewing | wave 3', '', self.now,
                             controller_started_at=self.started)

    def test_counts_rates_and_final_row(self):
        rows = dashboard.frame(self.progress, self.health, 110, 30, now=self.now)
        self.assertEqual('RUNNING  Reviewing | wave 3', rows[1])
        self.assertEqual('Judgments/hour   1h 10.0  |  6h 1.7  |  24h 0.4  |  All time 0.8', rows[2])
        self.assertIn('Last judgment saved 2m00s ago', rows)
        for label, count in [('Judgments saved', '10/40'), ('Both orientations', '5/20'),
                             ('Fully judged pairs', '1/4'), ('LayoutGPT bedroom', '10/10'),
                             ('Relationships', '2/8')]:
            self.assertTrue(any(row.startswith(label) and count in row for row in rows), label)
        self.assertTrue(rows[-1].startswith('Room function'))

    def test_each_estimated_finish_uses_its_own_rate_and_the_successful_scan_time(self):
        remaining = len(self.index.rows) - len(self.progress.checkpoints.saved_at)
        def expected(label, rate):
            finish = self.progress.observed + timedelta(hours=remaining / rate)
            return label + '  ' + finish.astimezone().strftime('%Y-%m-%d %H:%M %z')

        all_time_row = expected('Finish (all time)', self.progress.rates.all_time)
        rolling_row = expected('Finish (last 1h)', self.progress.rates.rolling[3600])

        rows = dashboard.frame(self.progress, self.health, 110, 30, now=self.now)
        rate_row = next(i for i, row in enumerate(rows) if row.startswith('Judgments/hour'))
        self.assertEqual([rolling_row, all_time_row], rows[rate_row + 1:rate_row + 3])

        # A failed refresh keeps the last successful snapshot and its ETA, even
        # though the local clock has advanced since that scan.
        failed_rows = dashboard.frame(self.progress, self.health, 110, 30, error=True,
                                       now=self.now + timedelta(hours=8))
        failed_rate_row = next(i for i, row in enumerate(failed_rows)
                               if row.startswith('Judgments/hour'))
        self.assertEqual([rolling_row, all_time_row], failed_rows[failed_rate_row + 1:failed_rate_row + 3])

    def test_estimated_finish_windows_are_independently_unavailable(self):
        rates = self.progress.rates
        hourly_row, all_time_row = dashboard.finish_rows(self.progress)
        self.assertEqual(['Finish (last 1h)  --', 'Finish (all time)  --'], dashboard.finish_rows(None))
        for unavailable in (0, None):
            with self.subTest(rate=unavailable):
                no_hour = replace(rates, rolling={**rates.rolling, 3600: unavailable})
                no_all_time = replace(rates, all_time=unavailable)
                self.assertEqual(['Finish (last 1h)  --', all_time_row],
                                 dashboard.finish_rows(replace(self.progress, rates=no_hour)))
                self.assertEqual([hourly_row, 'Finish (all time)  --'],
                                 dashboard.finish_rows(replace(self.progress, rates=no_all_time)))

    def test_estimated_finish_reports_completed_review(self):
        all_saved = {sid: self.now for sid in self.index.rows}
        self.progress.checkpoints = CheckpointTimes(all_saved)
        rows = dashboard.frame(self.progress, self.health, 110, 30, now=self.now)
        rate_row = next(i for i, row in enumerate(rows) if row.startswith('Judgments/hour'))
        self.assertEqual(1, rows[rate_row + 1:].count('Review complete'))
        self.assertEqual('Review complete', rows[rate_row + 1])

    def test_cloud_read_failure_preserves_status_and_identifies_old_values(self):
        self.health.status, self.health.summary = 'stopped', 'Controller process absent'
        rows = dashboard.frame(self.progress, self.health, 110, 30, error=True,
                               now=self.now + timedelta(hours=1))
        self.assertIn('STOPPED', rows[1])
        self.assertIn('Cloudflare read failed | last update ' + self.now.strftime('%H:%M:%SZ'), rows)
        self.assertIn('1h 10.0', rows[3])
        self.assertIn('10/40', '\n'.join(rows))

    def test_interactive_cloud_stall_does_not_block_local_status_or_quit(self):
        began, release, finished = Event(), Event(), Event()
        def blocked_scan():
            began.set()
            release.wait(5)
            finished.set()
            return self.progress

        stream = Terminal()
        try:
            result = dashboard.watch(blocked_scan, lambda previous: self.health, stream=stream,
                                     size=lambda: (48, 15), key_reader=lambda: began.wait(1))
            self.assertEqual(0, result)
            self.assertFalse(finished.is_set())
            self.assertIn('Reviewing | wave 3', stream.getvalue())
            self.assertIn('Reading Cloudflare...', stream.getvalue())
            self.assertTrue(stream.getvalue().endswith('\x1b[?1049l'))
        finally:
            release.set()
            self.assertTrue(finished.wait(2))

    def test_plain_snapshot_protects_private_service_errors(self):
        stream = io.StringIO()
        def unavailable():
            raise OSError('private-value')
        with patch.object(dashboard, 'retry_read', side_effect=lambda scan: scan()):
            code = dashboard.watch(unavailable, lambda previous: self.health, stream=stream)
        self.assertEqual(1, code)
        output = stream.getvalue()
        for text in ('RUNNING', 'Cloudflare read failed | awaiting data', 'All time --'):
            self.assertIn(text, output)
        self.assertNotIn('private-value', output)
        self.assertNotIn('\x1b', output)

    def test_compact_terminal_preserves_status_and_repaints_without_scrolling(self):
        for width, height in ((100, 30), (48, 10), (28, 8), (12, 3)):
            with self.subTest(width=width, height=height):
                stream = Terminal()
                with dashboard.TerminalScreen(stream) as screen:
                    screen.draw(dashboard.frame(None, self.health, width, height, colored=True))
                    rows = dashboard.frame(self.progress, self.health, width, height, colored=True)
                    screen.draw(rows)
                ScreenModel(width, height).accept(stream.getvalue())
                self.assertIn('RUNNING', rows[1])
                if width >= 28:
                    self.assertIn('All time', '\n'.join(rows))

    def test_live_refresh_caches_index_and_start_but_rereads_checkpoints(self):
        doc, index = fixture()
        client = ReadOnlyR2()
        vault = Vault(client, 'a' * 64, 'owner-123')
        key = vault.prefix + 'watch-index.json'
        raw = json.dumps(doc).encode()
        client.values[key] = raw
        client.values[vault.prefix + 'owner.json'] = b'{"owner":"owner-123"}'
        sid = next(iter(index.rows))
        client.markers[vault.prefix + f'agent-dispatches/{sid}/reservation.json'] = self.started
        scan = dashboard.CloudProgress(SimpleNamespace(owner=vault.owner, protocol_sha256='a' * 64,
                                                       index_key=key, index_sha256=sha(raw)))
        with patch('serverless.cloud_benchmark.research_storage.r2_client',
                   return_value=SimpleNamespace(client=client)):
            self.assertFalse(scan().checkpoints.saved_at)
            client.markers[vault.prefix + f'checkpoints/{sid}.json'] = self.now
            self.assertEqual({sid: self.now}, scan().checkpoints.saved_at)
        self.assertEqual([vault.prefix + 'owner.json', key], client.gets)
        self.assertEqual([vault.prefix + suffix for suffix in ('agent-dispatches/', 'checkpoints/',
                                                                'checkpoints/')], client.listings)

"""Offline local-health checks; never dispatch, signal workers or access R2."""
from datetime import datetime, timedelta, timezone
import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from serverless.cloud_benchmark.review_progress_health import (
    ProcessObservation, STALL_SECONDS, apply_checkpoint_health, probe_process, read_health,
)

PROTOCOL = 'a' * 64
NOW = datetime(2026, 12, 11, 1, 0, tzinfo=timezone.utc)
ALIVE = lambda record: ProcessObservation(True, True)


class ReviewHealthTests(unittest.TestCase):
    def setUp(self):
        # Task-owned temporary data stays in .codex and is removed by tearDown.
        private = Path(__file__).resolve().parents[2] / '.codex'
        private.mkdir(exist_ok=True)
        self.temp = tempfile.TemporaryDirectory(prefix='review-health-test-', dir=private)
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        (self.root / '.codex').mkdir()
        self.state = self.root / '.codex' / 'controller'
        self.state.mkdir()
        self.write('process.json', {'pid': 123, 'processStartTicks': 456,
                   'startedAt': NOW.isoformat(), 'protocolSha256': PROTOCOL})
        self.controller('reviewing', age=100)

    def write(self, name, value, state=None):
        target = (state or self.state) / name
        target.write_text(json.dumps(value), encoding='utf8')
        os.utime(target, (NOW.timestamp() - 100, NOW.timestamp() - 100))
        return target

    def controller(self, phase, age=0):
        target = self.write('controller.json', {'phase': phase, 'protocol': PROTOCOL,
                            'wave': 7, 'updated': (NOW - timedelta(seconds=age)).isoformat()})
        os.utime(target, (NOW.timestamp() - age, NOW.timestamp() - age))

    def read(self, **kwargs):
        return read_health(self.root, PROTOCOL, now=kwargs.pop('now', NOW),
                           process_probe=kwargs.pop('process_probe', ALIVE), **kwargs)

    def test_long_model_turn_and_flat_cpu_are_normal(self):
        self.controller('reviewing', age=29 * 60)
        health = self.read()
        self.assertEqual('running', health.status)
        self.assertIn('30 minutes', health.detail)
        self.assertEqual(29 * 60, health.phase_age_seconds)

    def test_publishing_without_checkpoint_changes_is_normal(self):
        self.controller('publishing_index', age=20 * 60)
        health = self.read()
        self.assertEqual('running', health.status)
        self.assertIn('Saving/publishing', health.detail)

    def test_stall_requires_verified_alive_and_timeout_plus_grace(self):
        self.controller('reviewing', age=STALL_SECONDS + 1)
        health = self.read()
        self.assertEqual('possibly_stalled', health.status)
        self.assertIn('suspicion', health.detail)
        self.assertEqual('unknown', self.read(process_probe=lambda _: ProcessObservation(None)).status)
        self.assertEqual('unknown', self.read(process_probe=lambda _: ProcessObservation(True)).status)

    def test_recent_native_metadata_prevents_false_stall_without_reading_output(self):
        self.controller('reviewing', age=4000)
        transport = self.state / 'collect-0007' / 'transport'
        home = transport / 'private-home'
        home.mkdir(parents=True)
        activity = home / 'state_5.sqlite-wal'
        activity.write_bytes(b'SECRET response contents that are never read')
        os.utime(activity, (NOW.timestamp() - 10, NOW.timestamp() - 10))
        health = self.read()
        self.assertEqual('running', health.status)
        self.assertEqual(10, health.activity_age_seconds)
        self.assertNotIn('SECRET', repr(health))

    def test_gone_or_reused_pid_reports_unknown_cause_not_crash(self):
        health = self.read(process_probe=lambda _: ProcessObservation(False))
        self.assertEqual('stopped', health.status)
        self.assertIn('cause is unknown', health.detail)
        self.assertNotIn('crash', health.summary.casefold())

    def test_hold_only_pauses_at_boundary(self):
        self.write('operator-hold.json', {'stopAfterWave': 7, 'reason': 'PRIVATE operator reason'})
        self.assertEqual('running', self.read().status)
        self.assertIn('Hold queued', self.read().detail)
        self.assertIn('Reviewing | wave 7 | hold queued', self.read().summary)
        self.controller('checkpointed')
        self.assertEqual('paused', self.read(process_probe=lambda _: ProcessObservation(False)).status)
        self.write('operator-hold.json', {'stopAfterWave': 8, 'reason': 'later'})
        self.assertEqual('stopped', self.read(process_probe=lambda _: ProcessObservation(False)).status)

    def test_complete_is_local_completion_and_explicit_error_is_failure(self):
        self.controller('complete')
        health = self.read(process_probe=lambda _: ProcessObservation(False))
        self.assertEqual('complete', health.status)
        self.assertIn('audit still required', health.detail)
        self.controller('error')
        self.assertEqual('failed', self.read().status)

    def test_no_cloud_dependency_and_unreadable_records_do_not_leak(self):
        self.write('operator-hold.json', {'reason': 'PRIVATE', 'stopAfterWave': 'bad'})
        health = self.read()
        self.assertEqual('unknown', health.status)
        self.assertNotIn('PRIVATE', repr(health))
        (self.state / 'operator-hold.json').unlink()
        self.write('controller.json', {'protocol': 'b' * 64, 'phase': 'reviewing'})
        self.assertEqual('unknown', self.read().status)

    def test_cache_avoids_discovery_every_poll_and_reselects_new_controller(self):
        first = self.read()
        with patch('serverless.cloud_benchmark.review_progress_health._select', side_effect=AssertionError('scan')):
            self.assertEqual('running', self.read(previous=first, now=NOW + timedelta(seconds=15)).status)
        second = self.root / '.codex' / 'new-controller'
        second.mkdir()
        self.write('controller.json', {'phase': 'complete', 'protocol': PROTOCOL, 'wave': 9}, state=second)
        self.write('process.json', {'protocolSha256': PROTOCOL, 'startedAt': (NOW + timedelta(seconds=1)).isoformat()}, state=second)
        refreshed = self.read(previous=first, now=NOW + timedelta(seconds=61))
        self.assertEqual('complete', refreshed.status)
        self.assertEqual(second.resolve(), refreshed.state_dir)

    def test_explicit_state_cannot_escape_private_boundary_or_mismatch(self):
        self.assertEqual('unknown', self.read(state_dir=self.root).status)
        self.write('process.json', {'pid': 123, 'protocolSha256': 'b' * 64})
        self.assertEqual('unknown', self.read(state_dir=self.state).status)

    def test_windows_receipt_is_unknown_on_linux_and_other_platforms(self):
        with patch('os.name', 'posix'), patch('sys.platform', 'linux'):
            self.assertIsNone(probe_process({'pid': 123, 'processStartTicks': 456}).alive)
        with patch('os.name', 'posix'), patch('sys.platform', 'darwin'):
            self.assertIsNone(probe_process({'pid': 123}).alive)
        self.assertIsNone(probe_process({'pid': 123, 'hostname': 'definitely-remote-host'}).alive)

    def test_fresh_scan_can_warn_despite_continuing_native_activity(self):
        launched = NOW - timedelta(hours=2)
        self.write('process.json', {'pid': 123, 'processStartTicks': 456,
                   'startedAt': launched.isoformat(), 'protocolSha256': PROTOCOL})
        self.controller('reviewing', age=10)  # Native heartbeat still looks healthy.
        local = self.read()
        self.assertEqual('running', local.status)
        health = apply_checkpoint_health(local, NOW - timedelta(minutes=40),
                                         scan_observed_at=NOW, now=NOW)
        self.assertEqual('possibly_stalled', health.status)
        self.assertIn('no judgments >35m', health.summary)
        self.assertIn('Native activity continues', health.detail)
        self.assertEqual('running', local.status)  # Pure function does not mutate.
        self.assertIs(local, apply_checkpoint_health(local, NOW - timedelta(minutes=2),
                                                    scan_observed_at=NOW, now=NOW))

    def test_cloud_progress_warning_respects_fresh_launch_grace_and_first_judgment(self):
        local = self.read()  # Just launched, despite old campaign/checkpoint.
        self.assertIs(local, apply_checkpoint_health(local, NOW - timedelta(hours=2),
                      scan_observed_at=NOW, campaign_started=NOW - timedelta(hours=3), now=NOW))
        self.write('process.json', {'pid': 123, 'startedAt': (NOW - timedelta(hours=2)).isoformat(),
                                   'protocolSha256': PROTOCOL})
        local = self.read()
        health = apply_checkpoint_health(local, scan_observed_at=NOW,
                                         campaign_started=NOW - timedelta(hours=1), now=NOW)
        self.assertEqual('possibly_stalled', health.status)
        self.assertIs(local, apply_checkpoint_health(local, scan_observed_at=NOW,
                      campaign_started=NOW - timedelta(minutes=10), now=NOW))

    def test_stale_failed_or_future_cloud_scans_cannot_override_local_health(self):
        self.write('process.json', {'pid': 123, 'startedAt': (NOW - timedelta(hours=2)).isoformat(),
                                   'protocolSha256': PROTOCOL})
        local = self.read()
        for scanned in (None, NOW - timedelta(seconds=61), NOW + timedelta(seconds=1)):
            self.assertIs(local, apply_checkpoint_health(local, NOW - timedelta(hours=1),
                                                        scan_observed_at=scanned, now=NOW))
        stopped = self.read(process_probe=lambda _: ProcessObservation(False))
        self.assertIs(stopped, apply_checkpoint_health(stopped, NOW - timedelta(hours=1),
                                                       scan_observed_at=NOW, now=NOW))
        self.assertIs(local, apply_checkpoint_health(local, NOW - timedelta(hours=1),
                      scan_observed_at=NOW + timedelta(seconds=61), now=NOW + timedelta(seconds=61)))
        self.write('process.json', {'pid': 123, 'protocolSha256': PROTOCOL})
        no_launch = self.read()
        self.assertIs(no_launch, apply_checkpoint_health(no_launch, NOW - timedelta(hours=1),
                                                         scan_observed_at=NOW, now=NOW))

    @unittest.skipUnless(os.name == 'nt', 'Native Windows identity test')
    def test_windows_process_creation_identity_and_pid_reuse(self):
        # Query our own creation identity through the same documented native API.
        import ctypes
        from ctypes import wintypes
        kernel = ctypes.WinDLL('kernel32', use_last_error=True)
        kernel.GetCurrentProcess.restype = wintypes.HANDLE
        kernel.GetProcessTimes.argtypes = [wintypes.HANDLE] + [ctypes.POINTER(wintypes.FILETIME)] * 4
        times = [wintypes.FILETIME() for _ in range(4)]
        self.assertTrue(kernel.GetProcessTimes(kernel.GetCurrentProcess(), *(ctypes.byref(t) for t in times)))
        ticks = (times[0].dwHighDateTime << 32) + times[0].dwLowDateTime + 504911232000000000
        self.assertEqual(ProcessObservation(True, True), probe_process({'pid': os.getpid(), 'processStartTicks': ticks}))
        self.assertFalse(probe_process({'pid': os.getpid(), 'processStartTicks': ticks - 1}).alive)


if __name__ == '__main__':
    unittest.main()

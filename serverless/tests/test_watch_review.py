"""Offline R2 marker and terminal-frame checks; no study calls or cloud writes."""
from datetime import datetime, timedelta, timezone
import io
import json
import unittest
from unittest.mock import patch

from serverless.cloud_benchmark.review_r2 import Vault, sha
from serverless.cloud_benchmark.watch_review import (
    ANSI, PROFILES, STRATA, Snapshot, WatchIndex, frame, load_index, read_snapshot, watch,
)


def fixture():
    rows = []
    for group, (baseline, room) in enumerate(STRATA):
        for profile_number, profile in enumerate(PROFILES):
            prefix = f'g{group}p{profile_number}'
            for presentation in (1, 2):
                rows.append({'assignmentId': prefix + str(presentation), 'pairId': 'pair' + str(group),
                             'profile': profile, 'baseline': baseline, 'roomType': room,
                             'pairedWith': prefix + str(3 - presentation), 'presentation': presentation,
                             'reviewerId': f'reviewer-{profile_number * 2 + presentation:02}'})
    document = {'schemaVersion': 1, 'kind': 'soilie-review-watch-index', 'protocolSha256': 'a' * 64,
                'pairCount': 4, 'assignmentCount': 40, 'assignments': rows}
    return document, WatchIndex(document, 'a' * 64)


class ReadOnlyR2:
    def __init__(self):
        self.values, self.markers, self.gets, self.listings = {}, {}, [], []

    def get_object(self, Bucket, Key):
        self.gets.append(Key)
        return {'Body': io.BytesIO(self.values[Key])}

    def get_paginator(self, operation):
        assert operation == 'list_objects_v2'
        return self

    def paginate(self, Bucket, Prefix):
        self.listings.append(Prefix)
        matches = [dict(Key=key, LastModified=modified) for key, modified in self.markers.items() if key.startswith(Prefix)]
        for offset in range(0, len(matches), 2):
            yield {'Contents': matches[offset:offset + 2]}
        if not matches:
            yield {}

    def put_object(self, **kwargs):
        raise AssertionError('Monitor must never write R2')


class Terminal(io.StringIO):
    def isatty(self):
        return True


class ScreenModel:
    """Small ANSI terminal model that rejects wrapping or bottom-row scrolling."""
    def __init__(self, width, height):
        self.width, self.height = width, height
        self.x = self.y = 0
        self.cells = [[' '] * width for _ in range(height)]

    def accept(self, data):
        position = 0
        while position < len(data):
            if data[position] == '\x1b':
                match = ANSI.match(data, position)
                if match is None:
                    raise AssertionError('Unexpected terminal escape')
                command = match.group()
                if command == '\x1b[H':
                    self.x = self.y = 0
                elif command == '\x1b[2J':
                    self.cells = [[' '] * self.width for _ in range(self.height)]
                elif command == '\x1b[2K':
                    self.cells[self.y] = [' '] * self.width
                elif command == '\x1b[J':
                    for row in range(self.y, self.height):
                        start = self.x if row == self.y else 0
                        self.cells[row][start:] = [' '] * (self.width - start)
                position = match.end()
                continue
            char = data[position]
            if char == '\r':
                self.x = 0
            elif char == '\n':
                self.y += 1
                if self.y >= self.height:
                    raise AssertionError('Frame scrolled below terminal')
            else:
                if self.x >= self.width:
                    raise AssertionError('Frame wrapped')
                self.cells[self.y][self.x] = char
                self.x += 1
            position += 1


class WatchReviewTests(unittest.TestCase):
    def test_index_pinned_once_and_refreshes_use_only_three_paginated_listings(self):
        document, index = fixture()
        fake = ReadOnlyR2()
        vault = Vault(fake, 'a' * 64, 'owner-123')
        raw = json.dumps(document).encode()
        key = vault.prefix + 'watch-index.json'
        fake.values[key] = raw
        loaded = load_index(vault, key, sha(raw))
        now = datetime(2026, 12, 8, 20, 0, tzinfo=timezone.utc)
        for assignment in list(index.rows)[:10]:
            fake.markers[vault.prefix + 'checkpoints/' + assignment + '.json'] = now
            fake.markers[vault.prefix + 'agent-dispatches/' + assignment + '/reservation.json'] = now
        pending = list(index.rows)[10]
        fake.markers[vault.prefix + 'agent-dispatches/' + pending + '/reservation.json'] = now - timedelta(seconds=125)
        fake.markers[vault.prefix + 'acquisitions/' + pending + '/' + 'b' * 64 + '.json'] = now
        snapshot = read_snapshot(vault, loaded, now)
        self.assertEqual(10, len(snapshot.checkpoints))
        self.assertEqual({pending}, snapshot.pending)
        self.assertEqual({pending}, snapshot.captures_waiting)
        read_snapshot(vault, loaded, now)
        self.assertEqual([key], fake.gets)
        self.assertEqual(6, len(fake.listings))
        text = '\n'.join(frame(index, snapshot, 110, 30, now=now))
        self.assertIn('1/4', text)
        self.assertIn('5/20', text)
        self.assertIn('reserved 2m05s', text)
        with self.assertRaisesRegex(ValueError, 'checksum'):
            load_index(vault, key, '0' * 64)

    def test_zero_frame_all_groups_dimensions_and_precise_marker_labels(self):
        _, index = fixture()
        text = '\n'.join(frame(index, Snapshot(), 110, 30))
        for label in ('Judgments saved*', 'Both orientations*', 'Fully judged pairs*',
                      'LayoutGPT bedroom', 'LayoutGPT living', 'Infinigen bedroom', 'Infinigen living',
                      'Relationships', 'Orientation', 'Access / circulation', 'Relative size', 'Room function',
                      'Captures waiting 0', 'terminal unscored 0', 'require the final answer audit'):
            self.assertIn(label, text)
        self.assertIn('0/40', text)
        self.assertIn('No study dispatch observed', text)

    def test_narrow_resize_and_multiple_colored_frames_do_not_wrap_or_scroll(self):
        from serverless.cloud_benchmark.watch_review import TerminalScreen
        _, index = fixture()
        for width, height in ((100, 30), (48, 26), (28, 18), (12, 8)):
            stream = Terminal()
            with TerminalScreen(stream) as screen:
                screen.draw(frame(index, Snapshot(), width, height, colored=True))
                done = Snapshot(checkpoints=set(index.rows), observed_at=datetime.now(timezone.utc))
                screen.draw(frame(index, done, width, height, colored=True))
            output = stream.getvalue()
            ScreenModel(width, height).accept(output)
            self.assertEqual(1, output.count('\x1b[?1049h'))
            self.assertEqual(1, output.count('\x1b[?1049l'))
            self.assertTrue(output.endswith('\x1b[0m\x1b[?25h\x1b[?1049l'))
            for row in frame(index, done, width, height, colored=True):
                self.assertLess(len(ANSI.sub('', row)), width)

    def test_transient_read_failure_keeps_last_good_and_ctrl_c_restores_cursor(self):
        _, index = fixture()
        now = datetime.now(timezone.utc)
        good = Snapshot(checkpoints={next(iter(index.rows))}, observed_at=now)
        stream, naps, elapsed = Terminal(), [], [0]

        def pause(seconds):
            naps.append(seconds)
            elapsed[0] += seconds
            if elapsed[0] >= 30:
                raise KeyboardInterrupt

        with patch('serverless.cloud_benchmark.watch_review.read_snapshot', side_effect=[good, TimeoutError('SECRET URL')]):
            result = watch(None, index, stream=stream, size=lambda: (90, 30), sleep=pause, clock=lambda: elapsed[0])
        self.assertIs(result, good)
        self.assertAlmostEqual(30, sum(naps))
        self.assertLessEqual(max(naps), .1)
        self.assertIn('retaining last good', stream.getvalue())
        self.assertNotIn('SECRET', stream.getvalue())
        self.assertTrue(stream.getvalue().endswith('\x1b[0m\x1b[?25h\x1b[?1049l'))

    def test_q_and_raw_etx_quit_promptly_without_extra_r2_polls(self):
        from serverless.cloud_benchmark.watch_review import QuitKeys
        from types import SimpleNamespace
        for character in ('q', 'Q', '\x03'):
            pending = ['\xe0', 'H', character]
            keyboard = SimpleNamespace(kbhit=lambda: bool(pending), getwch=lambda: pending.pop(0))
            with patch.dict('sys.modules', msvcrt=keyboard), patch('os.name', 'nt'):
                self.assertTrue(QuitKeys().requested())
        _, index = fixture()
        stream, elapsed = Terminal(), [0.0]

        def pause(seconds):
            elapsed[0] += seconds

        with patch('serverless.cloud_benchmark.watch_review.read_snapshot', return_value=Snapshot()) as read:
            watch(None, index, stream=stream, size=lambda: (90, 30), sleep=pause,
                  clock=lambda: elapsed[0], key_reader=lambda: elapsed[0] >= .2)
        self.assertEqual(1, read.call_count)
        self.assertLess(elapsed[0], 1)
        self.assertTrue(stream.getvalue().endswith('\x1b[0m\x1b[?25h\x1b[?1049l'))

    def test_non_tty_is_one_plain_snapshot_with_silent_bounded_retry(self):
        _, index = fixture()
        stream, naps = io.StringIO(), []
        with patch('serverless.cloud_benchmark.watch_review.read_snapshot', side_effect=[TimeoutError(), Snapshot()]):
            watch(None, index, stream=stream, size=lambda: (80, 30), sleep=naps.append)
        self.assertEqual([2], naps)
        self.assertNotIn('\x1b', stream.getvalue())
        self.assertEqual(1, stream.getvalue().count('SOILIE REVIEW PROGRESS'))

    def test_marker_failures_unknown_keys_and_nonreciprocal_index_fail_closed(self):
        document, index = fixture()
        fake = ReadOnlyR2()
        vault = Vault(fake, 'a' * 64, 'owner-123')
        key = next(iter(index.rows))
        fake.markers[vault.prefix + 'agent-dispatches/' + key + '/terminal.json'] = None
        fake.markers[vault.prefix + 'checkpoints/not-in-index.json'] = None
        result = read_snapshot(vault, index)
        self.assertEqual({key}, result.failures)
        self.assertEqual(2, result.unexpected)
        self.assertFalse(result.checkpoints)
        document['assignments'][0]['pairedWith'] = 'not-a-partner'
        with self.assertRaisesRegex(ValueError, 'reciprocal'):
            WatchIndex(document, 'a' * 64)


if __name__ == '__main__':
    unittest.main()

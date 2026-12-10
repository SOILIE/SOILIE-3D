import unittest
import json
from pathlib import Path
import tempfile
from unittest.mock import patch
from serverless.cloud_benchmark import watch_render_publication as watch


def status():
    return {'selectionSha256': 'abc', 'rooms': 385, 'pairs': 480,
            'completed': ['one', 'two'], 'coveredPairs': 3,
            'groups': {name: {'done': 1, 'total': 10} for name in watch.GROUPS},
            'phase': 'rendering', 'active': 'two', 'failed': {'three': 'error'},
            'updatedAt': '2026-12-09T00:00:00Z'}


class MonitorTests(unittest.TestCase):
    def test_active_frames_and_color_leave_room_counts_intact(self):
        with tempfile.TemporaryDirectory(dir=watch.ROOT / '.codex') as directory:
            root = Path(directory)
            path = root / 'status.json'
            path.write_text(json.dumps(status()), encoding='utf-8')
            case = root / 'staging' / 'two'
            output = case / 'render' / 'output' / '1'
            output.mkdir(parents=True)
            case_data = {'selection': ['bed', 'chair'],
                         'native': {'stages': {'final': {'objects': ['bed', 'chair', 'window']}}}}
            (case / 'case.json').write_text(json.dumps(case_data))
            for name in ('01_birds_eye_view.png', 'bed-chair-table_0001.png'):
                (output / name).touch()
            current = watch.read_status(path)
            self.assertEqual(current['sourceFrames'], (1, 12))
            rendered = watch.color_bars(watch.render(current))
            self.assertIn('1/12', rendered)
            self.assertIn('2/385', rendered)
            self.assertIn('\x1b[36m', rendered)

    def test_progress_and_groups(self):
        output = watch.render(status())
        self.assertIn('2/385', output)
        self.assertIn('3/480', output)
        self.assertIn('lambda/living_room', output)
        self.assertIn('three: error', output)

    def test_status_snapshot_accepts_windows_bom_after_reading_bytes(self):
        path = Path('status.json')
        value = status()
        value['phase'] = 'verified'
        with patch.object(Path, 'read_bytes', return_value=('\ufeff' + json.dumps(value)).encode('utf-8')):
            self.assertEqual(watch.read_status(path), value)

    def test_confirmed_archives_survive_reverification_without_double_counting(self):
        value = status()
        evidence = {'schemaVersion': 1, 'selectionSha256': 'abc', 'rooms': {
            sid: {'group': 'local/bedroom', 'pairCount': 2,
                  'receiptSha256': 'a' * 64, 'receiptKey': 'receipts/' + 'a' * 64 + '.json'}
            for sid in ('one', 'archived')}}
        display = watch.confirmed_progress(value, evidence)
        self.assertEqual(display['reverifiedRooms'], 2)
        self.assertEqual(len(display['completed']), 3)
        self.assertEqual(display['coveredPairs'], 5)
        self.assertEqual(display['groups']['local/bedroom']['done'], 2)
        self.assertEqual(value, status())
        self.assertIn('Reverified this run: 2 rooms', watch.render(display))
        archived = {'schemaVersion': 1, 'selectionSha256': 'abc', 'displayOnly': True,
                    'rooms': {'previous-run': {'group': 'local/bedroom', 'pairCount': 1,
                                              'sourceSnapshotSha256': 'b' * 64}}}
        again = watch.confirmed_progress(display, archived)
        self.assertEqual(again['reverifiedRooms'], 2)
        self.assertEqual(len(again['completed']), 4)

    def test_confirmed_archives_require_same_selection_and_valid_receipt_refs(self):
        value = status()
        self.assertIs(watch.confirmed_progress(value, {'selectionSha256': 'different'}), value)
        with self.assertRaises(ValueError):
            watch.confirmed_progress(value, {'schemaVersion': 1, 'selectionSha256': 'abc',
                                             'rooms': {'bad': {'receiptSha256': 'wrong'}}})

    def test_invalid_counts_and_duplicate_completions(self):
        value = status()
        value['completed'].append('two')
        with self.assertRaises(ValueError):
            watch.render(value)
        with self.assertRaises(ValueError):
            watch.bar(11, 10)

    def test_once_reads_status_without_writing(self):
        with patch.object(watch, 'read_status', return_value=status()), patch('builtins.print') as output:
            self.assertEqual(watch.main(['--once', '--status', 'custom.json']), 0)
        self.assertIn('2/385', output.call_args.args[0])

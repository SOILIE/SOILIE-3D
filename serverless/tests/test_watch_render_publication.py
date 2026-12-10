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

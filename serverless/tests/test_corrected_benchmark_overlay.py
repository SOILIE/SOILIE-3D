import unittest
from copy import deepcopy
from serverless.cloud_benchmark.handler import corrected_benchmark_manifest


class CorrectedBenchmarkOverlayTests(unittest.TestCase):
    def setUp(self):
        self.base = {'schemaVersion': 1, 'files': [
            {'path': 'data/object_colors.csv', 'sourceKey': 'original', 'sha256': 'a', 'bytes': 3},
            {'path': 'assets/bed.obj', 'sha256': 'b', 'bytes': 9}]}
        paths = ('data/object_colors.csv', 'data/object_colors.npz', 'data/object_colors.receipt.json',
                 'assets/entrance/hotel-corridor-door-wall.glb', 'assets/entrance/interior-door-wall-2-m.glb',
                 'assets/entrance/wooden-interior-door.glb', 'assets/entrance/sources.json')
        self.provenance = {'files': {p: {'sha256': 'new', 'bytes': 17} for p in paths}}

    def test_only_rgb_row_replaced_without_mutating_base(self):
        original = deepcopy(self.base)
        updated = corrected_benchmark_manifest(self.base, self.provenance)
        self.assertEqual(self.base, original)
        self.assertEqual(updated['files'][1], original['files'][1])
        self.assertEqual(updated['files'][0], {'path': 'data/object_colors.csv', 'sourceKey': 'original', 'sha256': 'new', 'bytes': 17})

    def test_missing_door_or_packed_palette_refuses(self):
        for key in self.provenance['files']:
            current = deepcopy(self.provenance)
            del current['files'][key]
            with self.assertRaisesRegex(RuntimeError, 'missing'):
                corrected_benchmark_manifest(self.base, current)

    def test_duplicate_original_rgb_refuses(self):
        self.base['files'].append(self.base['files'][0])
        with self.assertRaisesRegex(RuntimeError, 'exactly one'):
            corrected_benchmark_manifest(self.base, self.provenance)

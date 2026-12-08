"""Independent matrix evidence must not simply echo a packet's arrow."""
from copy import deepcopy
import math
import unittest
from unittest.mock import patch

from serverless.cloud_benchmark.front_infinigen import source_evidence
from serverless.cloud_benchmark.front_infinigen_native import item_digest, BlendObjects


class InfinigenFrontTests(unittest.TestCase):
    def item(self, angle=0, scale=1):
        cosine, sine = math.cos(math.radians(angle)), math.sin(math.radians(angle))
        return {'label': 'bed', 'sourceTags': ['FromGenerator(BedFactory)'],
                'transform': [[scale*cosine, -sine, 0, 31],
                              [scale*sine, cosine, 0, -9],
                              [0, 0, 1, 4], [0, 0, 0, 1]],
                'frontDirection': [-1, 0], 'frontConvention': 'deliberately wrong'}

    def test_saved_matrix_detects_wrong_arrow_without_mutation(self):
        for angle in (0, 30, 90, 180, 270, -45):
            item = self.item(angle, 2.5)
            original = deepcopy(item)
            evidence = source_evidence({'model': 'infinigen_controlled'}, item)
            self.assertAlmostEqual(evidence['vector'][0], math.cos(math.radians(angle)))
            self.assertAlmostEqual(evidence['vector'][1], math.sin(math.radians(angle)))
            self.assertEqual(item, original)
            self.assertFalse(evidence['nativeLandmarksVerified'])

    def test_reflection_and_tilt_are_preserved_and_disclosed(self):
        item = self.item(scale=-2)
        item['transform'][2][0] = 2
        evidence = source_evidence({'model': 'infinigen'}, item)
        self.assertEqual(evidence['vector'], [-1, -0.0])
        self.assertAlmostEqual(evidence['axisTiltDegrees'], 45)

    def test_missing_degenerate_nonfinite_or_projective_transform_has_no_vector(self):
        matrices = [None, [[1, 0]], [[0]*4 for _ in range(4)],
                    self.item()['transform'], self.item()['transform']]
        matrices[-2][0][0] = float('nan')
        matrices[-1][3][0] = 1
        for matrix in matrices:
            item = self.item()
            item['transform'] = matrix
            self.assertIsNone(source_evidence({'model': 'infinigen'}, item)['vector'])

    def test_no_source_or_unmarked_category_does_not_invent_front(self):
        self.assertIsNone(source_evidence({'model': 'soilie'}, self.item())['vector'])
        item = self.item()
        item['label'] = 'coffee_table'
        self.assertIsNone(source_evidence({'model': 'infinigen'}, item)['vector'])

    def test_side_table_factories_disclose_axis_without_asserting_access_face(self):
        for label, factory, path in (
                ('sidetable_desk', 'SidetableDeskFactory', 'assets/shelves/simple_desk.py'),
                ('side_table', 'SideTableFactory', 'assets/tables/dining_table.py')):
            item = self.item(angle=90)
            item.update(label=label, sourceTags=[f'FromGenerator({factory})'])
            original = deepcopy(item)
            evidence = source_evidence({'model': 'infinigen_controlled'}, item)
            self.assertIsNone(evidence['vector'])
            self.assertAlmostEqual(evidence['rendererAxis']['vector'][0], 0)
            self.assertAlmostEqual(evidence['rendererAxis']['vector'][1], 1)
            self.assertEqual(evidence['factorySourcePath'], path)
            self.assertIn('unique accessible face', evidence['landmark'])
            self.assertFalse(evidence['nativeLandmarksVerified'])
            self.assertEqual(item, original)

    def test_nightstand_name_or_unknown_table_factory_does_not_prove_parts(self):
        item = self.item()
        item.update(label='night_stand', sourceTags=['FromGenerator(UnknownFactory)'])
        evidence = source_evidence({'model': 'infinigen'}, item)
        self.assertIsNone(evidence['vector'])
        self.assertEqual(evidence['rendererAxis']['vector'], [1, 0])
        self.assertNotIn('factorySourcePath', evidence)
        self.assertFalse(evidence['nativeLandmarksVerified'])

    def test_unmarked_table_with_invalid_transform_has_no_renderer_axis(self):
        item = self.item()
        item.update(label='side_table', transform=None)
        evidence = source_evidence({'model': 'infinigen'}, item)
        self.assertIsNone(evidence['vector'])
        self.assertIsNone(evidence['rendererAxis']['vector'])

    def test_factory_claims_require_explicit_unique_source_tag(self):
        item = self.item()
        evidence = source_evidence({'model': 'infinigen'}, item)
        self.assertIn('pillows', evidence['landmark'])
        item['sourceTags'] = ['FromGenerator(UnknownFactory)']
        evidence = source_evidence({'model': 'infinigen'}, item)
        self.assertNotIn('factorySourcePath', evidence)
        self.assertIn('No independent', evidence['landmark'])
        item['sourceTags'] = ['FromGenerator(ChairFactory)', 'FromGenerator(BedFactory)']
        self.assertNotIn('factory', source_evidence({'model': 'infinigen'}, item))

    def test_private_native_evidence_requires_exact_frozen_assembly_binding(self):
        item = self.item()
        item.update(id='fixture-bed', corners=[[0, 0, 0]], meshParts=['fixture-root'])
        receipt = {'sceneId': 'fixture-scene', 'objectId': item['id'],
                   'itemDigest': item_digest(item), 'landmarkSummary': 'Native landmark checked.',
                   'limits': 'Synthetic evidence binding test.'}
        with patch('serverless.cloud_benchmark.front_infinigen._native_receipts', return_value=[receipt]):
            scene = {'id': 'fixture-scene', 'model': 'infinigen'}
            self.assertTrue(source_evidence(scene, item)['nativeLandmarksVerified'])
            item['transform'][0][3] += 1
            self.assertFalse(source_evidence(scene, item)['nativeLandmarksVerified'])

    def test_native_pointer_resolution_prefers_exact_block_over_overlapping_range(self):
        reader = object.__new__(BlendObjects)
        reader.blocks = [(b'DATA', 100, 0, 1, b'0123456789'),
                         (b'DATA', 105, 0, 1, b'actual')]
        self.assertEqual(reader.at(105), b'actual')


if __name__ == '__main__':
    unittest.main()

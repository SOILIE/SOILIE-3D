from copy import deepcopy
import io
import unittest
from unittest.mock import patch

from serverless.cloud_benchmark.front_soilie import asset_preview, asset_preview_info, asset_rotation, raw_front_candidates, source_evidence


class SoilieFrontEvidenceTests(unittest.TestCase):
    def setUp(self):
        self.scene = {'model': 'soilie'}
        self.item = {'label': 'bed', 'asset': 'bed_0001.002',
                     'transform': [[0, -2, 0, 5], [2, 0, 0, 7], [0, 0, 2, 0], [0, 0, 0, 1]],
                     'frontDirection': [-1, 0]}

    def test_saved_pose_ignores_annotation_and_preserves_input(self):
        original = deepcopy(self.item)
        evidence = source_evidence(self.scene, self.item)
        self.assertEqual(evidence['vector'], [0, 1])
        self.assertFalse(evidence['semanticFrontVerified'])
        self.assertEqual(self.item, original)

    def test_ordered_corners_are_an_independent_pose_cross_check(self):
        self.item['corners'] = [[5-y, 7+x, z] for x,y,z in
            [(-1,-1,-1),(-1,-1,1),(-1,1,1),(-1,1,-1),(1,-1,-1),(1,-1,1),(1,1,1),(1,1,-1)]]
        self.assertIn('confirmed', source_evidence(self.scene, self.item)['basis'])
        del self.item['transform']
        self.assertEqual(source_evidence(self.scene, self.item)['vector'], [0, 1])
        self.item['transform'] = [[1,0,0,0],[0,1,0,0],[0,0,1,0],[0,0,0,1]]
        self.assertIsNone(source_evidence(self.scene, self.item)['vector'])

    def test_missing_nonfinite_vertical_and_unmarked_pose_fail_closed(self):
        for matrix in (None, [[float('nan')]*4]*4, [[0]*4]*4):
            self.item['transform'] = matrix
            self.assertIsNone(source_evidence(self.scene, self.item)['vector'])
        self.item['label'] = 'coffee table'
        self.assertIsNone(source_evidence(self.scene, self.item)['vector'])
        self.assertIsNone(source_evidence({'model': 'layoutgpt'}, self.item)['vector'])

    def test_exact_asset_instance_mapping_does_not_fuzzily_replace_assets(self):
        row = asset_rotation(self.item)
        self.assertEqual(row['asset'], 'bed_0001.obj')
        self.assertEqual(row['degreesXYZ'], [0,0,0])
        self.item['asset'] = 'bed_00010'
        self.assertIsNone(asset_rotation(self.item))

    def test_preview_uses_verified_native_mesh_and_returns_png_without_files(self):
        from PIL import Image
        mesh = b'v 0 0 0\nv 1 0 0\nv 0 1 0\nv 0 0 1\nf 1 2 3\nf 1 2 4\n'
        info = {'asset':'bed_0001.obj','sha256':'a'*64,'correctionDegreesXYZ':[0,0,0]}
        with patch('serverless.cloud_benchmark.front_soilie._native_asset', return_value=(mesh,info)):
            raw = asset_preview(self.item)
            image = Image.open(io.BytesIO(raw))
            self.assertEqual(image.format,'PNG')
            self.assertEqual(image.size,(1000,560))
        with patch('serverless.cloud_benchmark.front_soilie._native_asset', return_value=None):
            self.assertIsNone(asset_preview(self.item))
        with patch('serverless.cloud_benchmark.front_soilie._native_asset', side_effect=ValueError('hash mismatch')):
            self.assertIsNone(asset_preview_info(self.item))
            with self.assertRaisesRegex(ValueError, 'hash mismatch'):
                asset_preview(self.item)

    def test_importer_bake_candidates_keep_ambiguous_orders_visible(self):
        zero = raw_front_candidates([0,0,0])
        self.assertEqual(len(zero),1)
        self.assertAlmostEqual(zero[0]['vector'][0],-1)
        # A correction about Y interacts with the importer's 180-degree Z turn.
        candidates = raw_front_candidates([0,90,0])
        self.assertEqual(len(candidates),2)
        self.assertAlmostEqual(candidates[0]['vector'][2],-1)
        self.assertAlmostEqual(candidates[1]['vector'][2],1)

    def test_native_nightstand_has_renderer_axis_but_no_access_face(self):
        self.item.update(label='night_stand', asset='night_stand_0004')
        info = {'asset':'night_stand_0004.obj',
                'sha256':'7ce376009583803a91554993841e5b7dbb4b08a7a39dfaf85f1ba701623cd370',
                'correctionDegreesXYZ':[0,0,0]}
        original = deepcopy(self.item)
        with patch('serverless.cloud_benchmark.front_soilie.asset_preview_info', return_value=info):
            evidence = source_evidence(self.scene, self.item)
        self.assertIsNone(evidence['vector'])
        self.assertTrue(evidence['noFunctionalFrontVerified'])
        self.assertFalse(evidence['semanticFrontVerified'])
        self.assertEqual(evidence['rendererAxis']['vector'], [0,1])
        self.assertEqual(evidence['nativeAssetPreview'], info)
        self.assertEqual(self.item, original)
        # A filename/category match cannot transfer the native observation to
        # changed geometry or another import correction.
        for field, value in [('sha256','other'),('correctionDegreesXYZ',[0,0,90]),
                             ('asset','night_stand_0005.obj')]:
            changed = dict(info, **{field:value})
            with patch('serverless.cloud_benchmark.front_soilie.asset_preview_info', return_value=changed):
                self.assertNotIn('noFunctionalFrontVerified', source_evidence(self.scene,self.item))

    def test_nightstand_pose_remains_available_without_native_bytes(self):
        self.item.update(label='night_stand', asset='night_stand_0004')
        with patch('serverless.cloud_benchmark.front_soilie.asset_preview_info', return_value=None):
            evidence = source_evidence(self.scene,self.item)
            self.assertIsNone(evidence['vector'])
            self.assertEqual(evidence['rendererAxis']['vector'],[0,1])
            self.assertEqual(evidence['rendererAxis']['basis'],
                             'Saved transform applied to corrected local +X')
            self.assertNotIn('noFunctionalFrontVerified',evidence)
            self.assertIsNone(evidence['nativeAssetPreview'])
            self.item['corners'] = [[x,y,z] for x,y,z in
                [(-1,-1,-1),(-1,-1,1),(-1,1,1),(-1,1,-1),(1,-1,-1),(1,-1,1),(1,1,1),(1,1,-1)]]
            evidence = source_evidence(self.scene,self.item)
            self.assertIsNone(evidence['rendererAxis']['vector'])
            self.assertIn('disagree',evidence['rendererAxis']['basis'])


if __name__ == '__main__':
    unittest.main()

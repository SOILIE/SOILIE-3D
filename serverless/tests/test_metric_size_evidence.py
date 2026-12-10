"""Metric size facts retain the established ratios and bind pixel scales."""
from copy import deepcopy
import math
from pathlib import Path
import tempfile
import unittest

from serverless.benchmark.functional_evidence import metric_size_evidence
from serverless.benchmark.geometry import box_corners
from serverless.benchmark.numbered_evidence import inventory, ordered_objects
from serverless.cloud_benchmark.full_review import metric_scale_evidence
from serverless.cloud_benchmark.full_review import prepare
from serverless.cloud_benchmark.staged_pilot import STRATA, digest, load_frozen, write_new
from serverless.study.structured_rubric import checklist_keys, validate_observations
from serverless.tests.test_structured_pilot import scene


class MetricSizeEvidenceTests(unittest.TestCase):
    def binding(self, source, *, scale=.01):
        return {'sceneSha256': digest(source), 'metresPerPixel': scale,
                'sourceRoomId': source['provenance']['sourceRoomId'],
                'metadataSha256': 'a' * 64}

    def test_native_metric_volumes_and_unchanged_pair_ratios(self):
        source = scene()
        source['units'] = 'm'
        evidence = metric_size_evidence(source)
        legacy = inventory(source)
        self.assertEqual({'objects', 'volumeRatios', 'boxVolumesM3', 'boxDimensionsM'}, set(evidence))
        self.assertEqual(legacy['objects'], evidence['objects'])
        self.assertEqual(legacy['volumeRatios'], evidence['volumeRatios'])
        expected = {str(index): float(f'{box.volume:.6g}')
                    for index, (_, box) in enumerate(ordered_objects(source), 1)}
        self.assertEqual(expected, evidence['boxVolumesM3'])
        dimensions = {item['label']: evidence['boxDimensionsM'][str(index)]
                      for index, (item, _) in enumerate(ordered_objects(source), 1)}
        self.assertEqual({'horizontalLong': 2.0, 'horizontalShort': 1.0, 'height': .6}, dimensions['bed'])
        self.assertEqual({'horizontalLong': .5, 'horizontalShort': .5, 'height': 1.0}, dimensions['chair'])
        self.assertEqual({'horizontalLong': 1.0, 'horizontalShort': .8, 'height': .8}, dimensions['desk'])

    def test_pixel_scale_cubes_for_box_volumes_without_changing_ratios(self):
        source = scene()
        source.update(units='px', provenance={'sourceRoomId': 'room-17'})
        binding = self.binding(source, scale=.02)
        validated = metric_scale_evidence([source], {'fixture': binding})
        evidence = metric_size_evidence(source, validated['fixture'])
        legacy = inventory(source)
        self.assertEqual(legacy['volumeRatios'], evidence['volumeRatios'])
        expected = {str(index): float(f'{box.volume * .02 ** 3:.6g}')
                    for index, (_, box) in enumerate(ordered_objects(source), 1)}
        self.assertEqual(expected, evidence['boxVolumesM3'])
        self.assertEqual({'objects', 'volumeRatios', 'boxVolumesM3', 'boxDimensionsM'}, set(evidence))
        metric_scene = deepcopy(source); metric_scene['units'] = 'm'
        metric_dimensions = metric_size_evidence(metric_scene)['boxDimensionsM']
        for key, dimensions in metric_dimensions.items():
            self.assertEqual({name: float(f'{value * .02:.6g}') for name, value in dimensions.items()},
                             evidence['boxDimensionsM'][key])

    def test_only_pixel_scenes_need_scale_bindings_and_exact_scene_set_is_required(self):
        metric_scene = scene()
        metric_scene['units'] = 'm'
        self.assertEqual({}, metric_scale_evidence([metric_scene], None))
        pixels = deepcopy(metric_scene)
        pixels.update(id='px-scene', units='px', provenance={'sourceRoomId': 'src'})
        binding = self.binding(pixels)
        self.assertEqual({'px-scene': binding}, metric_scale_evidence([metric_scene, pixels], {'px-scene': binding}))
        for mapping in (None, {}, {'missing-scene': binding}, {'px-scene': binding, 'extra': binding}):
            with self.subTest(mapping=mapping), self.assertRaises(ValueError):
                metric_scale_evidence([pixels], mapping)

    def test_wrong_hash_source_id_units_and_numeric_scales_fail_closed(self):
        source = scene()
        source.update(units='px', provenance={'sourceRoomId': 'src'})
        valid = self.binding(source)
        cases = []
        altered = dict(valid, sceneSha256='0' * 64); cases.append(altered)
        altered = dict(valid, sourceRoomId='other'); cases.append(altered)
        altered = dict(valid, metadataSha256='not-a-sha'); cases.append(altered)
        altered = dict(valid, extra='field'); cases.append(altered)
        for binding in cases:
            with self.subTest(binding=binding), self.assertRaises(ValueError):
                metric_scale_evidence([source], {'fixture': binding})
        for bad_scale in (True, 0, -1, float('nan'), float('inf'), '0.01'):
            binding = dict(valid, metresPerPixel=bad_scale)
            with self.subTest(scale=bad_scale), self.assertRaises(ValueError):
                metric_scale_evidence([source], {'fixture': binding})
        for units in ('cm', None):
            invalid = dict(source, units=units)
            with self.subTest(units=units), self.assertRaises(ValueError):
                metric_scale_evidence([invalid], {})
        with self.assertRaises(ValueError):
            metric_size_evidence(dict(source, units='m'), valid)

    def test_identical_pixel_diagrams_keep_scene_specific_scale_volumes_in_prepared_cases(self):
        first = scene()
        first.update(id='pixel-a', units='px', provenance={'sourceRoomId': 'source-a'})
        second = deepcopy(first)
        second.update(id='pixel-b', provenance={'sourceRoomId': 'source-b'})
        from serverless.benchmark.stimuli import diagram
        self.assertEqual(diagram(first), diagram(second))
        scales = {'pixel-a': self.binding(first, scale=.01),
                  'pixel-b': self.binding(second, scale=.02)}

        scratch = Path(__file__).parents[2] / '.codex/tests'
        scratch.mkdir(parents=True, exist_ok=True)
        with tempfile.TemporaryDirectory(dir=scratch) as temp:
            root = Path(temp)
            source = root / 'source'
            write_new(source / 'preflight.json', {'passed': True})
            write_new(source / 'source-scenes.json', {'scenes': [first, second]})
            for name, baseline in (('set-a', 'layoutgpt'), ('set-b', 'infinigen_controlled')):
                cases = [{'id': room, 'title': room, 'balanceStratum': room,
                          'comparisonCondition': baseline}
                         for room in ('bedroom', 'living_room')]
                pairs = [{'caseId': row['id'], 'soilieScene': first['id'], 'baselineScene': second['id'],
                          'soilieDigest': digest(first), 'baselineDigest': digest(second)} for row in cases]
                write_new(source / name / 'protocol.json', {'cases': cases, 'stimulusEvidence': pairs})
            target = root / 'prepared'
            prepare(source, target, expected_counts=dict.fromkeys(STRATA, 1), metric_scales=scales)
            protocol = load_frozen(target)
            self.assertEqual(1, len(protocol['sourceImages']))
            self.assertNotIn('referenceCatalog', protocol)
            self.assertNotIn('referenceCatalogSha256', protocol)
            self.assertEqual(digest(protocol['metricScaleEvidence']), protocol['metricScaleEvidenceSha256'])
            for assignment in (row for row in protocol['assignments'] if row['profile'] == 'proportions'):
                for side in ('left', 'right'):
                    role = 'soilie' if assignment[side + 'Condition'] == 'soilie' else 'baseline'
                    scene_id = protocol['sceneProvenance'][assignment['pairId'] + ':' + role]['sceneId']
                    source_scene = first if scene_id == first['id'] else second
                    scale = scales[scene_id]['metresPerPixel']
                    expected = {str(index): float(f'{box.volume * scale ** 3:.6g}')
                                for index, (_, box) in enumerate(ordered_objects(source_scene), 1)}
                    self.assertEqual(expected, assignment['evidence'][side]['boxVolumesM3'])
                    self.assertEqual({'objects', 'volumeRatios', 'boxVolumesM3', 'boxDimensionsM'},
                                     set(assignment['evidence'][side]))
                    required = [entry for entry in assignment['evidence']['requiredObservations']
                                if entry['side'] == side]
                    ids = [obj['id'] for obj in assignment['evidence'][side]['objects']]
                    expected_ids = [[key] for key in ids] + [[a, b] for i, a in enumerate(ids) for b in ids[i + 1:]]
                    self.assertEqual(expected_ids, [entry['objects'] for entry in required])

    def test_rotated_tilted_box_dimensions_are_orientation_invariant_projection_and_world_height(self):
        source = scene()
        source['units'] = 'm'
        target = next(row for row in source['objects'] if row['label'] == 'bed')
        tilt, yaw = math.radians(30), math.radians(37)
        c_tilt, s_tilt, c_yaw, s_yaw = math.cos(tilt), math.sin(tilt), math.cos(yaw), math.sin(yaw)
        points = box_corners([0, 0, 0], [4, 2, 1])
        target['corners'] = []
        for x, y, z in points:
            tilted_y, world_z = y * c_tilt - z * s_tilt, y * s_tilt + z * c_tilt
            target['corners'].append([x * c_yaw - tilted_y * s_yaw,
                                      x * s_yaw + tilted_y * c_yaw, world_z])
        evidence = metric_size_evidence(source)
        index = next(i for i, (item, _) in enumerate(ordered_objects(source), 1) if item['label'] == 'bed')
        bed = evidence['boxDimensionsM'][str(index)]
        self.assertAlmostEqual(4, bed['horizontalLong'], places=5)
        self.assertAlmostEqual(2 * c_tilt + s_tilt, bed['horizontalShort'], places=5)
        self.assertAlmostEqual(2 * s_tilt + c_tilt, bed['height'], places=5)

    def test_uniform_global_scale_changes_absolute_values_but_not_relative_ratios(self):
        original = scene()
        original['units'] = 'm'
        enlarged = deepcopy(original)
        for item in enlarged['objects']:
            item['corners'] = [[coordinate * 2 for coordinate in point] for point in item['corners']]
        first, second = metric_size_evidence(original), metric_size_evidence(enlarged)
        self.assertEqual(first['volumeRatios'], second['volumeRatios'])
        for key, dimensions in first['boxDimensionsM'].items():
            self.assertEqual({name: float(f'{value * 2:.6g}') for name, value in dimensions.items()},
                             second['boxDimensionsM'][key])
            self.assertEqual(float(f'{first["boxVolumesM3"][key] * 8:.6g}'), second['boxVolumesM3'][key])

    def test_absolute_plus_relative_checklist_and_legacy_pairs_only_validation(self):
        source = scene()
        source['units'] = 'm'
        size = metric_size_evidence(source)
        both = {'left': deepcopy(size), 'right': deepcopy(size)}
        keys = checklist_keys(both, 'proportions')
        ids = [item['id'] for item in size['objects']]
        expected = ([('left', (key,)) for key in ids] + [('right', (key,)) for key in ids]
                    + [('left', (a, b)) for i, a in enumerate(ids) for b in ids[i + 1:]]
                    + [('right', (a, b)) for i, a in enumerate(ids) for b in ids[i + 1:]])
        self.assertEqual(expected, keys)
        answer = {'observations': [{'side': side, 'objects': list(group), 'severity': 'none', 'evidence': 'Measured.'}
                                   for side, group in keys]}
        validate_observations(answer, both, 'proportions')
        incomplete = deepcopy(answer); incomplete['observations'].pop(0)
        with self.assertRaises(ValueError): validate_observations(incomplete, both, 'proportions')
        duplicate = deepcopy(answer); duplicate['observations'].append(deepcopy(answer['observations'][0]))
        with self.assertRaises(ValueError): validate_observations(duplicate, both, 'proportions')
        not_applicable = deepcopy(answer); not_applicable['observations'][0]['severity'] = 'not_applicable'
        with self.assertRaises(ValueError): validate_observations(not_applicable, both, 'proportions')
        left_only = {'left': deepcopy(size), 'right': deepcopy(size)}
        del left_only['right']['boxDimensionsM']
        with self.assertRaises(ValueError): checklist_keys(left_only, 'proportions')
        left_only = {'left': deepcopy(size), 'right': deepcopy(size)}
        del left_only['left']['boxDimensionsM']; del left_only['right']['boxDimensionsM']
        legacy = checklist_keys(left_only, 'proportions')
        self.assertEqual(6, len(legacy))
        self.assertTrue(all(len(group) == 2 for _, group in legacy))
        bad_ids = deepcopy(both); bad_ids['left']['objects'][1]['id'] = bad_ids['left']['objects'][0]['id']
        with self.assertRaises(ValueError): checklist_keys(bad_ids, 'proportions')


if __name__ == '__main__':
    unittest.main()

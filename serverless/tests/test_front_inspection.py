"""Independent regression checks on source pose versus the actual archived SVG lines."""

import copy
import math
import unittest
import xml.etree.ElementTree as ET

from serverless.benchmark.functional_evidence import task_evidence
from serverless.benchmark.geometry import box_corners
from serverless.benchmark.import_layoutgpt import normalize
from serverless.benchmark.stimuli import diagram
from serverless.benchmark.review_annotations import LEGACY_PRESENTATION_VERSION, PRESENTATION_VERSION
from serverless.cloud_benchmark.front_inspection import inspect_scene


class FrontInspectionTests(unittest.TestCase):
    def setUp(self):
        # An oblique chair heading catches swapped axes and sign errors in all three views.
        a = math.radians(31)
        x, y = math.cos(a), math.sin(a)
        chair = {'id': 'chair1', 'label': 'chair', 'kind': 'furniture',
                 'frontDirection': [x, y], 'frontConvention': 'Infinigen canonical Subpart.Front local +X axis',
                 'transform': [[x, -y, 0, 1], [y, x, 0, 2], [0, 0, 1, .5], [0, 0, 0, 1]],
                 'corners': box_corners([1, 2, .5], [.5, .7, 1], 31)}
        table = {'id': 'table1', 'label': 'table', 'corners': box_corners([2, 1, .5], [1, 1, 1], 0)}
        self.scene = {'model': 'infinigen_controlled', 'id': 'test-room',
                      'room': {'floorZ': 0, 'polygon': [[0, 0], [0, 4], [4, 4], [4, 0]]},
                      'objects': [table, chair]}
        self.svg = diagram(self.scene, numbered=True, clear_fronts=True,
                           annotation_version=LEGACY_PRESENTATION_VERSION).encode()

    def test_source_pose_and_numbering_across_all_views(self):
        # Ignore a corrupt stored front annotation when checking the already frozen drawing.
        scene = copy.deepcopy(self.scene)
        scene['objects'][1]['frontDirection'] = [-1, 0]
        chair, table = inspect_scene(scene, self.svg)['objects']
        self.assertEqual((chair['number'], chair['sourceId'], chair['status']), ('1', 'chair1', 'pose agrees'))
        self.assertEqual(set(chair['checks']), {'plan', 'oblique', 'birdseye'})
        self.assertEqual(table['status'], 'unmarked')

    def test_reverse_shift_and_remove_an_arrow(self):
        for defect in ('reverse', 'shift', 'remove'):
            with self.subTest(defect=defect):
                root = ET.fromstring(self.svg)
                layer = root.find(".//*[@data-front-layer='oblique']")
                arrow = layer.find("./*[@data-front-object='1']")
                if defect == 'remove':
                    layer.remove(arrow)
                elif defect == 'shift':
                    for field in ('x1', 'x2'):
                        arrow.set(field, str(float(arrow.get(field)) + 10))
                else:
                    for axis in 'xy':
                        a, b = (arrow.get(axis + i) for i in '12')
                        arrow.set(axis + '1', b)
                        arrow.set(axis + '2', a)
                chair = inspect_scene(self.scene, ET.tostring(root))['objects'][0]
                self.assertEqual(chair['status'], 'missing arrow' if defect == 'remove' else 'drawing differs')

    def test_object_key_substitution_rejected(self):
        with self.assertRaisesRegex(ValueError, 'object keys'):
            inspect_scene(self.scene, self.svg.replace(b'1. chair', b'1. bed'))

    def test_nightstand_yaw_is_operator_evidence_only(self):
        box = dict(left=4, top=4, depth=1, length=2, width=2, height=2, orientation=-91)
        scene = normalize({'prompt': 'max length 10px, max width 8px',
                           'object_list': [['nightstand', box], ['table', dict(box, left=8)]]},
                          'bedroom', 0, 'fixture')
        svg = diagram(scene, numbered=True, clear_fronts=True, annotation_version=LEGACY_PRESENTATION_VERSION)
        stand, table = inspect_scene(scene, svg)['objects']
        self.assertEqual(stand['status'], 'unmarked')
        self.assertIsNone(stand['planVector'])
        self.assertIsNone(stand['meaning'])
        x, y = stand['rendererAxis']['vector']
        self.assertAlmostEqual(x, math.sin(math.radians(-91)))
        self.assertAlmostEqual(y, math.cos(math.radians(-91)))
        self.assertNotIn('rendererAxis', table)
        current = diagram(scene, numbered=True, clear_fronts=True, annotation_version=PRESENTATION_VERSION)
        stand, table = inspect_scene(scene, current)['objects']
        self.assertEqual(stand['status'], 'pose agrees')
        self.assertNotIn('directionKind', stand)
        self.assertEqual(set(stand['checks']), {'plan', 'oblique1', 'oblique2'})
        self.assertEqual(table['status'], 'unmarked')
        evidence = task_evidence(scene, 'orientation')
        self.assertIsNone(evidence['objects'][0]['front'])
        self.assertEqual(evidence['spatialFacts']['fronts'], [])

    def test_soilie_nightstand_compares_saved_headings_with_each_bed(self):
        scene = dict(self.scene, model='soilie', objects=[])
        for i, (label, yaw) in enumerate([('bed', 0), ('bed', 90), ('night_stand', 180)]):
            angle = math.radians(yaw)
            scene['objects'].append({
                'label': label, 'id': str(i), 'corners': box_corners([1+i, 1, .5], [.6, .8, 1], yaw),
                'frontConvention': 'SOILIE-3D asset-corrected local +X',
                'frontDirection': [math.cos(angle), math.sin(angle)]})
        svg = diagram(scene, numbered=True, clear_fronts=True, annotation_version=LEGACY_PRESENTATION_VERSION)
        stand = inspect_scene(scene, svg)['objects'][2]
        self.assertEqual(stand['status'], 'unmarked')
        deltas = {d['bedNumber']: d['degrees'] for d in stand['bedHeadingDifferences']}
        self.assertAlmostEqual(deltas['1'], 180)
        self.assertAlmostEqual(deltas['2'], 90)

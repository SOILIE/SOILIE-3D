"""Independent regression checks on source pose versus the actual archived SVG lines."""

import copy
import math
import unittest
import xml.etree.ElementTree as ET

from serverless.benchmark.geometry import box_corners
from serverless.benchmark.stimuli import diagram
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
        self.svg = diagram(self.scene, numbered=True, clear_fronts=True).encode()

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

"""Placement scoring is independent of a drawer, access face, or generator."""
from copy import deepcopy
import math
import unittest
import xml.etree.ElementTree as ET
from unittest.mock import patch

from serverless.benchmark.functional_evidence import task_evidence
from serverless.benchmark.geometry import box_corners
from serverless.benchmark.import_layoutgpt import normalize
from serverless.benchmark.numbered_evidence import inventory
from serverless.benchmark.review_annotations import LEGACY_PRESENTATION_VERSION, PREVIOUS_PRESENTATION_VERSION
from serverless.benchmark.stimuli import diagram
from serverless.cloud_benchmark.front_inspection import inspect_scene
from serverless.study import functional_rubric_v3 as v3, functional_rubric_v5 as v5


def scenes():
    box = dict(left=4, top=4, depth=1, length=2, width=2, height=2, orientation=-91)
    yield normalize({'prompt': 'max length 10px, max width 8px',
                     'object_list': [['nightstand', box], ['table', dict(box, left=8)]]},
                    'bedroom', 0, 'fixture')
    angle = math.radians(31)
    x, y = math.cos(angle), math.sin(angle)
    for model, convention in [('soilie', 'SOILIE-3D asset-corrected local +X'),
                              ('infinigen_controlled', 'Infinigen canonical Subpart.Front local +X axis')]:
        yield {'model': model, 'id': 'fixture-' + model,
               'room': {'floorZ': 0, 'polygon': [[0, 0], [0, 4], [4, 4], [4, 0]]},
               'objects': [{'id': 'stand', 'label': 'night_stand', 'frontDirection': [x, y],
                            'frontConvention': convention,
                            'transform': [[x, -y, 0, 1], [y, x, 0, 2], [0, 0, 1, .5], [0, 0, 0, 1]],
                            'corners': box_corners([1, 2, .5], [.5, .7, 1], 31)},
                           {'id': 'table', 'label': 'side_table',
                            'corners': box_corners([2, 1, .5], [1, 1, 1])}]}


class NightstandReviewTests(unittest.TestCase):
    def test_five_dimensions_keep_objectives_and_historical_prompts(self):
        self.assertEqual(v3.PROFILES, v5.PROFILES)
        self.assertEqual(len(v5.PROFILES), 5)
        self.assertIn('nightstands need front access', v3.prompt('access'))
        self.assertNotIn('nightstands need front access', v5.prompt('access'))
        self.assertIn('independently of drawer presence', v5.prompt('orientation'))
        self.assertNotIn('purple', v5.COMMON)
        self.assertNotIn('dashed', v5.COMMON)
        self.assertIn('Green arrows', v5.COMMON)
        self.assertIn('unmarked side table', v5.prompt('orientation'))
        self.assertIn('does not establish a required access face', v5.prompt('access'))
        self.assertEqual(v3.DIMENSIONS['proportions'], v5.DIMENSIONS['proportions'])
        self.assertEqual(v3.DIMENSIONS['relationships'], v5.DIMENSIONS['relationships'])
        self.assertEqual(v3.DIMENSIONS['room_function'], v5.DIMENSIONS['room_function'])
        self.assertNotIn('multi-manufacturer', v5.prompt('proportions'))

    def test_full_delivered_prompts_have_only_final_three_camera_names(self):
        self.assertEqual(v5.STIMULUS_VERSION, 'numbered-opposite-obliques-v1')
        for profile in v5.PROFILES:
            text = v5.prompt(profile) + v5.EVIDENCE_INSTRUCTION
            self.assertNotIn('bird', text.lower())
            for title in ('Plan View', 'Oblique View 1', 'Oblique View 2'):
                self.assertIn(title, text)
            self.assertIn('180 degrees apart', text)
            self.assertIn('same elevation', text)
            self.assertIn('shared zoom', text)
        # A later accidental inheritance must fail before a packet is built.
        with patch.object(v5, 'CHECKLIST', v5.CHECKLIST + ' Inspect bird’s-eye view.'):
            with self.assertRaisesRegex(ValueError, 'camera policy'):
                v5.prompt('orientation')

    def test_historical_v5_evidence_preserves_placement_without_access_front(self):
        for scene in scenes():
            with self.subTest(model=scene['model']):
                original = deepcopy(scene)
                legacy = inventory(scene)
                self.assertEqual(legacy, inventory(scene, annotation_version=LEGACY_PRESENTATION_VERSION))
                current = task_evidence(scene, 'orientation', annotation_version=PREVIOUS_PRESENTATION_VERSION)
                stand = current['objects'][0]
                self.assertEqual(stand['category'], 'nightstand')
                self.assertIsNone(stand['front'])
                self.assertIn('placement heading', stand['direction'])
                self.assertEqual(stand['directionKind'], 'placement_heading')
                self.assertNotIn('direction', legacy['objects'][0])
                self.assertIsNone(current['objects'][1]['direction'])
                self.assertEqual(current['spatialFacts']['fronts'], [])
                self.assertEqual(scene, original)
        with self.assertRaisesRegex(ValueError, 'Unknown annotation version'):
            inventory(next(scenes()), annotation_version='unknown')

    def test_source_heading_checked_in_all_three_cameras_for_every_generator(self):
        for scene in scenes():
            with self.subTest(model=scene['model']):
                sheet = diagram(scene, numbered=True, clear_fronts=True, annotation_version=PREVIOUS_PRESENTATION_VERSION)
                root = ET.fromstring(sheet)
                arrows = [node for node in root.iter() if node.get('data-front-object') == '1']
                self.assertEqual(len(arrows), 3)
                self.assertTrue(all(node.get('class') == 'front' for node in arrows))
                self.assertTrue(all(node.get('data-direction-kind') == 'placement-heading' for node in arrows))
                self.assertNotIn('purple', sheet)
                self.assertNotIn('stroke-dasharray', sheet)
                stand, table = inspect_scene(scene, sheet)['objects']
                self.assertEqual(stand['status'], 'pose agrees')
                self.assertEqual(stand['directionKind'], 'placement_heading')
                self.assertEqual(set(stand['checks']), {'plan', 'oblique1', 'oblique2'})
                first, opposite = stand['checks']['oblique1'], stand['checks']['oblique2']
                self.assertEqual(first['viewLabel'], 'Oblique View 1')
                self.assertEqual(opposite['viewLabel'], 'Oblique View 2')
                self.assertEqual(first['scalePixelsPerUnit'], opposite['scalePixelsPerUnit'])
                for a, b in zip(first['sourceVector'], opposite['sourceVector']):
                    self.assertAlmostEqual(a, -b)
                for check in stand['checks'].values():
                    self.assertLess(check['angleDegrees'], .1)
                    self.assertLess(check['originPixels'], .05)
                    self.assertIsNotNone(check['sourceVector'])
                    self.assertIsNotNone(check['sheetVector'])
                self.assertEqual(table['status'], 'unmarked')
                # The check reads independent source pose, never trusts its
                # saved frontDirection merely because the rendered arrow did.
                altered = deepcopy(scene)
                altered['objects'][0]['frontDirection'] = [0, -1]
                self.assertEqual(inspect_scene(altered, sheet)['objects'][0]['status'], 'pose agrees')
                for view in ('plan', 'oblique1', 'oblique2'):
                    reversed_root = ET.fromstring(sheet)
                    arrow = reversed_root.find(".//*[@data-front-layer='" + view + "']/*[@data-front-object='1']")
                    for axis in 'xy':
                        first, last = arrow.get(axis + '1'), arrow.get(axis + '2')
                        arrow.set(axis + '1', last)
                        arrow.set(axis + '2', first)
                    checked = inspect_scene(scene, ET.tostring(reversed_root))['objects'][0]
                    self.assertEqual(checked['status'], 'drawing differs')
                    self.assertGreater(checked['checks'][view]['angleDegrees'], 179)
                    root = ET.fromstring(sheet)
                    layer = root.find(".//*[@data-front-layer='" + view + "']")
                    layer.remove(layer.find("./*[@data-front-object='1']"))
                    checked = inspect_scene(scene, ET.tostring(root))['objects'][0]
                    self.assertEqual(checked['status'], 'missing arrow')
                    self.assertIsNone(checked['checks'][view]['sheetVector'])

    def test_opposite_cameras_use_common_limiting_zoom_for_asymmetric_height(self):
        scene = next(scenes())
        # A tall object at one corner gives the two azimuths different fitted
        # extents. Matching source origins now requires the shared limiting zoom.
        scene['objects'][1]['corners'] = box_corners([.4, .4, 4], [.5, .5, 8])
        sheet = diagram(scene, numbered=True, clear_fronts=True, annotation_version=PREVIOUS_PRESENTATION_VERSION)
        stand = inspect_scene(scene, sheet)['objects'][0]
        self.assertEqual(stand['status'], 'pose agrees')
        first, second = stand['checks']['oblique1'], stand['checks']['oblique2']
        self.assertEqual(first['scalePixelsPerUnit'], second['scalePixelsPerUnit'])
        root = ET.fromstring(sheet)
        root.find(".//*[@data-front-layer='oblique2']").set('data-front-layer', 'birdseye')
        with self.assertRaisesRegex(ValueError, 'drawing view'):
            inspect_scene(scene, ET.tostring(root))


if __name__ == '__main__':
    unittest.main()

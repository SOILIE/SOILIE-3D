from copy import deepcopy
import hashlib
import json
import math
import unittest
import xml.etree.ElementTree as ET

from serverless.benchmark.geometry import box_corners
from serverless.benchmark.import_layoutgpt import normalize
from serverless.benchmark.review_annotations import (
    ALIASES, LAYOUTGPT_FRONT, LEGACY_LAYOUTGPT_FRONT, functional_front,
    annotation_direction, annotation_meaning, LEGACY_PRESENTATION_VERSION,
    FRONT_LEGEND, NIGHTSTAND_HEADING_MEANING, ORDERED_REVIEW_VIEWS, PRESENTATION_VERSION,
    PREVIOUS_PRESENTATION_VERSION, layoutgpt_front, presentation_label,
)
from serverless.cloud_benchmark.audit_full_diagrams import audit_diagram
from serverless.benchmark.stimuli import diagram
from serverless.benchmark.numbered_evidence import inventory
from serverless.benchmark.functional_evidence import spatial_facts, task_evidence
from serverless.tests.test_benchmark_import import LayoutImportTests
from serverless.study.export_pilot import matching_description


class AnnotationTests(unittest.TestCase):
    def nightstand_scene(self, model='soilie', angle=30):
        theta = math.radians(angle)
        direction = [math.cos(theta), math.sin(theta)]
        convention = {'soilie': 'SOILIE-3D asset-corrected local +X',
                      'layoutgpt': LAYOUTGPT_FRONT,
                      'infinigen_controlled': 'Infinigen canonical Subpart.Front local +X axis'}[model]
        scene = {'id': 'heading-fixture', 'model': model, 'roomType': 'bedroom', 'units': 'm',
                 'room': {'polygon': [[0, 0], [8, 0], [8, 8], [0, 8]], 'floorZ': 0}, 'objects': []}
        for index, (label, center) in enumerate((('night_stand', [2, 2, .5]),
                                                 ('nightstand', [6, 5, .5]),
                                                 ('corner_side_table', [4, 6, .5]))):
            # Square envelopes intentionally reveal no preferred direction.
            scene['objects'].append({'id': str(index), 'label': label,
                'corners': box_corners(center, [1, 1, 1], 17),
                'frontDirection': direction, 'frontConvention': convention,
                'transform': [[direction[0], -direction[1], 0, center[0]],
                              [direction[1], direction[0], 0, center[1]],
                              [0, 0, 1, center[2]], [0, 0, 0, 1]]})
        return scene

    def test_nightstand_fronts_use_common_semantics_without_mutating_geometry(self):
        for model in ('soilie', 'layoutgpt', 'infinigen_controlled'):
            scene = self.nightstand_scene(model)
            original = deepcopy(scene)
            for item in scene['objects'][:2]:
                self.assertEqual(item['frontDirection'], functional_front(scene, item))
                self.assertEqual(item['frontDirection'], annotation_direction(scene, item))
                self.assertEqual('toward the accessible face', annotation_meaning(item))
                self.assertEqual(NIGHTSTAND_HEADING_MEANING,
                                 annotation_meaning(item, annotation_version=PREVIOUS_PRESENTATION_VERSION))
                self.assertIsNone(functional_front(scene, item, annotation_version=PREVIOUS_PRESENTATION_VERSION))
                self.assertIsNone(annotation_direction(scene, item, annotation_version=LEGACY_PRESENTATION_VERSION))
            self.assertIsNone(annotation_direction(scene, scene['objects'][2]))
            self.assertEqual(original, scene)

    def test_all_nightstand_instances_visible_in_all_views_and_numbering_modes(self):
        projections = {'plan': lambda x, y: (x, -y),
                       'oblique1': lambda x, y: ((x-y)*.70710678, (x+y)*.35355339),
                       'oblique2': lambda x, y: ((y-x)*.70710678, -(x+y)*.35355339)}
        for model in ('soilie', 'layoutgpt', 'infinigen_controlled'):
            for angle in (0, 30, 90, 180, 270, -45):
                for numbered in (False, True):
                    with self.subTest(model=model, angle=angle, numbered=numbered):
                        scene = self.nightstand_scene(model, angle)
                        svg = diagram(scene, numbered=numbered, annotation_version=PRESENTATION_VERSION)
                        root = ET.fromstring(svg)
                        self.assertEqual(PRESENTATION_VERSION, root.get('data-annotation-version'))
                        layers = [n for n in root if n.get('data-front-layer')]
                        self.assertEqual(3, len(layers))
                        for layer in layers:
                            arrows = [n for n in layer if n.get('data-front-object')]
                            self.assertEqual(2, len(arrows))
                            self.assertEqual(2, len({n.get('data-front-object') for n in arrows}))
                            projected = projections[layer.get('data-front-layer')](*scene['objects'][0]['frontDirection'])
                            expected_length = math.hypot(*projected)
                            for arrow in arrows:
                                self.assertNotIn('data-direction-kind', arrow.attrib)
                                self.assertEqual('front', arrow.get('class'))
                                delta = [float(arrow.get(axis+'2'))-float(arrow.get(axis+'1')) for axis in ('x', 'y')]
                                self.assertAlmostEqual(38, math.hypot(*delta), delta=.015)
                                for actual, expected in zip(delta, projected):
                                    self.assertAlmostEqual(actual/38, expected/expected_length, delta=.0003)
                        if numbered:
                            self.assertEqual(6, audit_diagram(scene, svg, annotation_version=PRESENTATION_VERSION))
                        self.assertIn(FRONT_LEGEND, svg)
                        self.assertNotIn('placement-heading', svg)
                        self.assertNotIn('heading-arrow', svg)
                        self.assertNotIn('stroke-dasharray', svg)

    def test_legacy_layoutgpt_nightstand_headings_get_exact_source_axis_adapter(self):
        for angle in (0, 30, 90, 180, 270, -45):
            layout = LayoutImportTests().layout(angle)
            layout['object_list'][0][0] = 'nightstand'
            scene = normalize(layout, 'bedroom', 0, 'fixture')
            item = scene['objects'][0]
            expected = layoutgpt_front(angle)
            self.assertEqual(expected, annotation_direction(scene, item))
            theta = math.radians(angle)
            item.update(frontDirection=[math.cos(theta), -math.sin(theta)], frontConvention=LEGACY_LAYOUTGPT_FRONT)
            self.assertEqual(expected, annotation_direction(scene, item))

    def test_nightstand_missing_unknown_zero_or_inconsistent_heading_fails_closed(self):
        for model in ('soilie', 'layoutgpt', 'infinigen_controlled'):
            for broken in ({'frontDirection': None}, {'frontDirection': [0, 0]},
                           {'frontConvention': 'guessed from longest box edge'}):
                scene = self.nightstand_scene(model)
                scene['objects'][0].update(broken)
                with self.assertRaises(ValueError):
                    diagram(scene, annotation_version=PRESENTATION_VERSION)
        for transform in (None, [], [[1]], [[1, 0, 0, 0], [0, 1, 0, 0], [0, 0, 1, 0], [0, 0, 0, 1]]):
            scene = self.nightstand_scene('infinigen_controlled')
            scene['objects'][0]['transform'] = transform
            with self.assertRaises(ValueError):
                diagram(scene, annotation_version=PRESENTATION_VERSION)

    def test_default_and_explicit_legacy_preserve_original_cameras_and_no_heading(self):
        for numbered in (False, True):
            scene = self.nightstand_scene()
            legacy = diagram(scene, numbered=numbered, clear_fronts=True, annotation_version=LEGACY_PRESENTATION_VERSION)
            self.assertNotIn('placement-heading', legacy)
            if numbered:
                self.assertEqual(0, audit_diagram(scene, legacy))
            scene['objects'] = scene['objects'][2:]
            self.assertEqual(diagram(scene, numbered=numbered),
                             diagram(scene, numbered=numbered, annotation_version=LEGACY_PRESENTATION_VERSION))
            self.assertIn('3D bird’s-eye view', legacy)
            self.assertNotIn('Oblique View 2', legacy)
        with self.assertRaises(ValueError):
            diagram(scene, annotation_version='unknown-policy')

    def test_diagram_audit_rejects_missing_mislabeled_and_reversed_heading(self):
        scene = self.nightstand_scene()
        svg = diagram(scene, numbered=True, annotation_version=PRESENTATION_VERSION)
        for corruption in ('remove', 'meaning', 'reverse'):
            root = ET.fromstring(svg)
            layer = next(n for n in root if n.get('data-front-layer') == 'oblique1')
            arrow = next(n for n in layer if n.get('data-front-object'))
            if corruption == 'remove':
                layer.remove(arrow)
            elif corruption == 'meaning':
                arrow.set('data-direction-kind', 'placement-heading')
            else:
                for axis in ('x', 'y'):
                    arrow.set(axis+'2', str(2*float(arrow.get(axis+'1'))-float(arrow.get(axis+'2'))))
            with self.assertRaises(ValueError):
                audit_diagram(scene, ET.tostring(root), annotation_version=PRESENTATION_VERSION)

    def test_nightstands_share_exact_solid_green_arrow_and_audit_rejects_style_overrides(self):
        scene = self.nightstand_scene()
        scene['objects'][2]['label'] = 'bed'
        svg = diagram(scene, numbered=True, annotation_version=PRESENTATION_VERSION)
        root = ET.fromstring(svg)
        arrows = [n for n in root.iter() if n.get('class') == 'front']
        self.assertEqual(9, len(arrows))
        for arrow in arrows:
            self.assertEqual({'class', 'data-front-object', 'x1', 'y1', 'x2', 'y2'}, set(arrow.attrib))
        styles = [n.text for n in root.iter() if n.tag.endswith('style')]
        self.assertEqual(1, len(styles))
        self.assertIn('.front{stroke:#087f8c;stroke-width:2.4;marker-end:url(#front-arrow)}', styles[0])
        overrides = ({'stroke': '#7c3aed'}, {'stroke-dasharray': '5 3'},
                     {'marker-end': 'url(#heading-arrow)'}, {'style': 'stroke:red'},
                     {'opacity': '0'})
        for override in overrides:
            changed = ET.fromstring(svg)
            arrow = next(n for n in changed.iter() if n.get('data-front-object'))
            arrow.attrib.update(override)
            with self.assertRaises(ValueError):
                audit_diagram(scene, ET.tostring(changed), annotation_version=PRESENTATION_VERSION)
        for css in ('.front{stroke:red}', '[data-direction-kind]{stroke-dasharray:5 3}',
                    '[data-direction-kind]{marker-end:url(#heading-arrow)}'):
            changed = ET.fromstring(svg)
            ET.SubElement(changed, '{http://www.w3.org/2000/svg}style').text = css
            with self.assertRaises(ValueError):
                audit_diagram(scene, ET.tostring(changed), annotation_version=PRESENTATION_VERSION)

    def test_text_labels_and_leaders_overlay_all_boxes_before_heading_layer(self):
        root = ET.fromstring(diagram(self.nightstand_scene(), numbered=False, annotation_version=PRESENTATION_VERSION))
        children = list(root)
        start = 0
        for end, node in enumerate(children):
            if not node.get('data-front-layer'):
                continue
            panel = children[start:end]
            polygons = [i for i, n in enumerate(panel) if n.tag.endswith('polygon')]
            labels = [i for i, n in enumerate(panel) if n.tag.endswith('text') and n.get('text-anchor') == 'middle']
            leaders = [i for i, n in enumerate(panel) if n.tag.endswith('line') and n.get('stroke') == '#6b7d8c']
            self.assertEqual(3, len(labels))
            self.assertTrue(leaders)
            self.assertLess(max(polygons), min(labels + leaders))
            start = end + 1

    def test_opposite_obliques_keep_world_up_and_one_common_limiting_scale(self):
        scene = self.nightstand_scene()
        # Unequal heights and off-centre placement make independent fits differ.
        scene['objects'][0]['corners'] = box_corners([1, 1, 2], [1, 1, 4])
        scene['objects'][1]['corners'] = box_corners([6, 5, .3], [1, 1, .6])
        original = deepcopy(scene)
        root = ET.fromstring(diagram(scene, numbered=True, annotation_version=PRESENTATION_VERSION))
        self.assertEqual(scene, original)
        titles = [n.text for n in root if n.get('class') == 'title'][:3]
        self.assertEqual([label for _, label in ORDERED_REVIEW_VIEWS], titles)
        self.assertEqual([key for key, _ in ORDERED_REVIEW_VIEWS],
                         [n.get('data-front-layer') for n in root if n.get('data-front-layer')])
        self.assertNotIn('bird', ET.tostring(root, encoding='unicode'))
        self.assertEqual(1, sum(n.text == FRONT_LEGEND for n in root))
        projectors = (lambda p: ((p[0]-p[1])*.70710678, (p[0]+p[1])*.35355339-p[2]*.8660254),
                      lambda p: ((p[1]-p[0])*.70710678, -(p[0]+p[1])*.35355339-p[2]*.8660254))
        points = [[x, y, 0] for x, y in scene['room']['polygon']]
        points += [p for item in scene['objects'] for p in item['corners']]
        bounds = []
        for project in projectors:
            xs, ys = zip(*map(project, points))
            bounds.append((min(xs), min(ys), max(xs)-min(xs), max(ys)-min(ys)))
            # Up remains up in both projections; a reflected whole screen fails.
            self.assertAlmostEqual(-.8660254, project([1, 2, 1])[1]-project([1, 2, 0])[1])
        fits = [min(610/w, 235/h) for _, _, w, h in bounds]
        self.assertNotAlmostEqual(fits[0], fits[1])
        common = min(fits)
        floors = [n for n in root if n.tag.endswith('polygon')]
        for polygon, project, (low_x, low_y, width, height), top in zip(floors[1:], projectors, bounds, (354, 674)):
            actual = [tuple(map(float, point.split(','))) for point in polygon.get('points').split()]
            for (x, y), point in zip(actual, ([x, y, 0] for x, y in scene['room']['polygon'])):
                px, py = project(point)
                self.assertAlmostEqual((720-width*common)/2+(px-low_x)*common, x, delta=.006)
                self.assertAlmostEqual(top+26+(235-height*common)/2+(py-low_y)*common, y, delta=.006)

    def test_current_cameras_and_generic_legend_apply_without_nightstands(self):
        scene = self.nightstand_scene()
        scene['objects'][0]['label'] = 'bed'
        scene['objects'][1]['label'] = 'desk'
        root = ET.fromstring(diagram(scene, numbered=True, annotation_version=PRESENTATION_VERSION))
        self.assertEqual(PRESENTATION_VERSION, root.get('data-annotation-version'))
        self.assertEqual(['plan', 'oblique1', 'oblique2'], [n.get('data-front-layer') for n in root if n.get('data-front-layer')])
        self.assertEqual(6, audit_diagram(scene, ET.tostring(root), annotation_version=PRESENTATION_VERSION))
        self.assertIn(FRONT_LEGEND, ET.tostring(root, encoding='unicode'))
        for changed_label in ('camera', 'legend'):
            changed = deepcopy(root)
            if changed_label == 'camera':
                next(n for n in changed if n.text == 'Oblique View 2').text = '3D bird’s-eye view'
            else:
                next(n for n in changed if n.text == FRONT_LEGEND).text = 'Special nightstand headings'
            with self.assertRaises(ValueError):
                audit_diagram(scene, ET.tostring(changed), annotation_version=PRESENTATION_VERSION)

    def test_explicit_previous_version_reproduces_original_svg_and_evidence_bytes(self):
        # Captured before introducing uniform fronts. Do not regenerate these
        # from current output: they protect already released v4 artifacts.
        scene = self.nightstand_scene()
        expected = {False: '5bcd5cf19cb1adf15769ebbc433545b07b11fc88b42b15c0728ecc0634fb842a',
                    True: '7975218c60e9d48c411ddeedc5d2f6196c0f1d8a25fb292bac9f661c2390cd91'}
        for numbered, checksum in expected.items():
            svg = diagram(scene, numbered=numbered, annotation_version=PREVIOUS_PRESENTATION_VERSION)
            self.assertEqual(checksum, hashlib.sha256(svg.encode()).hexdigest())
        previous = inventory(scene, annotation_version=PREVIOUS_PRESENTATION_VERSION)
        self.assertEqual('232c089024507dbf44df3fedc12fb17e6812883de2f12c8ed1fb37862cfc1242',
                         hashlib.sha256(json.dumps(previous, sort_keys=True).encode()).hexdigest())
        for version in (None, LEGACY_PRESENTATION_VERSION, PREVIOUS_PRESENTATION_VERSION):
            facts = spatial_facts(scene, annotation_version=version)
            self.assertEqual('ebb54727cc419a3882389c3d864fd8d17e9798234efba1ae9a80ab1d150257b2',
                             hashlib.sha256(json.dumps(facts, sort_keys=True).encode()).hexdigest())

    def test_current_inventory_and_front_geometry_treat_nightstands_like_storage(self):
        for model in ('soilie', 'layoutgpt', 'infinigen_controlled'):
            scene = self.nightstand_scene(model)
            scene['objects'][2]['label'] = 'storage'
            original = deepcopy(scene)
            current = task_evidence(scene, 'access', annotation_version=PRESENTATION_VERSION)
            self.assertEqual(3, len(current['spatialFacts']['fronts']))
            for obj in current['objects']:
                self.assertEqual('toward the accessible face', obj['front'])
                self.assertEqual(obj['front'], obj['direction'])
                self.assertEqual('functional_front', obj['directionKind'])
            legacy = task_evidence(scene, 'access', annotation_version=PREVIOUS_PRESENTATION_VERSION)
            self.assertEqual(1, len(legacy['spatialFacts']['fronts']))
            self.assertEqual(scene, original)

    def test_nightstand_front_geometry_uses_declared_axis_for_neighbors(self):
        scene = self.nightstand_scene(angle=0)
        stand, neighbor = scene['objects'][:2]
        scene['objects'] = [stand, neighbor]
        stand['corners'] = box_corners([2, 2, .5], [1, 1, 1])
        neighbor.update(label='side_table', corners=box_corners([4, 2, .5], [1, 1, 1]))
        facts = spatial_facts(scene, annotation_version=PRESENTATION_VERSION)
        self.assertEqual('1', facts['fronts'][0]['object'])
        self.assertEqual('2', facts['fronts'][0]['neighborsAcrossFront'][0]['object'])
        self.assertEqual(1, facts['fronts'][0]['neighborsAcrossFront'][0]['signedGapInObjectDepths'])
        stand['frontDirection'] = [-1, 0]
        self.assertEqual([], spatial_facts(scene, annotation_version=PRESENTATION_VERSION)['fronts'][0]['neighborsAcrossFront'])

    def test_frozen_matching_thresholds_survive_presentation_only_rebuild(self):
        protocol = {'sampling': {'sourceSampling': [
            {'minimumSemanticSimilarity': 1/3, 'maximumFurnitureDensityDifference': 1},
            {'minimumSemanticSimilarity': 1/3, 'maximumFurnitureDensityDifference': 1}]}}
        description = matching_description(protocol)
        self.assertIn('33.3%', description)
        self.assertIn('at most 1;', description)
        self.assertNotIn('40.0%', description)

    def test_layoutgpt_front_is_source_positive_z_not_box_positive_x(self):
        for angle, expected in ((0, [0, 1]), (90, [1, 0]), (180, [0, -1]), (270, [-1, 0])):
            with self.subTest(angle=angle):
                for actual, target in zip(layoutgpt_front(angle), expected):
                    self.assertAlmostEqual(actual, target)
                scene = normalize(LayoutImportTests().layout(angle), 'bedroom', 0, 'fixture')
                self.assertEqual(scene['objects'][0]['frontConvention'], LAYOUTGPT_FRONT)
                self.assertEqual(functional_front(scene, scene['objects'][0]), layoutgpt_front(angle))

    def test_legacy_heading_conversion_matches_new_import_without_mutation(self):
        for angle in (0, 30, 90, 180, 270, -45):
            theta = math.radians(angle)
            item = {'id': 'bed', 'label': 'double_bed', 'frontDirection': [math.cos(theta), -math.sin(theta)],
                    'frontConvention': LEGACY_LAYOUTGPT_FRONT, 'corners': [[1, 2, 3]]}
            original = deepcopy(item)
            self.assertEqual(functional_front({'model': 'layoutgpt'}, item), layoutgpt_front(angle))
            self.assertEqual(item, original)

    def test_all_sources_show_the_same_functional_front_and_geometry(self):
        scene = normalize(LayoutImportTests().layout(30), 'bedroom', 0, 'fixture')
        expected = diagram(scene)
        for model, convention in (('soilie', 'SOILIE-3D asset-corrected local +X'),
                                  ('infinigen_controlled', 'Infinigen canonical Subpart.Front local +X axis')):
            other = deepcopy(scene)
            other['model'] = model
            other['objects'][0]['frontConvention'] = convention
            self.assertEqual(diagram(other), expected)

    def test_display_aliases_are_idempotent_and_cover_factory_spelling_cues(self):
        for source, target in ALIASES.items():
            self.assertEqual(presentation_label(source.replace(' ', '_')), target)
            self.assertEqual(presentation_label(target), target)
        for source in ('bed', 'single bed', 'double_bed', 'kids-bed'):
            self.assertEqual(presentation_label(source), 'bed')
        self.assertEqual(presentation_label('simple_desk'), 'desk')
        self.assertNotEqual(presentation_label('stool'), presentation_label('chair'))

    def test_unasserted_front_does_not_invent_direction_unknown_direction_fails(self):
        for label in ('table', 'coffee_table', 'lamp', 'floor_lamp', 'rug', 'pillow', 'stool'):
            self.assertIsNone(functional_front({'model': 'soilie'}, {'label': label}))
        with self.assertRaises(ValueError):
            functional_front({'model': 'layoutgpt'}, {'id': 'bed', 'label': 'bed', 'frontDirection': [1, 0]})


if __name__ == '__main__':
    unittest.main()

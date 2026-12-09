"""Operator checks against the archived diagrams and generator coordinate frames."""

import math
import xml.etree.ElementTree as ET

from serverless.benchmark.geometry import room_regions
from serverless.benchmark.numbered_evidence import ordered_objects
from serverless.benchmark.review_annotations import annotation_meaning, presentation_label, includes_placement_headings
from serverless.cloud_benchmark import front_infinigen, front_layoutgpt, front_soilie

SOURCES = {'soilie': front_soilie, 'infinigen_controlled': front_infinigen, 'layoutgpt': front_layoutgpt}
# Independently project the original world coordinates into the three published cameras.
# Image Y points down. Only the two elevated cameras show the object's height.
VIEWS = {
    'plan': (34, lambda x, y, z: (x, -y)),
    'oblique': (354, lambda x, y, z: ((x-y)/math.sqrt(2), (x+y)/math.sqrt(8)-z*math.sqrt(3)/2)),
    'birdseye': (674, lambda x, y, z: ((x-y)/math.sqrt(2), (x+y)*math.sqrt(3/8)-z/2)),
}
OPPOSITE_VIEWS = {
    'plan': VIEWS['plan'],
    'oblique1': VIEWS['oblique'],
    'oblique2': (674, lambda x, y, z: ((y-x)/math.sqrt(2), -(x+y)/math.sqrt(8)-z*math.sqrt(3)/2)),
}
VIEW_LABELS = {'plan': 'Plan View', 'oblique': 'Oblique View', 'birdseye': "3D Bird's-eye View",
               'oblique1': 'Oblique View 1', 'oblique2': 'Oblique View 2'}


def _drawing(xml, keys):
    root = ET.fromstring(xml)
    annotation_version = root.get('data-annotation-version')
    cameras = OPPOSITE_VIEWS if includes_placement_headings(annotation_version) else VIEWS
    labels = [(n.get('data-key'), n.text) for n in root.iter() if 'data-key' in n.attrib]
    if labels != [(k, f'{k}. {v}') for k, v in keys.items()]:
        raise ValueError('Frozen drawing and source object keys disagree')
    views = {}
    for layer in root:
        view = layer.get('data-front-layer')
        if view is None:
            continue
        if view not in cameras or view in views:
            raise ValueError('Unexpected or repeated drawing view')
        arrows = views[view] = {}
        for node in layer:
            if node.get('class') != 'front':
                continue
            key = node.attrib['data-front-object']
            if key not in keys or key in arrows:
                raise ValueError('Unexpected or repeated drawing arrow')
            line = [float(node.attrib[c]) for c in ('x1', 'y1', 'x2', 'y2')]
            if not all(map(math.isfinite, line)) or line[:2] == line[2:]:
                raise ValueError('Invalid drawing arrow')
            arrows[key] = line
    if views.keys() != cameras.keys():
        raise ValueError('Missing drawing views')
    return views, annotation_version, cameras


def _view_frames(scene, objects, cameras=VIEWS):
    floor = scene['room']['floorZ']
    points = [(x, y, floor) for r in room_regions(scene['room']) for x, y in r['polygon']]
    points.extend(p for _, box in objects for p in box.points)
    extents = {}
    for view, (top, project) in cameras.items():
        xs, ys = zip(*(project(*point) for point in points))
        w, h = max(xs)-min(xs), max(ys)-min(ys)
        scale = min(610/max(w, 1e-9), 235/max(h, 1e-9))
        extents[view] = (min(xs), min(ys), w, h, scale)
    # Opposite views share the limiting zoom while retaining separate centering.
    # Legacy archived cameras keep their original independent fits.
    shared = min(extents[name][4] for name in ('oblique1', 'oblique2')) if 'oblique1' in cameras else None
    frames = {}
    for view, (top, _) in cameras.items():
        xmin, ymin, w, h, scale = extents[view]
        if view in ('oblique1', 'oblique2'):
            scale = shared
        frames[view] = (scale, (720-w*scale)/2-xmin*scale,
                        top+26+(235-h*scale)/2-ymin*scale)
    return frames


def _angle(v, w):
    dot = v[0]*w[0] + v[1]*w[1]
    cross = v[0]*w[1] - v[1]*w[0]
    return math.degrees(math.atan2(abs(cross), dot))


def inspect_scene(scene, svg):
    objects = ordered_objects(scene)
    keys = {str(i): presentation_label(item['label']) for i, (item, _) in enumerate(objects, 1)}
    drawings, annotation_version, cameras = _drawing(svg, keys)
    frames = _view_frames(scene, objects, cameras)
    result = []
    for key, (item, box) in zip(keys, objects):
        meaning = annotation_meaning(item, annotation_version=annotation_version)
        row = {'number': key, 'label': keys[key], 'sourceId': item['id'], 'meaning': meaning,
               'planVector': None, 'checks': {}}
        result.append(row)
        present = [v for v, arrows in drawings.items() if key in arrows]
        if not meaning:
            row['status'] = 'unexpected arrow' if present else 'unmarked'
            # A bedside table can have a recorded placement heading without a
            # unique access face. Show the source evidence only to the operator.
            if keys[key] == 'nightstand' or (keys[key] == 'side table' and scene['model'] == 'infinigen_controlled'):
                source = SOURCES[scene['model']].source_evidence(scene, item)
                if scene['model'] == 'layoutgpt':
                    source['rendererAxis'] = {'vector': source.pop('vector'), 'basis': source.pop('basis')}
                    source['landmark'] = ('The prediction identifies a nightstand and its box pose. '
                                          'It supplies no mesh or drawer-side landmark.')
                row.update(source)
            continue
        evidence = SOURCES[scene['model']].source_evidence(scene, item)
        if keys[key] == 'nightstand':
            # Independent saved pose is enough for a placement comparison; it
            # does not verify a functional front or invent a drawer/access side.
            axis = evidence.get('rendererAxis')
            if axis is not None:
                evidence = dict(evidence, vector=axis['vector'], basis=axis['basis'])
            row['directionKind'] = 'placement_heading'
        row.update(evidence)
        # A native observation can carry the real positions of individual parts.
        # Draw those measured locations on the footprint in the same top-down frame.
        native = row.pop('nativeLandmarkEvidence', None)
        if native and 'pillowOriginsWorld' in native and 'towelOriginsWorld' in native:
            row['nativePlan'] = {'outline': [list(p) for p in box.footprint.exterior.coords],
                                 'pillow': native['pillowOriginsWorld'], 'foot towel': native['towelOriginsWorld']}
        if native and 'profileLocalPoints' in native:
            row['nativeProfile'] = {'points': native['profileLocalPoints'], 'bounds': native['nativeLocalBounds']}
        vector = evidence['vector']
        if vector is not None and (len(vector) != 2 or not all(map(math.isfinite, vector))
                                   or math.hypot(*vector) < 1e-9):
            raise ValueError('Invalid generator heading')
        cx, cy, cz = map(float, box.points.mean(axis=0))
        for view in cameras:
            project = cameras[view][1]
            source = None if vector is None else project(*vector, 0)
            # Both vectors use image up as positive Y, allowing the gallery to
            # display a separate source/sheet comparison for every camera.
            check = {'viewLabel': VIEW_LABELS[view], 'scalePixelsPerUnit': frames[view][0],
                     'sourceVector': None if source is None else [source[0], -source[1]],
                     'sheetVector': None, 'angleDegrees': None, 'originPixels': None}
            row['checks'][view] = check
            if view not in present:
                continue
            x1, y1, x2, y2 = drawings[view][key]
            line = (x2-x1, y2-y1)
            scale, ox, oy = frames[view]
            px, py = project(cx, cy, scene['room']['floorZ'] if view == 'plan' else cz)
            origin_delta = math.dist((x1, y1), (px*scale+ox, py*scale+oy))
            delta = None if source is None else _angle(line, source)
            check.update(sheetVector=[line[0], -line[1]], angleDegrees=delta, originPixels=origin_delta)
            if view == 'plan':
                length = math.hypot(*line)
                row['planVector'] = [line[0]/length, -line[1]/length]
        # Coordinates in the sealed SVG are rounded to hundredths of a pixel.
        if len(present) != len(cameras):
            row['status'] = 'missing arrow'
        elif any(c['originPixels'] > .05 or (c['angleDegrees'] or 0) > .1 for c in row['checks'].values()):
            row['status'] = 'drawing differs'
        else:
            row['status'] = 'pose agrees' if vector is not None else 'no source heading'
    if scene['model'] == 'soilie':
        # Show each bed separately. A room with two beds has no implicit
        # nightstand-to-bed assignment in the saved scene.
        beds = [row for row in result if row['label'] == 'bed' and row.get('vector')]
        for row in result:
            if row['label'] != 'nightstand':
                continue
            axis = row.get('vector') or row.get('rendererAxis', {}).get('vector')
            if axis:
                row['bedHeadingDifferences'] = [
                    {'bedNumber': bed['number'], 'degrees': _angle(axis, bed['vector'])}
                    for bed in beds]
    return {'sceneId': scene['id'], 'model': scene['model'], 'objects': result}

"""Verify all real rerun diagrams, not only a representative synthetic fixture."""
import argparse
import math
from pathlib import Path
import xml.etree.ElementTree as ET

from shapely.geometry import LineString, Point
from serverless.benchmark.stimuli import diagram
from serverless.benchmark.review_annotations import includes_placement_headings
from serverless.cloud_benchmark.staged_pilot import load_frozen, read, digest, write_new


def audit_diagram(scene, svg, *, annotation_version=None):
    """Check the sealed image's structure under its own annotation policy.

    This compares geometry and projected headings, not semantic factory claims.
    Independent source-pose validation is performed by the source heading audit.
    A missing policy means the historical front-only presentation.
    """
    old = ET.fromstring(diagram(scene, numbered=True, clear_fronts=True,
                               annotation_version=annotation_version))
    new = ET.fromstring(svg)
    polygons = lambda r: [n.attrib for n in r.iter() if n.tag.endswith('polygon')]
    if polygons(old) != polygons(new):
        raise ValueError('Diagram changed original room or furniture geometry')
    keys = lambda r: [(n.attrib['data-key'], n.text) for n in r.iter() if 'data-key' in n.attrib]
    if keys(old) != keys(new):
        raise ValueError('Object keys changed')
    if old.get('data-annotation-version') != new.get('data-annotation-version'):
        raise ValueError('Diagram annotation policy changed')
    # All headings share the original solid green arrow. Compare shared CSS and
    # marker definitions as well as line attributes, so a later selector, inline
    # override or alternate arrowhead cannot silently give nightstands a new key.
    styling = lambda root: [ET.tostring(n, encoding='unicode') for n in root.iter()
                            if n.tag.rsplit('}', 1)[-1] in ('style', 'marker')]
    if styling(old) != styling(new):
        raise ValueError('Shared arrow styling changed')
    if old.attrib != new.attrib:
        raise ValueError('Diagram root presentation changed')
    titles = lambda root: [(n.get('x'), n.get('y'), n.text) for n in root if n.get('class') == 'title']
    if titles(old) != titles(new):
        raise ValueError('Camera labels changed')
    footers = lambda root: [(n.attrib, n.text) for n in root if n.tag.endswith('text') and n.get('y') == '1076']
    if footers(old) != footers(new):
        raise ValueError('Direction legend changed')
    def layers(root):
        result = {}
        for layer in root:
            view = layer.get('data-front-layer')
            if view is None:
                continue
            if view in result:
                raise ValueError('Repeated heading layer')
            arrows = {}
            for node in layer:
                if node.get('class') != 'front':
                    continue
                key = node.get('data-front-object')
                if key is None or key in arrows:
                    raise ValueError('Missing or repeated heading key')
                arrows[key] = node
            result[view] = arrows
        required_views = ({'plan', 'oblique1', 'oblique2'} if includes_placement_headings(annotation_version)
                          else {'plan', 'oblique', 'birdseye'})
        if set(result) != required_views:
            raise ValueError('Missing front layers')
        return result
    expected, actual = layers(old), layers(new)
    reservations, arrows_checked = [], 0
    for view, arrows in actual.items():
        if arrows.keys() != expected[view].keys():
            raise ValueError('Front/placement-heading count changed')
        for key, arrow in arrows.items():
            reference = expected[view][key]
            non_coordinates = lambda node: {k: v for k, v in node.attrib.items() if k not in ('x1', 'x2', 'y1', 'y2')}
            if non_coordinates(arrow) != non_coordinates(reference):
                raise ValueError('Direction meaning changed')
            def ends(node):
                return [(float(node.get('x'+i)), float(node.get('y'+i))) for i in ('1', '2')]
            a, b = ends(arrow)
            c, d = ends(reference)
            if not all(math.isfinite(v) for point in (a, b) for v in point):
                raise ValueError('Nonfinite heading')
            if math.dist(a, b) < 37.98:
                raise ValueError('Short heading')
            if math.dist(a, c) > .015:
                raise ValueError('Heading origin moved')
            v, w = [b[i]-a[i] for i in (0, 1)], [d[i]-c[i] for i in (0, 1)]
            cosine = sum(x*y for x, y in zip(v, w))/(math.hypot(*v)*math.hypot(*w))
            if cosine < .999:
                raise ValueError('Functional/placement heading changed')
            unit = [x/math.hypot(*v) for x in v]
            reservations.append(LineString([a, [b[i]+5*unit[i] for i in (0, 1)]]).buffer(10))
            arrows_checked += 1
    for node in new.iter():
        if node.tag.endswith('circle') and node.get('r') == '11':
            key = Point(float(node.get('cx')), float(node.get('cy'))).buffer(11)
            if any(key.intersects(r) for r in reservations):
                raise ValueError('Number overlaps heading')
    return arrows_checked


def audit(root):
    root = Path(root)
    protocol = load_frozen(root)
    scenes = {s['id']:s for s in read(Path(protocol['sourceRoot'])/'source-scenes.json')['scenes']}
    checked, arrows_checked = set(), 0
    for source in protocol['sceneProvenance'].values():
        url = source['image']
        if url in checked:
            continue
        scene = scenes[source['sceneId']]
        if digest(scene) != source['sceneSha256']:
            raise ValueError('Scene provenance changed')
        arrows_checked += audit_diagram(scene, (root/protocol['sourceImages'][url]['file']).read_bytes(),
                                        annotation_version=protocol.get('annotationVersion'))
        checked.add(url)
    report={'passed':True,'diagrams':len(checked),'arrows':arrows_checked,'geometryUnchanged':True,
            'frontDirectionsUnchanged':True,'numberArrowIntersections':0,'minimumArrowShaftPixels':38,
            'protocolSha256':digest(protocol)}
    write_new(root/'diagram-audit.json',report)
    return report


if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--root',type=Path,required=True)
    print(audit(parser.parse_args().root))

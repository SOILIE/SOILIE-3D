"""Read SOILIE's saved pose independently of its displayed front annotation.

Pose recovery verifies an axis, not a mesh's semantic front. Per-asset corrections
were baked into vertices before the saved transform; their correctness still
needs the exact source mesh or a matched room render with visible landmarks.
"""
from __future__ import annotations

import csv
from functools import lru_cache
import hashlib
import io
import json
import math
from pathlib import Path

from modules.blender_names import blender_source_name
from serverless.benchmark.review_annotations import FRONT_MEANINGS, presentation_label

_GENERATION = Path(__file__).resolve().parents[2] / '.codex/cohort-replacement-20261206/generation'
# This is the sole nightstand variant in the frozen 865-scene source corpus.
# Its round top, four legs and plain apron provide no drawer/door access face.
# Pin the observation to geometry bytes rather than extending it to other assets.
_NIGHT_STAND_SHA256 = '7ce376009583803a91554993841e5b7dbb4b08a7a39dfaf85f1ba701623cd370'


def raw_front_candidates(degrees):
    """Conditional raw-OBJ directions for the two known importer bake orders.

    Local Blender 3.6 io_scene_obj uses axis_conversion(-Y,Z -> Y,Z), a
    180-degree Z rotation. Ordinary instances add correction Euler angles to
    that rotation. The selected last import bakes it first. These alternatives
    are hypotheses until exact saved geometry replay establishes the order.
    """
    a,b,c = map(math.radians, degrees)
    def corrected_x(a,b,c):
        # Row 0 of Rz(c) Ry(b) Rx(a) = inverse rotation applied to +X.
        return [math.cos(c)*math.cos(b),
                math.cos(c)*math.sin(b)*math.sin(a)-math.sin(c)*math.cos(a),
                math.cos(c)*math.sin(b)*math.cos(a)+math.sin(c)*math.sin(a)]
    ordinary = corrected_x(a,b,c+math.pi)
    baked = corrected_x(a,b,c)
    baked = [-baked[0], -baked[1], baked[2]]
    rows = [{'order':'Euler correction added to importer rotation','vector':ordinary}]
    if sum((x-y)**2 for x,y in zip(ordinary,baked)) > 1e-12:
        rows.append({'order':'Importer rotation baked before Euler correction','vector':baked})
    else:
        rows[0]['order'] = 'Both known importer bake orders agree'
    return rows


@lru_cache(maxsize=256)
def _check_file(path, size, modified, expected):
    # The stat values are cache keys, so local replacements invalidate the cache.
    raw = Path(path).read_bytes()
    if hashlib.sha256(raw).hexdigest() != expected:
        raise ValueError('Native asset differs from the retained runtime receipt')
    return True


def _native_asset(item, *, include_mesh=False):
    receipt_path = _GENERATION / 'runtime-receipt.json'
    if not receipt_path.is_file():
        return None
    receipt = json.loads(receipt_path.read_bytes())
    runtime = _GENERATION / 'runtime'
    csv_path = runtime / 'assets/asset_rotations.csv'
    records = {r['path']: r for r in receipt['files']}
    csv_record = records.get('assets/asset_rotations.csv')
    if not csv_record or not csv_path.is_file():
        return None
    stat = csv_path.stat()
    _check_file(str(csv_path), stat.st_size, stat.st_mtime_ns, csv_record['sha256'])
    correction = asset_rotation(item, csv_path)
    if correction is None:
        return None
    relative = 'assets/' + correction['asset']
    record = records.get(relative)
    path = runtime / relative
    if not record or not path.is_file():
        return None
    stat = path.stat()
    _check_file(str(path), stat.st_size, stat.st_mtime_ns, record['sha256'])
    raw = path.read_bytes() if include_mesh else None
    if raw is not None and hashlib.sha256(raw).hexdigest() != record['sha256']:
        raise ValueError('Native asset changed while opening preview')
    return raw, {'asset': correction['asset'], 'sha256': record['sha256'],
                 'correctionDegreesXYZ': correction['degreesXYZ'],
                 'runtimeSourceCommit': receipt['sourceCommit'],
                 'rawFrontCandidates': raw_front_candidates(correction['degreesXYZ']),
                 'rawFrontMappingVerified': False,
                 'basis': 'Exact native OBJ and correction CSV verified against retained runtime receipt',
                 'limits': 'Raw OBJ geometry, not the saved room pose. Runtime identity does not establish that every historical scene used these bytes.'}


def asset_preview_info(item):
    """Describe an available exact native asset without claiming a room match."""
    try:
        source = _native_asset(item)
        return source[1] if source else None
    except (OSError, ValueError, KeyError, TypeError):
        return None


def asset_preview(item):
    """Return an in-memory PNG of the verified native mesh, or None.

    The two raw OBJ views deliberately do not replay Blender import, Euler
    corrections or room placement: last-import baking differs from other assets.
    Axes are raw OBJ axes and never labelled as functional fronts.
    """
    source = _native_asset(item, include_mesh=True)
    if source is None:
        return None
    from PIL import Image, ImageDraw
    raw, info = source
    vertices, faces = [], []
    for line in raw.decode('utf-8-sig').splitlines():
        fields = line.split()
        if fields and fields[0] == 'v':
            point = tuple(float(v) for v in fields[1:4])
            if len(point) != 3 or not all(math.isfinite(v) for v in point):
                raise ValueError('Invalid OBJ vertex')
            vertices.append(point)
        elif fields and fields[0] == 'f':
            face = []
            for field in fields[1:]:
                index = int(field.split('/')[0])
                face.append(index - 1 if index > 0 else len(vertices) + index)
            if len(face) >= 3:
                faces.append(face)
    if not vertices or not faces or any(i < 0 or i >= len(vertices) for f in faces for i in f):
        raise ValueError('Native OBJ has no usable mesh')
    lows = [min(p[i] for p in vertices) for i in range(3)]
    highs = [max(p[i] for p in vertices) for i in range(3)]
    center = [(a+b)/2 for a,b in zip(lows, highs)]
    span = max(b-a for a,b in zip(lows, highs))
    if span <= 0:
        raise ValueError('Degenerate native OBJ')
    points = [tuple((p[i]-center[i])/span for i in range(3)) for p in vertices]
    image = Image.new('RGB', (1000, 560), '#f5f7fa')
    draw = ImageDraw.Draw(image)
    draw.text((16, 12), 'Native asset reconstruction: ' + info['asset'], fill='#172535')
    draw.text((16, 30), 'Two raw OBJ views; no Blender import/correction or saved room pose replay', fill='#172535')
    draw.text((16, 48), 'Orange/purple: candidate corrected +X under local importer bake orders; NOT verified scene mappings', fill='#172535')
    for panel, sign in enumerate((1, -1)):
        # Opposite horizontal cameras, both above the asset; preserve raw +Z up.
        right = (sign*.83205, sign*.5547, 0)
        up = (-sign*.308, sign*.462, .832)
        depth = (sign*.462, -sign*.692, .555)
        def project(p):
            return (panel*500+250+sum(a*b for a,b in zip(p,right))*350,
                    285-sum(a*b for a,b in zip(p,up))*350)
        projected = [project(p) for p in points]
        ordered = sorted(faces, key=lambda f: sum(sum(a*b for a,b in zip(points[i],depth)) for i in f)/len(f))
        for face in ordered:
            if len(face) >= 3:
                # Modest wire edges retain thin backs, legs and handles.
                draw.polygon([projected[i] for i in face], fill='#b2bbc4', outline='#657383')
        candidates = info.get('rawFrontCandidates', [])
        for candidate_index, candidate in enumerate(candidates):
            start = project((0,0,0))
            end = project(tuple(.4*v for v in candidate['vector']))
            color = ('#e56613','#9d38b0')[candidate_index]
            draw.line([start,end], fill=color, width=5)
            angle = math.atan2(end[1]-start[1],end[0]-start[0])
            draw.polygon([end,(end[0]-14*math.cos(angle-.45),end[1]-14*math.sin(angle-.45)),
                          (end[0]-14*math.cos(angle+.45),end[1]-14*math.sin(angle+.45))],fill=color)
            draw.text((end[0]+5,end[1]), 'candidate '+str(candidate_index+1),fill=color)
        origin = (panel*500+65, 470)
        for axis, color, label in (((1,0,0),'#c43535','X'),((0,1,0),'#218347','Y'),((0,0,1),'#2859bd','Z')):
            end = (origin[0]+45*sum(a*b for a,b in zip(axis,right)),origin[1]-45*sum(a*b for a,b in zip(axis,up)))
            draw.line([origin,end],fill=color,width=3)
            draw.text(end,label,fill=color)
    draw.text((16, 520), 'Verified OBJ SHA-256: '+info['sha256'], fill='#172535')
    draw.text((16, 538), 'Correction XYZ: '+str(info['correctionDegreesXYZ'])+'; mesh remains raw OBJ. Candidate arrows are conditional, not semantic proof.', fill='#172535')
    output = io.BytesIO()
    image.save(output, format='PNG')
    return output.getvalue()


def _unit_xy(values):
    try:
        x, y = map(float, values)
        length = math.hypot(x, y)
        if not all(math.isfinite(v) for v in (x, y, length)) or length <= 1e-9:
            return None
        return [x / length, y / length]
    except (TypeError, ValueError, OverflowError):
        return None


def _transform_axis(item):
    try:
        matrix = item['transform']
        if len(matrix) != 4 or any(len(row) != 4 for row in matrix):
            return None
        if not all(math.isfinite(float(v)) for row in matrix for v in row):
            return None
        return _unit_xy((matrix[0][0], matrix[1][0]))
    except (KeyError, TypeError, ValueError, OverflowError):
        return None


def _corner_axis(item):
    # capture_model.corners preserves Blender bound_box order: edge 0 -> 4 is
    # local +X. Sorting corners or using a longest edge loses this information.
    try:
        corners = item['corners']
        if len(corners) != 8 or any(len(p) != 3 for p in corners):
            return None
        if not all(math.isfinite(float(v)) for p in corners for v in p):
            return None
        return _unit_xy((float(corners[4][0]) - float(corners[0][0]),
                         float(corners[4][1]) - float(corners[0][1])))
    except (KeyError, TypeError, ValueError, OverflowError):
        return None


def asset_rotation(item, path=None):
    """Return this checkout's exact correction row, never a fuzzy asset match.

    This is trace information: a current CSV is not proof of a frozen runtime's
    CSV bytes. Callers must not describe it as independent semantic validation.
    """
    asset = item.get('asset')
    if not isinstance(asset, str) or '/' in asset or '\\' in asset:
        return None
    if asset.endswith('.obj'):
        asset = asset[:-4]
    name = blender_source_name(asset) + '.obj'
    label = item.get('label')
    path = Path(path) if path else Path(__file__).resolve().parents[2] / 'assets/asset_rotations.csv'
    with path.open(newline='', encoding='utf-8-sig') as stream:
        rows = [row for row in csv.DictReader(stream)
                if row['object_name'] == label and row['asset_name'] == name]
    if len(rows) != 1:
        return None
    return {'asset': name, 'degreesXYZ': [float(rows[0][axis]) for axis in ('x', 'y', 'z')],
            'provenance': 'Current checkout CSV; frozen-runtime identity not established'}


def _saved_axis(item):
    """Recover the renderer axis once, with the same cross-check for every asset."""
    transform, corners = _transform_axis(item), _corner_axis(item)
    if transform is not None and corners is not None:
        if sum(a*b for a, b in zip(transform, corners)) < 1 - 1e-6:
            return {'vector': None, 'basis': 'Saved transform and ordered corner axes disagree'}
        return {'vector': transform, 'basis': 'Saved transform +X; confirmed by ordered bound-box edge 0 to 4'}
    if transform is not None:
        return {'vector': transform, 'basis': 'Saved transform applied to corrected local +X'}
    if corners is not None:
        return {'vector': corners, 'basis': 'Saved ordered Blender bound-box edge 0 to 4 (+X)'}
    return {'vector': None, 'basis': 'No independent saved SOILIE pose'}


def source_evidence(scene, item):
    """Return a saved-pose axis and candid limits without reading frontDirection."""
    result = {'vector': None, 'basis': 'No independent saved SOILIE pose',
              'landmark': 'The exact source mesh or identity-matched room render is needed to verify its functional front.'}
    if scene.get('model') != 'soilie':
        return result
    axis = _saved_axis(item)
    if presentation_label(item.get('label', '')) == 'nightstand':
        native = asset_preview_info(item)
        result.update(basis='No functional front asserted for this category',
                      landmark='The saved renderer +X does not establish a functional access face.',
                      asset=item.get('asset'), semanticFrontVerified=False,
                      nativeAssetPreview=native, rendererAxis=axis)
        if (native and native['asset'] == 'night_stand_0004.obj'
                and native['sha256'] == _NIGHT_STAND_SHA256
                and native['correctionDegreesXYZ'] == [0, 0, 0]):
            result.update(
                basis='Verified native nightstand has no visible distinguished access face',
                landmark=('The exact native mesh has a round top, four legs and a plain apron; '
                          'no visible drawer, door or handle distinguishes an access face. '
                          'The zero-degree correction maps raw OBJ -X to corrected +X under both '
                          'known importer bake orders; this renderer axis is not a functional front.'),
                noFunctionalFrontVerified=True)
        return result
    if presentation_label(item.get('label', '')) not in FRONT_MEANINGS:
        result.update(basis='No functional front asserted for this category',
                      landmark='A geometric axis would not establish a functional front.')
        return result
    result.update(axis)
    if axis['basis'] == 'Saved transform and ordered corner axes disagree':
        result['landmark'] = 'Resolve the source geometry mismatch before interpreting this direction.'
        return result
    result['landmark'] = ('Pose axis only: the asset-front correction was baked into the mesh. '
                          'This does not independently prove the headboard, backrest or accessible face points along +X.')
    result['asset'] = item.get('asset')
    result['semanticFrontVerified'] = False
    result['nativeAssetPreview'] = asset_preview_info(item)
    return result

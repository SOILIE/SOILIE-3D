"""Validate a 2026 native four-frames-per-object render bundle.

This checks files and recorded geometry, not visual correctness, mesh identity,
camera optics, or provenance of a separately supplied geometry observation.
Historical output formats are deliberately outside this contract.
"""
from __future__ import annotations

import csv
import argparse
import json
import math
from pathlib import Path

from PIL import Image, ImageSequence


def _image(path, image_format):
    try:
        with Image.open(path) as image:
            if image.format != image_format or min(image.size) <= 0:
                raise ValueError(f'Invalid {image_format}: {path.name}')
            size = image.size
            for frame in ImageSequence.Iterator(image):
                frame.load()
            return size
    except (OSError, SyntaxError) as exc:
        raise ValueError(f'Undecodable {image_format}: {path.name}') from exc


def _near(a, b, tolerance):
    return math.isfinite(a) and math.isfinite(b) and math.isclose(a, b, rel_tol=1e-5, abs_tol=tolerance)


def _matrix_from_euler(row):
    x, y, z = (math.radians(float(row['rot_' + axis])) for axis in 'xyz')
    cx, cy, cz = math.cos(x), math.cos(y), math.cos(z)
    sx, sy, sz = math.sin(x), math.sin(y), math.sin(z)
    return ((cz*cy, cz*sy*sx-sz*cx, cz*sy*cx+sz*sx),
            (sz*cy, sz*sy*sx+cz*cx, sz*sy*cx-cz*sx),
            (-sy, cy*sx, cy*cx))


def _snapshot_shape(snapshot):
    room = snapshot['room']
    polygon = room['polygon']
    valid_polygon = all(
        len(point) == 2 and all(math.isfinite(float(v)) for v in point)
        for point in polygon
    )
    if len(polygon) < 3 or not math.isfinite(float(room['floorZ'])) or not valid_polygon:
        raise ValueError('Malformed room geometry')
    for item in snapshot['objects']:
        matrix, corners = item['transform'], item['corners']
        if (len(matrix) != 4 or any(len(r) != 4 for r in matrix)
                or len(corners) != 8 or any(len(c) != 3 for c in corners)):
            raise ValueError('Malformed native geometry')
        values = [v for row in matrix for v in row] + [v for point in corners for v in point]
        if not all(math.isfinite(float(v)) for v in values):
            raise ValueError('Non-finite native geometry')


def _matching_vectors(first, second, tolerance):
    return len(first) == len(second) and all(
        _near(float(a), float(b), tolerance) for a, b in zip(first, second)
    )


def _validate_inputs(inputs, by_name, tolerance):
    if not {'CAMERA', 'FLOOR', 'WALL'} <= inputs.keys():
        raise ValueError('Missing input camera, floor, or wall')
    for name, item in inputs.items():
        coords, color, size = item['coords'], item['color'], item['size']
        expected_coords = 0 if name in {'FLOOR', 'WALL'} else 3
        if (len(coords) != expected_coords or len(color) != 3
                or not all(math.isfinite(float(v)) for v in [*coords, *color, size['diameter']])
                or float(size['diameter']) < 0 or not isinstance(size['category'], str)):
            raise ValueError('Malformed Blender input')
        # Camera and room rows contain their final scene locations; their input
        # coordinates are not serialized there. Camera color is hardcoded.
        if name == 'CAMERA':
            continue
        names = (['LEFT_WALL', 'RIGHT_WALL', 'FRONT_WALL', 'BACK_WALL']
                 if name == 'WALL' else [('lamp' if name == 'light' else name)])
        for output_name in names:
            row = by_name[output_name]
            if not _matching_vectors(color, [row['color_' + c] for c in 'rgb'], tolerance):
                raise ValueError('Input and CSV colors differ')
            if name not in {'FLOOR', 'WALL'}:
                if (not _matching_vectors(coords, [row['og_' + a] for a in 'xyz'], tolerance)
                        or row['sizecat'] != size['category']):
                    raise ValueError('Input and CSV object properties differ')


def validate_render_bundle(directory, native_final, *, geometry_proof=None, tolerance=1e-4):
    """Validate against a native final-stage snapshot; return a concise receipt.

    Optional geometry_proof is an independently captured final-stage snapshot
    of the rendered scene, in native snapshot schema. The caller must bind its
    provenance to the render; this function compares its geometry, not origin.
    """
    root = Path(directory)
    if not math.isfinite(tolerance) or tolerance <= 0:
        raise ValueError('Expected a positive finite tolerance')
    inputs = json.loads((root / '00_blender_inputs.json').read_text(encoding='utf-8'))
    if not isinstance(inputs, dict):
        raise ValueError('Blender inputs must be an object')
    csv_paths = list(root.glob('*.csv'))
    if len(csv_paths) != 1:
        raise ValueError('Expected one output CSV')
    with csv_paths[0].open(newline='', encoding='utf-8-sig') as stream:
        rows = list(csv.DictReader(stream))
    architecture = {'CAMERA', 'FLOOR', 'LEFT_WALL', 'RIGHT_WALL', 'FRONT_WALL', 'BACK_WALL'}
    by_name = {r['obj_name']: r for r in rows}
    if len(by_name) != len(rows) or not architecture <= by_name.keys():
        raise ValueError('Missing or duplicate camera, floor, walls, or object IDs')
    objects = [r for r in rows if r['obj_name'] not in architecture]
    ids = [r['obj_name'] for r in objects]
    if any(by_name[name].get('asset_name') != name for name in architecture):
        raise ValueError('Camera or room asset ID differs')
    _snapshot_shape(native_final)
    native = {item['id']: item for item in native_final['objects']}
    if not ids or len(native) != len(native_final['objects']) or set(ids) != set(native):
        raise ValueError('Native and CSV object IDs differ')
    input_ids = {('lamp' if k == 'light' else k) for k in inputs if not k.isupper()}
    # A rendered window can be supplied as an architectural companion.
    if input_ids - set(ids) or any(i.split('.')[0] not in {'window', 'opaque_window'} for i in set(ids) - input_ids):
        raise ValueError('Input and rendered object IDs differ')
    _validate_inputs(inputs, by_name, tolerance)
    stem = '-'.join(i.split('.')[0] for i in ids)
    if csv_paths[0].stem != stem:
        raise ValueError('CSV stem does not match its ordered object IDs')
    for row in rows:
        try:
            values = [float(row[p + '_' + a]) for p in ('loc', 'rot', 'dim') for a in 'xyz']
            if not all(math.isfinite(v) for v in values) or any(v < 0 for v in values[6:]):
                raise ValueError('Invalid CSV geometry')
        except (KeyError, TypeError) as exc:
            raise ValueError('Incomplete CSV geometry') from exc
    if geometry_proof is not None:
        _snapshot_shape(geometry_proof)
        proof = {item['id']: item for item in geometry_proof['objects']}
        if len(proof) != len(geometry_proof['objects']) or set(proof) != set(native):
            raise ValueError('Geometry proof object IDs differ')
        a, b = native_final['room'], geometry_proof['room']
        if (not _near(float(a['floorZ']), float(b['floorZ']), tolerance)
                or len(a['polygon']) != len(b['polygon'])
                or any(not _matching_vectors(x, y, tolerance)
                       for x, y in zip(a['polygon'], b['polygon']))):
            raise ValueError('Geometry proof room differs')
    for row in objects:
        item = native[row['obj_name']]
        if row.get('asset_name') != item['asset']:
            raise ValueError('Native and CSV asset IDs differ')
        if geometry_proof is not None:
            candidate = proof[item['id']]
            if candidate.get('asset') != item['asset']:
                raise ValueError('Geometry proof asset differs')
            for key, count in (('transform', 4), ('corners', 8)):
                a, b = item[key], candidate[key]
                if (len(a) != count or len(b) != count
                        or any(not _matching_vectors(x, y, tolerance) for x, y in zip(a, b))):
                    raise ValueError('Geometry proof differs')
        measured = proof[item['id']] if geometry_proof is not None else item
        matrix, corners = measured['transform'], measured['corners']
        rotation = _matrix_from_euler(row)
        for axis in range(3):
            scale = math.sqrt(sum(float(matrix[j][axis])**2 for j in range(3)))
            if scale <= 0 or not _near(float(row['loc_' + 'xyz'[axis]]), float(matrix[axis][3]), tolerance):
                raise ValueError('Native and CSV locations differ')
            if any(not _near(float(matrix[j][axis]) / scale, rotation[j][axis], tolerance) for j in range(3)):
                raise ValueError('Native and CSV rotations differ')
            other = (4, 3, 1)[axis]
            dim = math.dist(corners[0], corners[other])
            if not _near(float(row['dim_' + 'xyz'[axis]]), dim, tolerance):
                raise ValueError('Native and CSV dimensions differ')
    views = [_image(root / f'{i:02d}_birds_eye_view.png', 'PNG') for i in (1, 2)]
    paths = sorted(root.glob(stem + '_*.png'))
    expected = [f'{stem}_{i:04d}.png' for i in range(1, 4 * len(ids) + 1)]
    if [p.name for p in paths] != expected:
        raise ValueError('Expected consecutive four-per-object animation frames')
    expected_files = set(expected) | {
        '00_blender_inputs.json', '01_birds_eye_view.png', '02_birds_eye_view.png',
        stem + '.csv', stem + '.gif',
    }
    if {p.name for p in root.iterdir()} != expected_files:
        raise ValueError('Unexpected or missing bundle files')
    sizes = [_image(p, 'PNG') for p in paths]
    if len(set(sizes)) != 1:
        raise ValueError('Animation frame dimensions differ')
    gif_size = _image(root / (stem + '.gif'), 'GIF')
    if gif_size != sizes[0]:
        raise ValueError('GIF and source dimensions differ')
    with Image.open(root / (stem + '.gif')) as gif:
        if getattr(gif, 'n_frames', 1) == 1:
            # GIF encoders may merge a completely static sequence into one frame.
            with Image.open(paths[0]) as first:
                pixels = first.convert('RGB').tobytes()
            for path in paths[1:]:
                with Image.open(path) as frame:
                    if frame.convert('RGB').tobytes() != pixels:
                        raise ValueError('Static GIF has differing source frames')
    return {'stem': stem, 'objectIds': ids, 'sourceFrames': len(paths), 'frameSize': sizes[0], 'birdViewSizes': views, 'geometry': 'proof' if geometry_proof is not None else 'csv'}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('directory', type=Path)
    parser.add_argument('--native-final', type=Path, required=True, help='Native final-stage snapshot JSON')
    parser.add_argument('--geometry-proof', type=Path, help='Independently captured final-stage snapshot JSON')
    args = parser.parse_args()
    native = json.loads(args.native_final.read_text(encoding='utf-8'))
    proof = json.loads(args.geometry_proof.read_text(encoding='utf-8')) if args.geometry_proof else None
    print(json.dumps(validate_render_bundle(args.directory, native, geometry_proof=proof)))


if __name__ == '__main__':
    main()

import copy
import csv
import json
from pathlib import Path
import tempfile
import unittest

from PIL import Image

from serverless.benchmark.render_bundle import validate_render_bundle


def bundle(path):
    ids = ['chair', 'chair.1', 'window.1']
    def item(coords):
        return {'coords': coords, 'color': [40, 50, 60],
                'size': {'diameter': 2, 'category': 'medium'}}
    inputs = {name: item([0, 0, 0]) for name in ids + ['CAMERA']}
    inputs.update({name: item([]) for name in ['FLOOR', 'WALL']})
    (path / '00_blender_inputs.json').write_text(json.dumps(inputs))
    fields = (['obj_name', 'asset_name'] +
              [p + '_' + a for p in ('loc', 'rot', 'dim', 'og') for a in 'xyz'] +
              ['color_r', 'color_g', 'color_b', 'sizecat'])
    def row(name, asset):
        values = [name, asset] + [0]*6 + [2]*3 + [0]*3 + [40, 50, 60, 'medium']
        return dict(zip(fields, values))
    names = ['CAMERA', 'FLOOR', 'LEFT_WALL', 'RIGHT_WALL', 'FRONT_WALL', 'BACK_WALL']
    rows = [row(n, n) for n in names] + [row(i, 'asset' + str(n)) for n, i in enumerate(ids)]
    stem = 'chair-chair-window'
    with (path / (stem + '.csv')).open('w', newline='') as f:
        writer = csv.DictWriter(f, fieldnames=fields)
        writer.writeheader()
        writer.writerows(rows)
    image = Image.new('RGB', (8, 6), 'red')
    for n in (1, 2):
        image.save(path / f'{n:02d}_birds_eye_view.png')
    for n in range(1, 13):
        image.save(path / f'{stem}_{n:04d}.png')
    image.save(path / (stem + '.gif'))
    corners = [[-1,-1,-1], [-1,-1,1], [-1,1,1], [-1,1,-1],
               [1,-1,-1], [1,-1,1], [1,1,1], [1,1,-1]]
    matrix = [[1,0,0,0], [0,1,0,0], [0,0,1,0], [0,0,0,1]]
    return {'room': {'floorZ': 0, 'polygon': [[-2,-2], [2,-2], [2,2], [-2,2]]},
            'objects': [{'id': i, 'asset': 'asset' + str(n),
                         'corners': copy.deepcopy(corners), 'transform': copy.deepcopy(matrix)}
                        for n, i in enumerate(ids)]}


class RenderBundleTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.path = Path(self.temp.name)
        self.native = bundle(self.path)

    def rewrite_csv(self, fn):
        path = self.path / 'chair-chair-window.csv'
        with path.open(newline='') as f:
            reader = csv.DictReader(f)
            fields, rows = reader.fieldnames, list(reader)
        fn(rows)
        with path.open('w', newline='') as f:
            writer = csv.DictWriter(f, fieldnames=fields)
            writer.writeheader()
            writer.writerows(rows)

    def test_valid_and_proof(self):
        result = validate_render_bundle(self.path, self.native)
        self.assertEqual(result['sourceFrames'], 12)
        self.assertEqual(result['objectIds'], ['chair', 'chair.1', 'window.1'])
        self.assertEqual(validate_render_bundle(self.path, self.native, geometry_proof=self.native)['geometry'], 'proof')

    def test_missing_and_corrupt_image(self):
        image = self.path / 'chair-chair-window_0002.png'
        image.unlink()
        with self.assertRaisesRegex(ValueError, 'consecutive'):
            validate_render_bundle(self.path, self.native)
        Image.new('RGB', (8, 6)).save(image)
        (self.path / '02_birds_eye_view.png').write_bytes(b'not png')
        with self.assertRaisesRegex(ValueError, 'Undecodable'):
            validate_render_bundle(self.path, self.native)

    def test_static_gif_and_unexpected_files(self):
        Image.new('RGB', (8, 6), 'blue').save(self.path / 'chair-chair-window_0002.png')
        with self.assertRaisesRegex(ValueError, 'Static GIF'):
            validate_render_bundle(self.path, self.native)
        Image.new('RGB', (8, 6), 'red').save(self.path / 'chair-chair-window_0002.png')
        (self.path / 'stray.txt').write_text('stray')
        with self.assertRaisesRegex(ValueError, 'bundle files'):
            validate_render_bundle(self.path, self.native)

    def test_identity_and_stem(self):
        self.native['objects'][1]['id'] = 'chair.2'
        with self.assertRaisesRegex(ValueError, 'object IDs'):
            validate_render_bundle(self.path, self.native)
        self.native['objects'][1]['id'] = 'chair.1'
        (self.path / 'chair-chair-window.csv').rename(self.path / 'wrong.csv')
        with self.assertRaisesRegex(ValueError, 'stem'):
            validate_render_bundle(self.path, self.native)

    def test_geometry_and_proof(self):
        self.native['objects'][0]['transform'][0][3] = 1
        with self.assertRaisesRegex(ValueError, 'locations'):
            validate_render_bundle(self.path, self.native)
        self.native['objects'][0]['transform'][0][3] = 0
        proof = copy.deepcopy(self.native)
        proof['room']['floorZ'] = 0.5
        with self.assertRaisesRegex(ValueError, 'room differs'):
            validate_render_bundle(self.path, self.native, geometry_proof=proof)
        self.rewrite_csv(lambda rows: rows[-3].update(loc_x='1'))
        with self.assertRaisesRegex(ValueError, 'locations'):
            validate_render_bundle(self.path, self.native, geometry_proof=self.native)

    def test_rotated_non_square(self):
        item = self.native['objects'][0]
        item['transform'] = [[0,-1,0,0],[1,0,0,0],[0,0,1,0],[0,0,0,1]]
        item['corners'] = [[-y, x*2, z] for x,y,z in item['corners']]
        self.rewrite_csv(lambda rows: rows[-3].update(rot_z='90', dim_x='4'))
        self.assertEqual(validate_render_bundle(self.path, self.native)['sourceFrames'], 12)

    def test_input_properties(self):
        path = self.path / '00_blender_inputs.json'
        data = json.loads(path.read_text())
        data['chair.1']['coords'][0] = 7
        path.write_text(json.dumps(data))
        with self.assertRaisesRegex(ValueError, 'object properties'):
            validate_render_bundle(self.path, self.native)
        data['chair.1']['coords'][0] = 0
        data['WALL']['color'][0] = 7
        path.write_text(json.dumps(data))
        with self.assertRaisesRegex(ValueError, 'colors'):
            validate_render_bundle(self.path, self.native)

    def test_light_synonym(self):
        path = self.path / '00_blender_inputs.json'
        data = json.loads(path.read_text())
        data['light'] = data.pop('chair')
        path.write_text(json.dumps(data))
        self.native['objects'][0]['id'] = 'lamp'
        self.rewrite_csv(lambda rows: rows[-3].update(obj_name='lamp'))
        for file in list(self.path.iterdir()):
            if file.name.startswith('chair-chair-window'):
                file.rename(file.with_name(file.name.replace('chair-chair-window', 'lamp-chair-window', 1)))
        self.assertEqual(validate_render_bundle(self.path, self.native)['objectIds'][0], 'lamp')

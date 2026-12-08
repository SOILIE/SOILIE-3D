"""Small read-only Blender SDNA reader for native Infinigen landmark audits.

Reads saved matrices, without executing Blender or importing any scene scripts.
This intentionally supports only uncompressed little-endian 64-bit .blend files.
"""
import re
import struct
import hashlib
import io
import json
import math
import tarfile
import gzip


def item_digest(item):
    """Bind landmark evidence to the exact exported assembly and coordinates."""
    values = {key: item[key] for key in ('id', 'transform', 'corners', 'meshParts', 'sourceTags')}
    return hashlib.sha256(json.dumps(values, sort_keys=True, separators=(',', ':')).encode()).hexdigest()


class BlendObjects:
    def __init__(self, data):
        if data[:9] != b'BLENDER-v':
            raise ValueError('Expected an uncompressed little-endian 64-bit blend')
        self.data = data
        self.blocks = []
        position = 12
        while position + 24 <= len(data):
            code, size, address, sdna, count = struct.unpack_from('<4sIQII', data, position)
            position += 24
            self.blocks.append((code, address, sdna, count, memoryview(data)[position:position+size]))
            position += size
            if code == b'ENDB':
                break
        dna = bytes(next(block[4] for block in self.blocks if block[0] == b'DNA1'))
        position = 8  # SDNA + NAME
        def strings():
            nonlocal position
            count = struct.unpack_from('<I', dna, position)[0]
            position += 4
            values = []
            for _ in range(count):
                end = dna.index(b'\0', position)
                values.append(dna[position:end].decode())
                position = end + 1
            position = (position+3)//4*4
            return values
        names = strings()
        assert dna[position:position+4] == b'TYPE'
        position += 4
        types = strings()
        assert dna[position:position+4] == b'TLEN'
        position += 4
        lengths = struct.unpack_from('<'+'H'*len(types), dna, position)
        position = (position+len(types)*2+3)//4*4
        assert dna[position:position+4] == b'STRC'
        position += 4
        count = struct.unpack_from('<I', dna, position)[0]
        position += 4
        self.structures = {}
        self.indices = []
        for _ in range(count):
            type_index, field_count = struct.unpack_from('<HH', dna, position)
            position += 4
            fields, offset = {}, 0
            for _ in range(field_count):
                field_type, field_name = struct.unpack_from('<HH', dna, position)
                position += 4
                name = names[field_name]
                size = 8 if '*' in name else lengths[field_type]
                for extent in re.findall(r'\[(\d+)\]', name):
                    size *= int(extent)
                key = name.lstrip('*').split('[')[0]
                fields[key] = (offset, size, types[field_type])
                offset += size
            if offset != lengths[type_index]:
                raise ValueError('Unexpected SDNA padding')
            self.structures[types[type_index]] = fields
            self.indices.append(types[type_index])

    def field(self, record, kind, name):
        offset, size, _ = self.structures[kind][name]
        return record[offset:offset+size]

    def objects(self):
        result = {}
        for _, address, sdna, _, record in self.blocks:
            if self.indices[sdna] != 'Object':
                continue
            identity = self.field(record, 'Object', 'id')
            name = bytes(self.field(identity, 'ID', 'name')).split(b'\0')[0].decode()[2:]
            # Blender stores matrices by column, including translation column 3.
            matrix = struct.unpack('<16f', self.field(record, 'Object', 'obmat'))
            result[name] = {'address': address,
                            'data': struct.unpack('<Q', self.field(record, 'Object', 'data'))[0],
                            'parent': struct.unpack('<Q', self.field(record, 'Object', 'parent'))[0],
                            'matrix': [[matrix[column*4+row] for column in range(4)] for row in range(4)],
                            'location': list(struct.unpack('<3f', self.field(record, 'Object', 'loc')))}
        return result

    def at(self, address):
        for _, base, _, _, data in self.blocks:
            if base == address:
                return data
        for _, base, _, _, data in self.blocks:
            if base <= address < base+len(data):
                return data[address-base:]
        raise ValueError('Native pointer has no saved block')

    def mesh_vertices(self, mesh_address):
        """Read Blender's saved position attribute, never canonical face tags."""
        mesh = self.at(mesh_address)
        count = struct.unpack('<i', self.field(mesh, 'Mesh', 'totvert'))[0]
        legacy = struct.unpack('<Q', self.field(mesh, 'Mesh', 'mvert'))[0]
        if legacy:
            vertices = self.at(legacy)
            stride = sum(field[1] for field in self.structures['MVert'].values())
            return [struct.unpack('<3f', self.field(vertices[index*stride:], 'MVert', 'co'))
                    for index in range(count)]
        vdata = self.field(mesh, 'Mesh', 'vdata')
        layers_address = struct.unpack('<Q', self.field(vdata, 'CustomData', 'layers'))[0]
        layer_count = struct.unpack('<i', self.field(vdata, 'CustomData', 'totlayer'))[0]
        layers = self.at(layers_address)
        stride = sum(field[1] for field in self.structures['CustomDataLayer'].values())
        for index in range(layer_count):
            layer = layers[index*stride:(index+1)*stride]
            name = bytes(self.field(layer, 'CustomDataLayer', 'name')).split(b'\0')[0]
            if name == b'position':
                address = struct.unpack('<Q', self.field(layer, 'CustomDataLayer', 'data'))[0]
                return list(struct.iter_unpack('<3f', self.at(address)[:count*12]))
        raise ValueError('No saved native position attribute')


def inspect_archive(client, receipt, members, export):
    """Download one bounded native archive into RAM and return small facts only.

    Pillow/towel object origins are actual saved landmarks, not evaluated mesh
    centroids. Parent links, frozen mesh membership, member hashes and the full
    root matrix must agree before a receipt is produced.
    """
    if receipt['bytes'] > 128*1024*1024:
        raise ValueError('Native audit archive exceeds 128 MiB RAM download limit')
    body = client.get_object(Bucket=receipt['bucket'], Key=receipt['key'])['Body']
    try:
        payload = body.read(receipt['bytes']+1)
    finally:
        body.close()
    if len(payload) != receipt['bytes'] or hashlib.sha256(payload).hexdigest() != receipt['sha256']:
        raise ValueError('Native archive differs from frozen receipt')
    with tarfile.open(fileobj=io.BytesIO(payload), mode='r:gz') as archive:
        def read(name):
            member = archive.getmember(name)
            if member.size > 512*1024*1024:
                raise ValueError('Native member exceeds 512 MiB RAM limit')
            data = archive.extractfile(member).read()
            expected = members[name]
            if len(data) != expected['bytes'] or hashlib.sha256(data).hexdigest() != expected['sha256']:
                raise ValueError('Native archive member differs from frozen manifest')
            return data
        objects = BlendObjects(read('native/scene.blend')).objects()
        state = json.loads(read('native/solve_state.json'))['objs']
    findings = []
    for scene in export['scenes']:
        for item in scene['objects']:
            if 'FromGenerator(BedFactory)' not in item.get('sourceTags', []):
                continue
            root_name = state[item['id']]['obj']
            root = objects[root_name]
            if max(abs(a-b) for row, saved in zip(root['matrix'], item['transform'])
                   for a, b in zip(row, saved)) > 1e-5:
                raise ValueError('Native bed matrix differs from frozen exported matrix')
            children = {name: obj for name, obj in objects.items()
                        if obj['parent'] == root['address'] and name in item['meshParts']}
            pillows = {name: obj for name, obj in children.items() if name.startswith('PillowFactory(')}
            towels = {name: obj for name, obj in children.items() if name.startswith('TowelFactory(')}
            if not pillows or not towels:
                continue
            def centre(values):
                return [math.fsum(obj['matrix'][i][3] for obj in values.values())/len(values)
                        for i in range(3)]
            head, foot = centre(pillows), centre(towels)
            direction = [foot[i]-head[i] for i in range(2)]
            length = math.hypot(*direction)
            if length <= 1e-6:
                raise ValueError('Native pillow/towel origins do not distinguish ends')
            vector = [v/length for v in direction]
            local_pillows = [obj['location'][0] for obj in pillows.values()]
            local_towels = [obj['location'][0] for obj in towels.values()]
            findings.append({
                'sceneId': scene['id'], 'objectId': item['id'], 'itemDigest': item_digest(item),
                'rootName': root_name, 'rootMatrix': root['matrix'],
                'pillowNames': list(pillows), 'towelNames': list(towels),
                'pillowOriginsWorld': [obj['matrix'][i][3] for obj in pillows.values() for i in range(3)],
                'towelOriginsWorld': [obj['matrix'][i][3] for obj in towels.values() for i in range(3)],
                'pillowLocalX': local_pillows, 'towelLocalX': local_towels,
                'allPillowsHeadwardOfAllTowels': max(local_pillows) < min(local_towels),
                'observedHeadToFootVector': vector,
                'archiveBucket': receipt['bucket'], 'archiveKey': receipt['key'],
                'archiveBytes': receipt['bytes'], 'archiveSha256': receipt['sha256'],
                'blendSha256': members['native/scene.blend']['sha256'],
                'stateSha256': members['native/solve_state.json']['sha256'],
                'method': 'Native SDNA parent-linked pillow and foot-towel saved object origins',
                'limits': 'Origins, not evaluated mesh centroids. This validates this bed only; '
                          'it does not verify storage, desks, seating or all rooms.'})
    return findings


def inspect_sofa(client, source):
    """Record a native central seat/back profile without reading tagged fronts."""
    def read(receipt):
        if receipt['bytes'] > 128*1024*1024:
            raise ValueError('Native audit input exceeds RAM limit')
        body = client.get_object(Bucket='soilie3d-data', Key=receipt['key'])['Body']
        try:
            data = body.read(receipt['bytes']+1)
        finally:
            body.close()
        if len(data) != receipt['bytes'] or hashlib.sha256(data).hexdigest() != receipt['sha256']:
            raise ValueError('Original recovery input differs from frozen receipt')
        return data
    archive = source['artifacts']['blenderScene']['privateRecovery']
    with gzip.GzipFile(fileobj=io.BytesIO(read(archive))) as compressed:
        native = compressed.read(512*1024*1024+1)
    if len(native) > 512*1024*1024:
        raise ValueError('Native mesh exceeds RAM limit')
    blend = BlendObjects(native)
    objects = blend.objects()
    scene = json.loads(read(source['artifacts']['geometry']['privateRecovery']))['scene']
    findings = []
    for item in scene['objects']:
        if 'FromGenerator(SofaFactory)' not in item.get('sourceTags', []):
            continue
        names = [name for name in item['meshParts'] if name.startswith('SofaFactory(')
                 and '.spawn_asset(' in name]
        if len(names) != 1:
            continue
        obj = objects[names[0]]
        if max(abs(a-b) for row, saved in zip(obj['matrix'], item['transform'])
               for a, b in zip(row, saved)) > 1e-5:
            raise ValueError('Native sofa matrix differs from frozen export')
        vertices = blend.mesh_vertices(obj['data'])
        low = [min(v[i] for v in vertices) for i in range(3)]
        high = [max(v[i] for v in vertices) for i in range(3)]
        central = [v for v in vertices if abs(v[1]-(low[1]+high[1])/2) < (high[1]-low[1])*.25]
        top = [v for v in central if v[2] > low[2]+.8*(high[2]-low[2])]
        if not top:
            continue
        # Keep true sampled extrema, not interpolated or fabricated mesh points.
        profile = []
        for index in range(20):
            band = [v for v in central if index <= (v[0]-low[0])/(high[0]-low[0])*20 < index+1]
            if band:
                profile.append(max(band, key=lambda v: v[2]))
        matrix = obj['matrix']
        world = [[sum(matrix[row][i]*v[i] for i in range(3))+matrix[row][3]
                  for row in range(3)] for v in profile]
        agrees = max(v[0] for v in top) < (low[0]+high[0])/2
        findings.append({
            'sceneId': scene['id'], 'objectId': item['id'], 'itemDigest': item_digest(item),
            'rootName': names[0], 'rootMatrix': matrix,
            'nativeVertexCount': len(vertices), 'nativeLocalBounds': [low, high],
            'centralWidthFraction': .5, 'highBandHeightFraction': .8,
            'highBandVertexCount': len(top), 'highBandLocalXRange': [min(v[0] for v in top), max(v[0] for v in top)],
            'profileLocalPoints': profile, 'profileWorldPoints': world,
            'backHighVerticesEntirelyBehindSeatMidpoint': agrees,
            'archiveBucket': 'soilie3d-data', 'archiveKey': archive['key'],
            'archiveBytes': archive['bytes'], 'archiveSha256': archive['sha256'],
            'blendSha256': hashlib.sha256(native).hexdigest(),
            'method': 'Native saved sofa vertices: central-half-width vertical seat/back profile',
            'landmarkSummary': 'Actual native central seat/back profile places all top-height vertices '
                               'behind the seat-depth midpoint, confirming the tall back is on the '
                               'low-X side and seating faces +X.' if agrees else
                               'Native central seat/back profile does not independently establish +X.',
            'limits': 'Saved mesh vertices, not a rendered image or re-evaluated modifiers. '
                      'Central half-width excludes the side arms; this check covers this sofa only.'})
    return findings


def main():
    import argparse
    import os
    from pathlib import Path
    from serverless.cloud_benchmark.research_storage import ENDPOINT, research_client
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--credentials', required=True)
    inputs = parser.add_mutually_exclusive_group(required=True)
    inputs.add_argument('--room-directory', type=Path)
    inputs.add_argument('--living-source', type=Path)
    args = parser.parse_args()
    os.environ.update(SOILIE_RESEARCH_STORE='r2', SOILIE_R2_ENDPOINT=ENDPOINT,
                      SOILIE_R2_CREDENTIAL_FILE=args.credentials)
    if args.living_source:
        print(json.dumps(inspect_sofa(research_client(), json.loads(args.living_source.read_bytes())), indent=2))
        return
    def load(name):
        return json.loads((args.room_directory / name).read_bytes())
    print(json.dumps(inspect_archive(research_client(), load('archive.json'),
                                    load('archive-members.json'), load('export.json')), indent=2))


if __name__ == '__main__':
    main()

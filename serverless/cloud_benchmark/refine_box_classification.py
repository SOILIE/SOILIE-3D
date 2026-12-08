"""Apply the common wall-mounted target policy to saved box distances.

No generation, geometry, individual distance or AI judgment is changed. This
rebuilds only box aggregations. Native legacy rows need their original archived
scenes because stripped distance rows do not retain instance attachment evidence.
"""
import argparse
from collections import Counter
from pathlib import Path

from serverless.benchmark.box_support import METHOD, reclassify_measurement
from serverless.benchmark.support_policy import MOUNTED, MOUNTED_PREFIXES
from serverless.benchmark.geometry import summarize
from serverless.cloud_benchmark.checkpoint import write_json
from serverless.cloud_benchmark.staged_pilot import read, digest
from serverless.cloud_benchmark.compile_box_support import METHODS


def refine(directory, scenes=None):
    directory = Path(directory)
    payload = read(directory/'box-support-measurements.json')
    old = payload['rooms']
    sources = {}
    if scenes is not None:
        for path in Path(scenes).glob('*.json'):
            raw = path.read_bytes()
            data = read(path)
            scene = data.get('scene', data)
            if scene.get('id') in sources:
                raise ValueError('Duplicate archived source scene')
            sources[scene.get('id')] = (scene, digest(raw))
    corrected = []
    for row in old:
        source = sources.get(row['sceneId'])
        if source and (source[1] != row['geometrySha256'] or digest(source[0]) != row['sourceSceneSha256']):
            raise ValueError('Archived source does not match saved box measurement')
        corrected.append(reclassify_measurement(row, source[0] if source else None))
    payload.update(method=METHOD, methods=METHODS, excludedCategories=sorted(MOUNTED),
                   excludedCategoryPrefixes=list(MOUNTED_PREFIXES), rooms=corrected)
    write_json(directory/'box-support-measurements.json', payload)
    document = read(directory/'comparison.json')
    for room, models in document['boxSupport']['byRoomType'].items():
        for model in models:
            rows = [r for r in payload['rooms'] if r['roomType'] == room and r['model'] == model]
            models[model] = {'n': len(rows), 'metrics': {key: summarize([r[key] for r in rows if r[key] is not None])
                for key in ('gapCm','floorGapCm','objectGapCm','belowFloorCm')},
                'objects': dict(Counter(o['supportKind'] for r in rows for o in r['objects'])),
                'excludedObjects': sum(len(r['excludedObjects']) for r in rows)}
    document['boxSupport'].update(method=METHOD, methods=METHODS,
                                 sha256=digest((directory/'box-support-measurements.json').read_bytes()))
    document.pop('evidenceDigest')
    document['evidenceDigest'] = digest(document)
    write_json(directory/'comparison.json', document)
    inputs = read(directory/'publication-inputs.json')
    inputs['boxSupportSha256'] = document['boxSupport']['sha256']
    write_json(directory/'publication-inputs.json', inputs)
    return {'changedRooms': sum(a['objects'] != b['objects'] for a,b in zip(old,payload['rooms'])),
            'excludedTargets': sum(len(a['objects'])-len(b['objects']) for a,b in zip(old,payload['rooms']))}


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--directory', type=Path, required=True)
    parser.add_argument('--scenes', type=Path, help='Original archived geometry JSON directory, verified against stored hashes')
    print(refine(**vars(parser.parse_args())))

"""Select and publish validated visual backfills for the frozen publication pairs.

This module performs no writes on import or selection. Publication is explicit and
uses immutable objects, byte readback and a conditional catalog update.
"""
from __future__ import annotations

import gzip
import hashlib
import json
from collections import Counter, defaultdict
from dataclasses import dataclass
from pathlib import Path, PurePosixPath

from botocore.exceptions import ClientError
from serverless.benchmark.render_bundle import validate_render_bundle
from serverless.benchmark.stimuli import digest as scene_digest
from serverless.cloud_benchmark.research_storage import DATA_BUCKET

WORK = 'soilie3d-publication-work'
PREFIX = 'files/outputs/2026-10-25/'
MANIFEST_SHA256 = 'b7ae54197e041ec964dd6c1ae2dbfb32a952a103ad58c139cb1d9acac951c4a1'
CONTENT_TYPES = {'.png': 'image/png', '.gif': 'image/gif', '.json': 'application/json', '.csv': 'text/csv; charset=utf-8'}


def sha(data):
    return hashlib.sha256(data).hexdigest()


def encoded(value):
    return json.dumps(value, sort_keys=True, separators=(',', ':'), allow_nan=False).encode()


def get(client, bucket, key):
    with client.get_object(Bucket=bucket, Key=key)['Body'] as body:
        return body.read()


def pinned(client, ref):
    data = get(client, ref['bucket'], ref['key'])
    if len(data) != ref['bytes'] or sha(data) != ref['sha256']:
        raise ValueError('Pinned source bytes differ: ' + ref['key'])
    return data


@dataclass(frozen=True)
class Selection:
    manifest: dict
    rooms: dict
    pairs: dict
    digest: str


def load_selection(client):
    raw = get(client, WORK, PREFIX + 'manifest.json')
    if sha(raw) != MANIFEST_SHA256:
        raise ValueError('Publication manifest changed')
    manifest = json.loads(raw)
    def rows(name):
        return [json.loads(line) for line in gzip.decompress(pinned(client, manifest['indexes'][name])).splitlines()]
    all_rooms = rows('soilie/rooms.jsonl.gz')
    pairs = rows('comparisons/pairs.jsonl.gz')
    by_id = {room['sceneId']: room for room in all_rooms}
    if len(all_rooms) != 10000 or len(by_id) != 10000 or len(pairs) != 480:
        raise ValueError('Unexpected source membership')
    strata = Counter((p['baseline'], p['roomType']) for p in pairs)
    expected = {(b, r): 120 for b in ('layoutgpt', 'infinigen_controlled') for r in ('bedroom', 'living_room')}
    if strata != expected or len({p['pairId'] for p in pairs}) != 480:
        raise ValueError('Unexpected pair strata or duplicate pair IDs')
    grouped = defaultdict(list)
    for pair in pairs:
        room = by_id[pair['soilieScene']]
        if room['sceneSha256'] != pair['soilieDigest'] or room['roomType'] != pair['roomType']:
            raise ValueError('Pair geometry or room type mismatch')
        grouped[room['sceneId']].append(pair)
    if len(grouped) != 385:
        raise ValueError('Unexpected distinct selected room count')
    selected = {k: by_id[k] for k in sorted(grouped)}
    grouped = {k: sorted(grouped[k], key=lambda p: p['pairId']) for k in sorted(grouped)}
    return Selection(manifest, selected, grouped, sha(encoded({'rooms': selected, 'pairs': grouped})))


def load_source(client, room):
    """Return verified native JSON and optional complete verified correction blob."""
    ref = room['native']
    if 'key' in ref:
        data = pinned(client, ref)
    else:
        manifest_data = get(client, ref['bucket'], ref['manifestKey'])
        if sha(manifest_data) != ref['manifestSha256']:
            raise ValueError('Replacement manifest changed')
        item = ref['native']
        data = b''.join(pinned(client, {'bucket': ref['bucket'], **part}) for part in item['chunks'])
        if len(data) != item['bytes'] or sha(data) != item['sha256']:
            raise ValueError('Replacement native bytes differ')
    native = json.loads(data)
    correction = room.get('correction')
    if correction is None:
        return native, None
    blob = get(client, correction['bucket'], correction['blobKey'])
    if sha(blob) != correction['blobSha256']:
        raise ValueError('Correction bytes differ')
    corrected = json.loads(gzip.decompress(blob))
    scene = corrected['result']['canonicalScene']
    if (corrected['sceneId'] != room['sceneId'] or correction['sceneId'] != room['sceneId']
            or correction['canonicalSceneSha256'] != room['sceneSha256']
            or scene_digest(scene) != room['sceneSha256']):
        raise ValueError('Correction canonical scene differs')
    final = corrected['result']['corrected']['stages']['final']
    _same_geometry(scene, final)
    return native, corrected



def _same_geometry(scene, final):
    """Bind the replay stage to the separately pinned canonical scene."""
    import math
    left = {x['id']: x for x in scene['objects']}
    right = {x['id']: x for x in final['objects']}
    if len(left) != len(scene['objects']) or len(right) != len(final['objects']) or left.keys() != right.keys():
        raise ValueError('Corrected geometry inventory differs')
    def near(a, b):
        if isinstance(a, list) and isinstance(b, list):
            return len(a) == len(b) and all(near(x, y) for x, y in zip(a, b))
        return math.isclose(float(a), float(b), rel_tol=1e-5, abs_tol=1e-4)
    if not near(scene['room']['polygon'], final['room']['polygon']) or not near(scene['room']['floorZ'], final['room']['floorZ']):
        raise ValueError('Corrected room geometry differs')
    for name, obj in left.items():
        other = right[name]
        if obj['asset'] != other['asset'] or any(not near(obj[k], other[k]) for k in ('transform', 'corners')):
            raise ValueError('Corrected object geometry differs')

def immutable(client, bucket, key, data, content_type):
    try:
        client.put_object(Bucket=bucket, Key=key, Body=data, IfNoneMatch='*', ContentType=content_type,
                          CacheControl='private,no-store' if bucket == WORK else 'public,max-age=31536000,immutable',
                          Metadata={'sha256': sha(data)})
    except ClientError as exc:
        if exc.response.get('ResponseMetadata', {}).get('HTTPStatusCode') not in (409, 412) and exc.response.get('Error', {}).get('Code') not in ('PreconditionFailed', 'ConditionalRequestConflict'):
            raise
    if get(client, bucket, key) != data:
        raise ValueError('Remote object differs: ' + key)


def merge_catalog(client, keys):
    for _ in range(10):
        result = client.get_object(Bucket=DATA_BUCKET, Key='catalog/files-index.json')
        with result['Body'] as body:
            raw = body.read()
        compressed = result.get('ContentEncoding') == 'gzip' or raw.startswith(b'\x1f\x8b')
        doc = json.loads(gzip.decompress(raw) if compressed else raw)
        if doc.get('schemaVersion') != 1 or not isinstance(doc.get('keys'), list):
            raise ValueError('Unexpected catalog')
        doc['keys'] = sorted(set(doc['keys']) | set(keys))
        data = encoded(doc)
        options = {'ContentEncoding': 'gzip'} if compressed else {}
        if compressed:
            data = gzip.compress(data, mtime=0)
        try:
            client.put_object(Bucket=DATA_BUCKET, Key='catalog/files-index.json', Body=data,
                              IfMatch=result['ETag'], ContentType='application/json', CacheControl='no-cache', **options)
        except ClientError as exc:
            if exc.response.get('ResponseMetadata', {}).get('HTTPStatusCode') in (409, 412) or exc.response.get('Error', {}).get('Code') in ('PreconditionFailed', 'ConditionalRequestConflict'):
                continue
            raise
        verify = get(client, DATA_BUCKET, 'catalog/files-index.json')
        current = json.loads(gzip.decompress(verify) if verify.startswith(b'\x1f\x8b') else verify)
        if not set(keys) <= set(current['keys']):
            raise ValueError('Catalog readback missing keys')
        return
    raise RuntimeError('Catalog changed repeatedly; retry publication')


def publish_room(client, selection, scene_id, bundle_path, capture, provenance):
    """Validate and publish a selected scene; retrying identical bytes is safe."""
    room = selection.rooms[scene_id]
    selection_bytes = encoded({'rooms': selection.rooms, 'pairs': selection.pairs})
    if sha(selection_bytes) != selection.digest:
        raise ValueError('Selection changed after loading')
    native, correction = load_source(client, room)
    final = native['stages']['final'] if correction is None else correction['result']['corrected']['stages']['final']
    proof = capture['stages']['final']
    validation = validate_render_bundle(bundle_path, final, geometry_proof=proof)
    public = room['public']
    folder = str(PurePosixPath(public['json']).parent) + '/render/'
    if public['bucket'] != DATA_BUCKET or not folder.startswith(PREFIX + 'soilie/') or folder.split('/')[-3] != public['roomId']:
        raise ValueError('Unexpected public room path')
    root = Path(bundle_path)
    files = []
    for path in sorted(root.iterdir()):
        data = path.read_bytes()
        files.append({'key': folder + path.name, 'sha256': sha(data), 'bytes': len(data)})
    evidence = {'kind': 'post-generation-visual-backfill-v1', 'selectionSha256': selection.digest,
                'sceneId': scene_id, 'sceneSha256': room['sceneSha256'], 'pairIds': [p['pairId'] for p in selection.pairs[scene_id]],
                'native': room['native'], 'correction': room.get('correction'), 'capture': capture,
                'provenance': provenance, 'validation': validation, 'renderFiles': files}
    record = encoded(evidence)
    receipt_key = PREFIX + 'render-verification/' + public['roomId'] + '/' + sha(record) + '.json'
    ref = selection.manifest['publicRoomCatalogAtPreparation']
    snapshot = PREFIX + 'verification/catalog-snapshots/' + ref['sha256'] + '.bin'
    immutable(client, WORK, PREFIX + 'render-verification/selections/' + selection.digest + '.json',
              selection_bytes, 'application/json')
    live = get(client, DATA_BUCKET, ref['key'])
    if len(live) == ref['bytes'] and sha(live) == ref['sha256']:
        immutable(client, WORK, snapshot, live, 'application/octet-stream')
    elif sha(get(client, WORK, snapshot)) != ref['sha256']:
        raise ValueError('Preparation catalog backup unavailable')
    for entry in files:
        path = root / PurePosixPath(entry['key']).name
        data = path.read_bytes()
        if len(data) != entry['bytes'] or sha(data) != entry['sha256']:
            raise ValueError('Local bundle changed during publication')
        immutable(client, DATA_BUCKET, entry['key'], data, CONTENT_TYPES[path.suffix])
    immutable(client, WORK, receipt_key, record, 'application/json')
    merge_catalog(client, [x['key'] for x in files])
    return {'receiptKey': receipt_key, 'files': files, 'selectionSha256': selection.digest}


def completed_receipt(client, selection, scene_id, *, repair_catalog=False):
    """Return a fully verified prior receipt, or None if no checkpoint exists."""
    room = selection.rooms[scene_id]
    prefix = PREFIX + 'render-verification/' + room['public']['roomId'] + '/'
    for page in client.get_paginator('list_objects_v2').paginate(Bucket=WORK, Prefix=prefix):
        for item in page.get('Contents', []):
            key = item['Key']
            raw = get(client, WORK, key)
            if not key.endswith('/' + sha(raw) + '.json'):
                raise ValueError('Receipt key does not match contents')
            receipt = json.loads(raw)
            if receipt.get('selectionSha256') != selection.digest:
                continue
            if receipt.get('sceneId') != scene_id or receipt.get('sceneSha256') != room['sceneSha256']:
                raise ValueError('Receipt scene mismatch')
            folder = str(PurePosixPath(room['public']['json']).parent) + '/render/'
            files = receipt['renderFiles']
            if not files or len({f['key'] for f in files}) != len(files):
                raise ValueError('Invalid receipt file inventory')
            for entry in files:
                if not entry['key'].startswith(folder) or '/' in entry['key'][len(folder):]:
                    raise ValueError('Receipt file escaped room')
                data = get(client, DATA_BUCKET, entry['key'])
                if len(data) != entry['bytes'] or sha(data) != entry['sha256']:
                    raise ValueError('Published file differs')
            raw_catalog = get(client, DATA_BUCKET, 'catalog/files-index.json')
            catalog = json.loads(gzip.decompress(raw_catalog) if raw_catalog.startswith(b'\x1f\x8b') else raw_catalog)
            keys = {f['key'] for f in files}
            if not keys <= set(catalog['keys']):
                if not repair_catalog:
                    continue
                # A crash between the durable receipt and the final index update
                # needs only a catalog merge. The bytes were verified above.
                merge_catalog(client, keys)
            return {'receiptKey': key, 'files': files, 'selectionSha256': selection.digest}
    return None

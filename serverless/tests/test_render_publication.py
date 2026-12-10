import gzip
import io
import json
from pathlib import Path

import tempfile
import unittest
from unittest.mock import patch
from botocore.exceptions import ClientError
from serverless.cloud_benchmark import render_publication as rp


class MemoryR2:
    def __init__(self):
        self.objects = {}
        self.conflicts = 0

    def get_object(self, Bucket, Key):
        data = self.objects[(Bucket, Key)]
        return {'Body': io.BytesIO(data), 'ETag': rp.sha(data)}

    def get_paginator(self, method):
        assert method == 'list_objects_v2'
        return self

    def paginate(self, Bucket, Prefix):
        yield {'Contents': [{'Key': key} for bucket, key in self.objects
                            if bucket == Bucket and key.startswith(Prefix)]}

    def put_object(self, Bucket, Key, Body, **kwargs):
        existing = self.objects.get((Bucket, Key))
        if self.conflicts and Key == 'catalog/files-index.json':
            self.conflicts -= 1
            raise ClientError({'Error': {'Code': 'PreconditionFailed'}, 'ResponseMetadata': {'HTTPStatusCode': 412}}, 'PutObject')
        if (kwargs.get('IfNoneMatch') == '*' and existing is not None) or ('IfMatch' in kwargs and (existing is None or rp.sha(existing) != kwargs['IfMatch'])):
            raise ClientError({'Error': {'Code': 'PreconditionFailed'}, 'ResponseMetadata': {'HTTPStatusCode': 412}}, 'PutObject')
        self.objects[(Bucket, Key)] = bytes(Body)


def ref(bucket, key, data):
    return {'bucket': bucket, 'key': key, 'bytes': len(data), 'sha256': rp.sha(data)}


class RenderPublicationTests(unittest.TestCase):
    def test_native_chunks_and_tamper(self):
        c = MemoryR2()
        native = b'{"stages":{}}'
        manifest = b'{}'
        c.objects[('work', 'manifest')] = manifest
        c.objects[('work', 'one')] = native[:5]
        c.objects[('work', 'two')] = native[5:]
        item = {'bytes': len(native), 'sha256': rp.sha(native), 'chunks': [ref('work', 'one', native[:5]), ref('work', 'two', native[5:])]}
        room = {'native': {'bucket': 'work', 'manifestKey': 'manifest', 'manifestSha256': rp.sha(manifest), 'native': item}}
        assert rp.load_source(c, room) == ({'stages': {}}, None)
        c.objects[('work', 'one')] = b'wrong'
        with self.assertRaisesRegex(ValueError, 'Pinned source'):
            rp.load_source(c, room)


    def test_corrected_canonical_digest_is_checked(self):
        c = MemoryR2()
        native = b'{}'
        scene = {'id': 'x', 'room': {'polygon': [[0, 0], [1, 0], [0, 1]], 'floorZ': 0}, 'objects': [{'id': 'bed', 'asset': 'bed', 'transform': [[1]], 'corners': [[1]]}]}
        original = {'room': scene['room'], 'objects': [{'id': 'bed', 'asset': 'bed', 'transform': [[9]], 'corners': [[9]]}]}
        blob = gzip.compress(json.dumps({'sceneId': 'x', 'result': {'canonicalScene': scene, 'archivedStages': {'final': original}, 'corrected': {'stages': {'final': scene}}}}).encode())
        c.objects[('private', 'native')] = native
        c.objects[('work', 'correction')] = blob
        digest = rp.scene_digest(scene)
        room = {'sceneId': 'x', 'sceneSha256': digest, 'native': ref('private', 'native', native),
                'correction': {'bucket': 'work', 'blobKey': 'correction', 'blobSha256': rp.sha(blob), 'sceneId': 'x', 'canonicalSceneSha256': digest}}
        assert rp.load_source(c, room)[1]['result']['canonicalScene'] == scene
        room['sceneSha256'] = '0' * 64
        with self.assertRaisesRegex(ValueError, 'canonical'):
            rp.load_source(c, room)


    def test_catalog_retry_preserves_concurrent_keys(self):
        c = MemoryR2()
        c.objects[(rp.DATA_BUCKET, 'catalog/files-index.json')] = rp.encoded({'schemaVersion': 1, 'keys': ['old']})
        c.conflicts = 2
        rp.merge_catalog(c, ['new'])
        assert json.loads(c.objects[(rp.DATA_BUCKET, 'catalog/files-index.json')])['keys'] == ['new', 'old']


    def test_immutable_detects_conflicting_existing_bytes(self):
        c = MemoryR2()
        rp.immutable(c, 'bucket', 'key', b'first', 'text/plain')
        rp.immutable(c, 'bucket', 'key', b'first', 'text/plain')
        with self.assertRaisesRegex(ValueError, 'Remote object differs'):
            rp.immutable(c, 'bucket', 'key', b'other', 'text/plain')

    def test_publication_uses_corrected_geometry_and_rejects_unselected(self):
        tmp_path = Path(self.enterContext(tempfile.TemporaryDirectory(dir=Path(__file__).resolve().parents[2] / '.codex')))
        c = MemoryR2()
        catalog = rp.encoded({'schemaVersion': 1, 'keys': ['existing']})
        c.objects[(rp.DATA_BUCKET, 'catalog/files-index.json')] = catalog
        original, corrected = {'label': 'old'}, {'label': 'corrected'}
        self.enterContext(patch.object(rp, 'load_source', lambda *_: ({'stages': {'final': original}}, {'result': {'corrected': {'stages': {'final': corrected}}}})))
        calls = []
        self.enterContext(patch.object(rp, 'validate_render_bundle', lambda path, final, geometry_proof: calls.append(final) or {'stem': 'room'}))
        (tmp_path / 'room.png').write_bytes(b'png')
        room = {'sceneId': 'selected', 'sceneSha256': 'abc', 'native': {}, 'public': {'bucket': rp.DATA_BUCKET, 'roomId': 'opaque', 'json': rp.PREFIX + 'soilie/plan/opaque/scene.json'}}
        rooms, pairs = {'selected': room}, {'selected': [{'pairId': 'pair'}]}
        selection = rp.Selection({'publicRoomCatalogAtPreparation': ref(rp.DATA_BUCKET, 'catalog/files-index.json', catalog)}, rooms, pairs, rp.sha(rp.encoded({'rooms': rooms, 'pairs': pairs})))
        with self.assertRaises(KeyError):
            rp.publish_room(c, selection, 'unselected', tmp_path, {'stages': {'final': corrected}}, {})
        result = rp.publish_room(c, selection, 'selected', tmp_path, {'stages': {'final': corrected}}, {'runtime': 'qualified'})
        assert calls == [corrected]
        assert result['receiptKey'].startswith(rp.PREFIX + 'render-verification/opaque/')
        assert json.loads(c.objects[(rp.DATA_BUCKET, 'catalog/files-index.json')])['keys'][0] == 'existing'
        assert c.objects[(rp.WORK, rp.PREFIX + 'verification/catalog-snapshots/' + rp.sha(catalog) + '.bin')] == catalog
        # Recover a crash after the durable receipt but before indexing the files.
        c.objects[(rp.DATA_BUCKET, 'catalog/files-index.json')] = catalog
        self.assertIsNone(rp.completed_receipt(c, selection, 'selected'))
        self.assertEqual(rp.completed_receipt(c, selection, 'selected', repair_catalog=True), result)
        self.assertEqual(rp.completed_receipt(c, selection, 'selected'), result)

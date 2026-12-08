"""Independent source-frame checks must survive deliberately wrong arrows."""
import copy
import json
import hashlib
import io
import tarfile
import unittest

from serverless.benchmark.import_layoutgpt import normalize
from serverless.cloud_benchmark.front_layoutgpt import SourceLookup, source_evidence, cache_document, extract_archive_sources


class LayoutGPTSourceTests(unittest.TestCase):
    def scene(self, angle=37):
        return normalize({'prompt': 'max length 256px, max width 256px', 'object_list': [
            ['double_bed', dict(left=100, top=100, depth=20, length=80, width=100, height=40, orientation=angle)]]},
            'bedroom', 0, 'fixture')

    def test_does_not_echo_annotation_and_handles_oblique_yaw(self):
        scene = self.scene()
        obj = scene['objects'][0]
        obj['frontDirection'] = [123, 456]
        result = source_evidence(scene, obj)
        self.assertAlmostEqual(37, result['reconstructedOrientationDegrees'])
        self.assertFalse(result['meshLandmarkVerified'])
        del obj['frontDirection']
        self.assertEqual(result, source_evidence(scene, obj))

    def test_rejects_unknown_provenance_or_reordered_corners(self):
        scene = self.scene()
        scene['provenance']['commit'] = 'unknown'
        self.assertIsNone(source_evidence(scene, scene['objects'][0])['vector'])
        scene = self.scene()
        scene['objects'][0]['corners'][0], scene['objects'][0]['corners'][4] = scene['objects'][0]['corners'][4], scene['objects'][0]['corners'][0]
        self.assertIsNone(source_evidence(scene, scene['objects'][0])['vector'])

    def test_original_response_is_hash_bound_and_geometry_checked(self):
        scene = self.scene()
        box = dict(left=100, top=100, depth=20, length=80, width=100, height=40, orientation=397)
        raw = json.dumps({'choices': [{'message': {'content': 'original'}}]}).encode()
        lookup = SourceLookup()
        lookup.add_response(raw, lambda text, unit: ('double_bed', box))
        scene['provenance']['responseSha256'] = next(iter(lookup.responses))
        result = source_evidence(scene, scene['objects'][0], lookup)
        self.assertEqual(397, result['sourceOrientationDegrees'])
        self.assertEqual('original-prediction', result['evidenceKind'])
        changed = copy.deepcopy(scene)
        changed['objects'][0]['corners'][0][0] += 1
        self.assertIsNone(source_evidence(changed, changed['objects'][0], lookup)['vector'])

    def test_released_source_requires_pinned_checksum(self):
        with self.assertRaises(ValueError):
            SourceLookup().add_released(b'[]', 'bedroom')

    def test_small_cache_preserves_original_yaw_and_rejects_changed_geometry(self):
        scene = self.scene()
        box = dict(left=100, top=100, depth=20, length=80, width=100, height=40, orientation=37)
        raw = json.dumps({'choices': [{'message': {'content': 'original'}}]}).encode()
        source = SourceLookup()
        source.add_response(raw, lambda text, unit: ('double_bed', box))
        scene['provenance']['responseSha256'] = hashlib.sha256(raw).hexdigest()
        cache = json.dumps(cache_document([scene], source, {})).encode()
        lookup = SourceLookup()
        lookup.add_cache(cache, hashlib.sha256(cache).hexdigest())
        self.assertEqual(37, source_evidence(scene, scene['objects'][0], lookup)['sourceOrientationDegrees'])
        scene['objects'][0]['corners'][0][0] += 1
        self.assertIsNone(source_evidence(scene, scene['objects'][0], lookup)['vector'])
        with self.assertRaises(ValueError):
            SourceLookup().add_cache(cache, '0'*64)

    def test_archive_read_is_verified_and_never_extracts_paths(self):
        raw = json.dumps({'choices': [{'message': {'content': 'original'}}]}).encode()
        buffer = io.BytesIO()
        with tarfile.open(fileobj=buffer, mode='w:gz') as archive:
            member = tarfile.TarInfo('../../responses/one.json')
            member.size = len(raw)
            archive.addfile(member, io.BytesIO(raw))
        payload = buffer.getvalue()
        lookup = SourceLookup()
        parser = lambda text, unit: ('chair', {'orientation': 12})
        self.assertEqual(1, extract_archive_sources(io.BytesIO(payload), hashlib.sha256(payload).hexdigest(),
            lookup, {hashlib.sha256(raw).hexdigest()}, parser))
        with self.assertRaises(ValueError):
            extract_archive_sources(io.BytesIO(payload), '0'*64, SourceLookup(), set(), parser)


if __name__ == '__main__':
    unittest.main()

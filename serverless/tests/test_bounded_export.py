"""Regression checks for linked identity, bounded reads and honest finalization."""
import io
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from serverless.cloud_benchmark import bounded_export as b


def task(identity, platform, seed):
    return {'id': identity, 'platform': platform,
            'request': {'seed': seed, 'roomType': 'bedroom', 'objectCount': 3}}


def attempt(item, plan, state='complete', number=1):
    return {'requestId': item['id'], 'request': item['request'], 'planSha256': plan,
            'status': state, 'attempt': number, 'artifact': item['id'] + '.json', 'sha256': 'a' * 64}


class LinkedIdentityTests(unittest.TestCase):
    def setUp(self):
        self.local = task('local-1', 'local', 1)
        self.old = task('cloud-1', 'lambda', 2)
        self.repaired = task('cloud-2', 'lambda', 3)
        self.plans = [{'planSha256': 'local', 'requests': [self.local]},
                      {'planSha256': 'old', 'requests': [self.old, self.repaired]},
                      {'planSha256': 'repair', 'requests': [self.repaired]}]
        self.sources = [(name, Path(name), plan, platform) for name, plan, platform in
                        zip(('local', 'lambda-original', 'lambda-repaired'), self.plans,
                            ('local', 'lambda', 'lambda'))]
        self.rows = [[attempt(self.local, 'local')],
                     [attempt(self.old, 'old'), attempt(self.repaired, 'old', 'failed')],
                     [attempt(self.repaired, 'repair')]]

    def inventory(self):
        with patch.object(b.a, 'attempt_rows', side_effect=self.rows):
            return b.inventory(self.sources, [self.local, self.old, self.repaired])

    def test_repair_retains_failed_original_attempt_and_each_runtime(self):
        jobs = self.inventory()
        self.assertEqual(['local', 'lambda-original', 'lambda-original', 'lambda-repaired'],
                         [job[0] for job in jobs])
        self.assertEqual(3, sum(job[-1]['status'] == 'complete' for job in jobs))
        self.assertEqual(1, sum(job[-1]['status'] == 'failed' for job in jobs))

    def test_duplicate_success_across_segments_is_rejected(self):
        self.rows[1][1]['status'] = 'complete'
        with self.assertRaisesRegex(ValueError, 'more than one successful'):
            self.inventory()

    def test_missing_room_and_uncertain_attempt_cannot_be_finalized(self):
        self.rows[2] = []
        with self.assertRaisesRegex(ValueError, 'Every frozen request'):
            self.inventory()
        self.rows[2] = [attempt(self.repaired, 'repair', 'unknown')]
        with self.assertRaisesRegex(ValueError, 'uncertain'):
            self.inventory()

    def test_cross_platform_seed_reuse_is_rejected(self):
        self.repaired['request']['seed'] = self.local['request']['seed']
        with self.assertRaisesRegex(ValueError, 'overlapping seeds'):
            self.inventory()

    def test_request_tamper_is_rejected_before_artifact_read(self):
        self.rows[2][0]['request'] = {**self.repaired['request'], 'objectCount': 4}
        with self.assertRaisesRegex(ValueError, 'frozen source request'):
            self.inventory()


class BoundedReadTests(unittest.TestCase):
    def test_wsl_path_resolution_preserves_records_and_native_paths(self):
        original = '/mnt/c/Users/mike/Documents/AppDev/SOILIE-3D/plan.json'
        self.assertEqual('C:/Users/mike/Documents/AppDev/SOILIE-3D/plan.json',
                         b.native_recorded_path(original, windows=True))
        self.assertEqual(original, b.native_recorded_path(original, windows=False))
        self.assertEqual('D:/project/plan.json', b.native_recorded_path('D:/project/plan.json', windows=True))
        self.assertEqual('/home/mike/plan.json', b.native_recorded_path('/home/mike/plan.json', windows=True))

    def test_oversized_body_stops_after_limit_plus_one(self):
        body = io.BytesIO(b'x' * 100)
        with self.assertRaisesRegex(ValueError, 'memory bound'):
            b._LimitedBody(body, 8).read()
        self.assertEqual(9, body.tell())

    def test_content_length_rejection_closes_stream_without_reading(self):
        body = io.BytesIO(b'x' * 100)
        class Client:
            def get_object(self, **kwargs):
                return {'ContentLength': 100, 'Body': body}
        with self.assertRaisesRegex(ValueError, 'memory bound'):
            b._LimitedClient(Client(), 8).get_object(Bucket='test', Key='test')
        self.assertTrue(body.closed)

    def test_map_does_not_eagerly_consume_the_entire_input(self):
        consumed = []
        def items():
            for value in range(20):
                consumed.append(value)
                yield value
        results = b.bounded_map(lambda value: value * 2, items(), 3)
        self.assertEqual(0, next(results))
        self.assertEqual([0, 1, 2], consumed)
        self.assertEqual(list(range(2, 40, 2)), list(results))


class FinalizationTests(unittest.TestCase):
    def test_quality_failure_is_retained_without_passing_readiness(self):
        parent = Path('.codex/tests')
        parent.mkdir(parents=True, exist_ok=True)
        with tempfile.TemporaryDirectory(prefix='bounded-export-quality-', dir=parent) as temporary:
            folder = Path(temporary)
            source = folder / 'source'
            source.mkdir()
            (source / 'plan.json').write_text('{}')
            (source / 'local-ledger.json').write_text('{}')
            item = task('one', 'local', 1)
            plan = {'planSha256': 'source', 'requests': [item], 'configuration': {}, 'timingPolicy': {}}
            sources = [('local', source, plan, 'local')]
            output = folder / 'output'
            record = {'requestId': 'one', 'platform': 'local', 'segment': 'local',
                      'request': item['request'], 'qualityPassed': False, 'qualityIssue': 'bad support',
                      'timing': {'generationSeconds': 2, 'wallSeconds': 3, 'observationSeconds': 1}}
            with patch.object(b, 'linked_sources', return_value=(sources, [item])), \
                    patch.object(b.a, 'attempt_rows', return_value=[attempt(item, 'source')]), \
                    patch.object(b.evidence_store, '_client', return_value=object()), \
                    patch.object(b, 'process_attempt', return_value=({'retained': True}, record)):
                manifest = b.export(source, output, workers=1)
            self.assertTrue(manifest['complete'])
            self.assertFalse(manifest['qualityPassed'])
            self.assertFalse(manifest['reviewApproved'])
            self.assertEqual(1, manifest['counts']['rooms'])
            self.assertEqual('bad support', manifest['qualityIssues'][0]['issue'])
            self.assertEqual(record, json.loads((output / 'rooms.jsonl').read_text()))
            self.assertEqual(0, manifest['storagePolicy']['rawArtifactsPersisted'])
            self.assertEqual('local', manifest['timingBySegmentAndRoom'][0]['segment'])
            self.assertEqual(manifest['files']['rooms.jsonl']['sha256'], b.a.file_digest(output / 'rooms.jsonl'))

    def test_failed_read_never_leaves_a_complete_manifest(self):
        parent = Path('.codex/tests')
        parent.mkdir(parents=True, exist_ok=True)
        with tempfile.TemporaryDirectory(prefix='bounded-export-', dir=parent) as temporary:
            folder = Path(temporary)
            source = folder / 'source'
            source.mkdir()
            (source / 'plan.json').write_text('{}')
            (source / 'local-ledger.json').write_text('{}')
            item = task('one', 'local', 1)
            plan = {'planSha256': 'source', 'requests': [item], 'configuration': {}, 'timingPolicy': {}}
            sources = [('local', source, plan, 'local')]
            output = folder / 'output'
            with patch.object(b, 'linked_sources', return_value=(sources, [item])), \
                    patch.object(b.a, 'attempt_rows', return_value=[attempt(item, 'source')]), \
                    patch.object(b.evidence_store, '_client', return_value=object()), \
                    patch.object(b, 'process_attempt', side_effect=ValueError('checksum mismatch')):
                with self.assertRaisesRegex(ValueError, 'checksum mismatch'):
                    b.export(source, output, workers=1)
            self.assertFalse((output / 'manifest.json').exists())
            failure = json.loads((output / 'failure.json').read_text())
            self.assertFalse(failure['complete'])
            self.assertIn('checksum mismatch', failure['message'])
            self.assertEqual({}, failure['counts'])
            self.assertTrue((output / 'attempts.partial.jsonl').exists())
            with self.assertRaisesRegex(ValueError, 'new export directory'):
                b.export(source, output)


if __name__ == '__main__':
    unittest.main()

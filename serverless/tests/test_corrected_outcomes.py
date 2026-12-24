import copy
import json
from pathlib import Path
import unittest
from unittest.mock import patch

from serverless.cloud_benchmark.authoritative import allocation, digest, load_plan, pending_tasks, PLATFORMS
from serverless.cloud_benchmark.corrected_outcomes import (
    reconcile, reconcile_publication, verify_measured_rows, validated_artifact_outcome,
    native_local_failure_metadata, compile_corrected_measurements,
)


def outcome(task, state='complete'):
    row = {'requestId': task['id'], 'platform': task['platform'],
           'request': task['request'], 'scope': 'primary', 'outcome': state,
           'planSha256': 'a' * 64, 'sourceSha256': 'b' * 64}
    if state == 'complete':
        row.update(sceneId=task['id'], generationSeconds=2.0)
    return row


class CorrectedOutcomeTests(unittest.TestCase):
    def test_local_half_uses_exact_mixed_seeds_and_refuses_unreconciled_attempts(self):
        mixed = allocation(8, 'authoritative', PLATFORMS)
        local = [task for task in mixed if task['platform'] == 'local']
        plan = {'schemaVersion': 1, 'platforms': ['local'], 'phase': 'authoritative',
                'maxObjectCount': 8, 'requests': local, 'mixedAllocationSha256': digest(mixed),
                'configuration': {'publicRunNamespace': 'plan-sha256-v1'},
                'cloudParity': {'status': 'deferred'}}
        plan['planSha256'] = digest(plan)
        with patch('serverless.cloud_benchmark.authoritative.read', return_value=plan):
            self.assertEqual(plan, load_plan(Path('unused'), verify_runtime=False))
        drift = copy.deepcopy(plan)
        drift['requests'] = allocation(8, 'authoritative', ('local',))
        del drift['planSha256']
        drift['planSha256'] = digest(drift)
        with patch('serverless.cloud_benchmark.authoritative.read', return_value=drift):
            with self.assertRaisesRegex(ValueError, 'fixed allocation'):
                load_plan(Path('unused'), verify_runtime=False)
        self.assertFalse({task['request']['seed'] for task in local}
                         & {task['request']['seed'] for task in mixed if task['platform'] == 'lambda'})
        first = {'requestId': local[0]['id'], 'status': 'complete'}
        failed = {'requestId': local[1]['id'], 'status': 'failed',
                  **native_local_failure_metadata({'status':'failed','errorCode':'TIMEOUT','wallSeconds':900.1})}
        self.assertEqual(local[2:], pending_tasks(plan, 'local', [first, failed]))
        with self.assertRaises(ValueError):
            pending_tasks(plan, 'local', [first, dict(failed, terminalFailure=None)])
        with self.assertRaises(ValueError):
            pending_tasks(plan, 'local', [first, failed], [local[1]['id']])
        self.assertEqual({}, native_local_failure_metadata(
            {'status':'failed','errorCode':'TIMEOUT','wallSeconds':1}))

    def test_validated_native_outcomes_drop_failed_latency_and_geometry(self):
        task = allocation(8, 'authoritative', PLATFORMS)[0]
        plan = {'planSha256': 'a' * 64}
        receipt = {'planSha256': plan['planSha256'], 'requestId': task['id'],
                   'request': task['request'], 'sha256': 'b' * 64, 'status': 'failed'}
        row = {'status': 'failed', 'errorCode': 'TIMEOUT', 'generationSeconds': 899}
        with patch('serverless.cloud_benchmark.corrected_outcomes.validate_artifact',
                   side_effect=lambda artifact, *_: artifact):
            with self.assertRaises(ValueError):
                validated_artifact_outcome(task, plan, receipt, row)
            result = validated_artifact_outcome(task, plan, dict(receipt,
                terminalFailure='native-placement-timeout'), row)
            self.assertEqual('native-placement-timeout', result['outcome'])
            self.assertNotIn('generationSeconds', result)
            self.assertNotIn('sceneId', result)
            refusal = 'Mesh-facing solver repeated a geometric state: fixture'
            row['errorCode'] = 'GENERATION_FAILED'
            result = validated_artifact_outcome(task, plan, dict(receipt, modelFailure=refusal),
                                                 row, model_failure=refusal)
            self.assertEqual('native-geometry-refusal', result['outcome'])
            with self.assertRaises(ValueError):
                validated_artifact_outcome(task, plan, receipt, row, model_failure=refusal)

    def test_terminal_failures_settle_attempts_without_measurements(self):
        tasks = allocation(8, 'authoritative', PLATFORMS)[:4]
        settled = [outcome(tasks[0]), outcome(tasks[1], 'native-placement-timeout'),
                   outcome(tasks[2], 'native-geometry-refusal'), outcome(tasks[3])]
        result = reconcile(tasks, settled)
        self.assertEqual(4, result['attemptCount'])
        self.assertEqual(2, result['sceneCount'])
        self.assertEqual({'native-geometry-refusal': 1, 'native-placement-timeout': 1},
                         result['failureCounts'])
        with self.assertRaisesRegex(ValueError, 'Missing frozen'):
            reconcile(tasks, settled[:-1])
        for invalid in (dict(settled[1], generationSeconds=900),
                        dict(settled[1], sceneId='fabricated'),
                        dict(settled[1], scope='diagnostic'),
                        dict(settled[1], outcome='unknown'),
                        dict(settled[1], sourceSha256='not-a-digest'),
                        dict(settled[1], request=dict(tasks[1]['request'], seed=99))):
            with self.assertRaises(ValueError):
                reconcile(tasks, [settled[0], invalid, *settled[2:]])
        with self.assertRaisesRegex(ValueError, 'duplicate'):
            reconcile(tasks, [settled[0], *settled])

    def test_full_publication_uses_exact_mixed_seeds_and_all_successes_only(self):
        tasks = allocation(8, 'authoritative', PLATFORMS)
        self.assertEqual(10000, len(tasks))
        rows = [outcome(task) for task in tasks]
        rows[2] = outcome(tasks[2], 'native-placement-timeout')
        rows[3] = outcome(tasks[3], 'native-geometry-refusal')
        ledger = reconcile_publication(rows)
        self.assertEqual(9998, ledger['sceneCount'])
        measured = [{'scene': {'id': row['sceneId'], 'model': 'soilie',
                               'roomType': row['request']['roomType']}}
                    for row in rows if row['outcome'] == 'complete']
        self.assertEqual(ledger, verify_measured_rows(ledger, measured))
        with self.assertRaises(ValueError):
            verify_measured_rows(ledger, measured[:-1])
        with self.assertRaises(ValueError):
            verify_measured_rows(ledger, measured + [{'scene': {'id': tasks[2]['id'],
                'model': 'soilie', 'roomType': tasks[2]['request']['roomType']}}])
        forged = copy.deepcopy(ledger)
        forged['sceneCount'] = 10000
        with self.assertRaises(ValueError):
            verify_measured_rows(forged, measured)
        local_only = allocation(8, 'authoritative', ('local',))
        altered = copy.deepcopy(rows)
        altered[4]['request'] = local_only[2]['request']
        with self.assertRaises(ValueError):
            reconcile_publication(altered)

    def test_compiler_never_measures_failed_originals(self):
        tasks = allocation(8, 'authoritative', PLATFORMS)
        originals = [outcome(task) for task in tasks]
        originals[2] = outcome(tasks[2], 'native-placement-timeout')
        originals[3] = outcome(tasks[3], 'native-geometry-refusal')
        pairs = [(row, {'id': row['sceneId'], 'model':'soilie',
                       'roomType': row['request']['roomType']}
                  if row['outcome'] == 'complete' else None) for row in originals]
        baseline = json.dumps({'rows': [
            {'scene': {'id':f'{model}-{room}-{index}', 'model':model, 'roomType':room}, 'metrics':{}}
            for model in ('layoutgpt','infinigen_controlled')
            for room in ('bedroom','living_room') for index in range(120)
        ]}).encode()
        with patch('serverless.benchmark.publish_comparison.attach_front_directions',
                   side_effect=lambda final: final), patch('serverless.benchmark.geometry.measure',
                   return_value={}) as measure:
            cohort, raw = compile_corrected_measurements(
                (pair for pair in pairs if pair[0]['platform']=='local'),
                (pair for pair in pairs if pair[0]['platform']=='lambda'), baseline)
            self.assertEqual(9998, measure.call_count)
            self.assertEqual(9998, cohort['soilieScenes'])
            self.assertEqual(10000, cohort['outcomeLedger']['attemptCount'])
            self.assertEqual(10478, len(json.loads(raw)['rows']))

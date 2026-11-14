from copy import deepcopy
from contextlib import ExitStack
from types import SimpleNamespace
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import MagicMock, patch

from serverless.cloud_benchmark import authoritative as a
from serverless.cloud_benchmark import repair_parity as p


class RepairParityTests(unittest.TestCase):
    def setUp(self):
        self.temp = TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.base = Path(self.temp.name)
        self.root = self.base / 'parity'
        self.root.mkdir()
        self.parent_root = self.base / 'parent'
        self.parent_root.mkdir()
        tasks = []
        self.parent_attempts = []
        for i, (room, count) in enumerate((r, c) for r in a.ROOMS for c in range(3, 9)):
            task = {'id': f'lambda-{room}-{count}', 'platform': 'lambda',
                    'request': {'seed': 2000 + i, 'roomType': room, 'objectCount': count}}
            tasks.append(task)
            self.parent_attempts.append({'planSha256': 'old', 'requestId': task['id'],
                                         'request': task['request'], 'status': 'complete', 'sha256': f'old-{i}'})
        self.parent = {'planSha256': 'old', 'requests': tasks}
        self.snapshot = {'sourceCommit': 'new-commit', 'provenanceSha256': 'new-provenance'}
        self.config = {'function': 'benchmark:4', 'image': 'example@sha256:abc', 'runtimeSnapshot': self.snapshot,
                       'outputArchive': {'publicPrefix': 'not-qualification'}, 'publicRunNamespace': 'plan-sha256-v1'}
        self.child = {'parent': {'root': str(self.parent_root)}, 'configuration': self.config,
                      'bridge': {'sha256': 'bridge'}, 'parity': {'root': str(self.root)}}
        # The campaign scope is exercised separately in repair_continuation tests;
        # this synthetic 12-cell fixture focuses on parity bindings.
        patcher = patch.object(p.repair, 'repair_scope')
        self.addCleanup(patcher.stop)
        patcher.start()
        self.plan = p.parity_plan(self.parent, self.parent_attempts, self.config, self.parent_root, 'bridge')
        a.write_json(self.root / 'parity-plan.json', self.plan)
        self.budget = {'attempts': deepcopy(self.parent_attempts)}
        self.doc = {'passed': True, 'parentPlanSha256': 'old', 'parityPlanSha256': self.plan['planSha256'],
                    'function': 'benchmark:4', 'image': 'example@sha256:abc', 'scenes': [],
                    'runtimeProvenanceSha256': 'new-provenance', 'runtimeSnapshotSha256': a.digest(self.snapshot),
                    'sourceCommit': 'new-commit', 'checks': {'localLambdaParity': True}}
        verification = {'function': 'benchmark:4', 'image': 'example@sha256:abc',
                        'runtimeSnapshotSha256': a.digest(self.snapshot), 'parentPlanSha256': 'old',
                        'parityPlanSha256': self.plan['planSha256'], 'verifiedAt': 'now'}
        path = self.root / 'verification.json'
        a.write_json(path, verification)
        for i, task in enumerate(self.plan['requests']):
            receipt = self.root / f'receipt-{i}.json'
            a.write_json(receipt, {'awsRequestId': f'aws-{i}'})
            attempt = {'planSha256': self.plan['planSha256'], 'requestId': task['id'], 'request': task['request'],
                       'role': 'parity', 'status': 'complete', 'attempt': 1, 'sha256': f'new-{i}',
                       'parentPlanSha256': 'old', 'campaignRoot': str(self.root), 'function': 'benchmark:4',
                       'image': 'example@sha256:abc', 'receipt': receipt.name, 'receiptSha256': a.file_digest(receipt),
                       'invocationIdentitySha256': 'identity-hash', 'verification': str(path),
                       'verificationSha256': a.file_digest(path), 'aws': f'aws-{i}'}
            self.budget['attempts'].append(attempt)
            parent_id = task['id'].removeprefix('repair-parity-')
            self.doc['scenes'].append({'requestId': parent_id, **task['request'], 'parentSha256': f'old-{i}',
                                       'sha256': f'new-{i}', 'maxGeometryErrorM': 0.0})

    def verify(self):
        with patch.object(p, '_comparison', return_value=0.0), \
                patch.object(a, 'saved_invocation_identity', side_effect=lambda root, plan, row: {'awsRequestId': row['aws']}):
            return p.verify_parity(self.doc, self.parent, self.child, self.budget)

    def test_exact_twelve_cell_evidence_is_accepted(self):
        self.assertTrue(self.verify())
        self.assertNotIn('outputArchive', self.plan['configuration'])
        self.assertNotIn('publicRunNamespace', self.plan['configuration'])

    def test_duplicate_or_changed_scene_rejected(self):
        self.doc['scenes'][0]['seed'] += 1
        with self.assertRaises(ValueError):
            self.verify()

    def test_duplicate_paid_attempt_is_rejected(self):
        self.budget['attempts'].append(deepcopy(self.budget['attempts'][-1]))
        with self.assertRaises(ValueError):
            self.verify()

    def test_changed_runtime_or_bridge_invalidates_plan(self):
        self.child['bridge']['sha256'] = 'different'
        with self.assertRaises(ValueError):
            self.verify()

    def test_changed_invocation_receipt_rejected(self):
        path = self.root / 'receipt-0.json'
        a.write_json(path, {'awsRequestId': 'different'})
        with self.assertRaises(ValueError):
            self.verify()

    def test_changed_verification_rejected(self):
        a.write_json(self.root / 'verification.json', {'image': 'different'})
        with self.assertRaises(ValueError):
            self.verify()

    def test_geometry_is_recomputed_and_compared(self):
        self.doc['scenes'][0]['maxGeometryErrorM'] = 0.000001
        with self.assertRaises(ValueError):
            self.verify()

    def test_unallocated_attempt_in_parity_plan_is_rejected(self):
        stray = deepcopy(self.budget['attempts'][-1])
        stray['requestId'] = 'repair-parity-unallocated'
        self.budget['attempts'].append(stray)
        with self.assertRaises(ValueError):
            self.verify()

    def test_same_parity_identity_under_another_plan_is_rejected(self):
        other = deepcopy(self.budget['attempts'][-1])
        other['planSha256'] = 'other-plan'
        self.budget['attempts'].append(other)
        with self.assertRaises(ValueError):
            self.verify()

    def test_uncertain_or_failed_prior_attempt_blocks_resume(self):
        self.budget['attempts'][-1]['status'] = 'unknown'
        with self.assertRaises(ValueError):
            p.validate_attempts(self.plan, self.budget, self.root)
        self.budget['attempts'][-1]['status'] = 'failed'
        with self.assertRaises(ValueError):
            p.validate_attempts(self.plan, self.budget, self.root)

    def test_geometry_requires_exact_agreement(self):
        task = self.plan['requests'][0]
        attempt = self.budget['attempts'][12]
        old = self.parent_attempts[0]
        original = {'implementation': {'sourceCommit': 'old'}}
        remote = {'implementation': {'sourceCommit': 'new'}}
        with patch.object(p, '_client'), patch.object(a, 'validate_artifact'), \
                patch.object(a, 'verify_attempt_evidence', side_effect=[original, remote]), \
                patch.object(p, 'compare_placements', return_value=0.0) as compare:
            p._comparison(self.parent_root, self.parent, old, self.root, self.plan, attempt)
        self.assertEqual(compare.call_args.kwargs['tolerance'], 0.0)
        self.assertEqual(remote['implementation']['sourceCommit'], 'new')

    def test_invalid_parent_scope_stops_selection(self):
        with patch.object(p.repair, 'repair_scope', side_effect=ValueError('invalid campaign scope')):
            with self.assertRaisesRegex(ValueError, 'invalid campaign scope'):
                p.parity_plan(self.parent, self.parent_attempts, self.config, self.parent_root, 'bridge')

    def producer_fixture(self, unknown=False):
        budget_root = self.base / 'budget'
        budget_root.mkdir()
        rate_card = {'computeGBSecondUSD': 0.0000166667, 'ephemeralGBSecondUSD': 0.000000034,
                     'requestUSD': 0.0000002}
        self.parent['planSha256'] = p.PARENT_SHA256
        self.parent['configuration'] = {'budgetRoot': str(budget_root), 'budgetUSD': 25.0,
            'rateCard': rate_card, 'region': 'ca-central-1', 'profile': 'test', 'bucket': 'test-bucket'}
        rows = deepcopy(self.parent_attempts)
        for row in rows:
            row.update(planSha256=p.PARENT_SHA256, reservedUSD=0.0, costUSD=0.0)
        if unknown:
            rows[0]['status'] = 'unknown'
        a.write_json(budget_root / 'budget.json', {'schemaVersion': 1, 'budgetUSD': 25.0,
                     'rateCard': rate_card, 'region': 'ca-central-1', 'attempts': rows})
        bridge = self.base / 'bridge.json'
        a.write_json(bridge, {'fixture': True})
        args = SimpleNamespace(root=self.base / 'actual-parity', parent=self.parent_root,
            budget_root=budget_root, runtime=self.base / 'runtime', provenance=self.base / 'provenance',
            blender=self.base / 'blender', function='benchmark:4', image='example@sha256:abc',
            bridge=bridge, unit=self.base / 'unit', blender_gate=self.base / 'blender-gate')
        return args

    def test_producer_real_budget_boundary_rejects_unknown_before_cloud(self):
        args = self.producer_fixture(unknown=True)
        with ExitStack() as stack:
            stack.enter_context(patch.object(a, 'load_plan', return_value=self.parent))
            stack.enter_context(patch.object(a, 'runtime_snapshot', return_value=self.snapshot))
            stack.enter_context(patch.object(p.repair, 'validate_gates'))
            session = stack.enter_context(patch('boto3.Session'))
            with self.assertRaisesRegex(ValueError, 'uncertain'):
                p.produce(args)
            session.assert_not_called()
        self.assertFalse(args.root.exists())

    def test_producer_dispatch_and_resume_use_real_budget_ledger(self):
        args = self.producer_fixture()
        def finish(root, plan, attempt, **kwargs):
            attempt.update(status='complete', sha256='test-artifact', costUSD=0.0001)
        with ExitStack() as stack:
            stack.enter_context(patch.object(a, 'load_plan', return_value=self.parent))
            stack.enter_context(patch.object(a, 'runtime_snapshot', return_value=self.snapshot))
            stack.enter_context(patch.object(p.repair, 'validate_gates'))
            stack.enter_context(patch.object(p, '_client'))
            stack.enter_context(patch.object(a, 'verify_attempt_evidence', return_value={}))
            stack.enter_context(patch.object(a, 'validate_artifact'))
            stack.enter_context(patch.object(a, 'verify_lambda'))
            stack.enter_context(patch.object(a, 'finish_cloud', side_effect=finish))
            stack.enter_context(patch.object(a, 'saved_invocation_identity', return_value={'awsRequestId': 'mock'}))
            stack.enter_context(patch.object(p, 'verify_attempt', return_value=0.0))
            stack.enter_context(patch.object(p, 'verify_parity', return_value=True))
            stack.enter_context(patch('boto3.Session', return_value=MagicMock()))
            invoke = stack.enter_context(patch('serverless.cloud_benchmark.pilot.invoke_and_download'))
            first = p.produce(args)
            self.assertEqual(invoke.call_count, 12)
            second = p.produce(args)
            self.assertEqual(invoke.call_count, 12)
            self.assertEqual(first, second)
        budget = a.read(args.budget_root / 'budget.json')
        self.assertEqual(len([row for row in budget['attempts'] if row.get('role') == 'parity']), 12)

    def test_selection_uses_first_completed_request_per_cell(self):
        first = self.parent['requests'][0]
        alternate = deepcopy(first)
        alternate['id'] = 'later'
        alternate['request']['seed'] += 1
        self.parent['requests'].append(alternate)
        self.parent_attempts.append({'requestId': 'later', 'status': 'complete'})
        self.assertEqual(first['id'], p.selected(self.parent, self.parent_attempts)[0]['id'].removeprefix('repair-parity-'))
        self.parent_attempts[0]['status'] = 'failed'
        self.assertEqual('repair-parity-later', next(task['id'] for task in p.selected(self.parent, self.parent_attempts)
                                                    if task['request']['roomType'] == first['request']['roomType']
                                                    and task['request']['objectCount'] == first['request']['objectCount']))


if __name__ == '__main__':
    unittest.main()

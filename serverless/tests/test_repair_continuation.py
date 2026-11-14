from __future__ import annotations

import unittest
from copy import deepcopy
from contextlib import nullcontext
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

from serverless.cloud_benchmark import authoritative as a
from serverless.cloud_benchmark import repair_continuation as r


class RepairScopeTests(unittest.TestCase):
    def setUp(self):
        requests = [{'id': f'lambda-bedroom-{i:04d}', 'platform': 'lambda',
                     'request': {'seed': i, 'roomType': 'bedroom', 'objectCount': 3}}
                    for i in range(5000)]
        requests[2150]['request']['seed'] = r.FAILED_SEED
        self.parent = {'kind': 'lambda-continuation-v1', 'planSha256': 'parent', 'requests': requests}
        self.rows = [{'planSha256': 'parent', 'requestId': task['id'], 'request': task['request'],
                      'status': 'failed' if i == 2150 else 'complete',
                      **({'reconciledAt': 'time', 'recoveredAwsRequestId':'aws-id', 'receiptSha256':'receipt'} if i == 2150 else {})}
                     for i, task in enumerate(requests[:4780])]
        self.child = {'planSha256': 'child', 'requests': r.repair_scope(self.parent, self.rows)}

    def test_exact_scope_and_aggregate(self):
        self.assertEqual(221, len(self.child['requests']))
        self.assertEqual(r.FAILED_REQUEST, self.child['requests'][0]['id'])
        status = r.combined_status(self.parent, self.rows, self.child, [])
        self.assertEqual(4779, sum(c['complete'] for c in status['cells']))
        self.assertEqual(5000, sum(c['target'] for c in status['cells']))
        self.assertFalse(status['complete'])

    def test_parent_failure_unknown_or_duplicate_rejected(self):
        for change in ('unknown', 'unreconciled', 'duplicate'):
            rows = deepcopy(self.rows)
            if change == 'unknown': rows[0]['status'] = 'unknown'
            if change == 'unreconciled': rows[2150].pop('reconciledAt')
            if change == 'duplicate': rows.append(rows[0])
            with self.subTest(change=change), self.assertRaises(ValueError):
                r.repair_scope(self.parent, rows)

    def test_no_repeat_or_cross_source_success(self):
        task = self.child['requests'][0]
        row = {'planSha256': 'child', 'requestId': task['id'], 'request': task['request'], 'status': 'complete'}
        self.assertEqual(220, len(r.pending(self.child, [row])))
        with self.assertRaises(ValueError): r.pending(self.child, [row, row])
        with self.assertRaises(ValueError): r.pending(self.child, [], [task['id']])
        bad = dict(row, status='failed')
        with self.assertRaises(ValueError): r.pending(self.child, [bad])
        inherited = self.parent['requests'][0]
        bad = dict(row, requestId=inherited['id'], request=inherited['request'])
        with self.assertRaises(ValueError): r.combined_status(self.parent, self.rows, self.child, [bad])

    def test_full_coverage_and_changed_parent_rejected(self):
        child_rows = [{'planSha256': 'child', 'requestId': task['id'], 'request': task['request'],
                       'status': 'complete'} for task in self.child['requests']]
        result = r.combined_status(self.parent, self.rows, self.child, child_rows)
        self.assertTrue(result['complete'])
        self.assertEqual(5000, sum(cell['complete'] for cell in result['cells']))
        changed = deepcopy(self.parent)
        changed['requests'][0]['request']['seed'] += 1
        with self.assertRaises(ValueError): r.combined_status(changed, self.rows, self.child, child_rows)
        with self.assertRaises(ValueError): r.combined_status(self.parent, self.rows, self.child, child_rows + child_rows[:1])

    def test_recorded_parent_failure_then_success_is_preserved(self):
        rows = deepcopy(self.rows)
        parent = deepcopy(self.parent)
        parent['requests'][1568]['id'] = 'lambda-living_room-1568'
        rows[1568]['requestId'] = 'lambda-living_room-1568'
        old = rows[1568]
        old['status'] = 'failed'
        old['attempt'] = 1
        current = deepcopy(old)
        current.update(status='complete', attempt=2)
        rows.insert(1569, current)
        self.assertEqual(self.child['requests'], r.repair_scope(parent, rows))
        rows[1569]['attempt'] = 3
        with self.assertRaises(ValueError): r.repair_scope(parent, rows)

    def test_budget_prefix_and_uncertainty(self):
        budget = {'budgetUSD': 25.0, 'attempts': [{'status':'complete', 'costUSD':1, 'reservedUSD':1}], 'sessions': []}
        prefix = {name + suffix: value for name in ('attempts', 'sessions')
                  for suffix, value in (('Count', len(budget[name])), ('Sha256', a.digest(budget[name])))}
        plan = {'budgetPrefix':prefix}
        r.validate_budget_prefix(plan, budget)
        for changed in (dict(budget, attempts=[]),
                        dict(budget, attempts=[{'status':'complete', 'costUSD':2, 'reservedUSD':1}]),
                        dict(budget, attempts=budget['attempts'] + [{'status':'unknown', 'reservedUSD':1}])):
            with self.assertRaises(ValueError): r.validate_budget_prefix(plan, changed)


class RepairPlatformIntegrationTests(unittest.TestCase):
    def test_only_declared_lambda_kinds_pass_real_platform_guard(self):
        for kind in ('lambda-continuation-v1', r.KIND, 'lambda-repair-parity-v1'):
            plan = {'kind':kind, 'platforms':['lambda']}
            with self.subTest(kind=kind):
                self.assertEqual(('lambda',), a.plan_platforms(plan))
                a.require_platform(plan, 'lambda')
                with self.assertRaises(ValueError): a.require_platform(plan, 'local')
        for plan in ({'platforms':['lambda']}, {'kind':'unrecognized', 'platforms':['lambda']},
                     {'kind':r.KIND, 'platforms':['local', 'lambda']}):
            if plan.get('kind') == r.KIND:
                self.assertEqual(('local', 'lambda'), a.plan_platforms(plan))
            else:
                with self.assertRaises(ValueError): a.plan_platforms(plan)

    def test_cloud_run_uses_real_platform_guard_and_schedules_only_successor(self):
        task = {'id':r.FAILED_REQUEST, 'platform':'lambda',
                'request':{'seed':r.FAILED_SEED, 'roomType':'bedroom', 'objectCount':5}}
        plan = {'kind':r.KIND, 'platforms':['lambda'], 'planSha256':'child', 'requests':[task],
                'configuration':{'profile':'test', 'region':'test', 'function':'f:4', 'bucket':'bucket',
                                 'budgetRoot':'budget', 'rateCard':{}}}
        budget = {'attempts':[], 'sessions':[], 'budgetUSD':25.0}
        args = SimpleNamespace(root=Path('repair-root'), retry_request=[], max_new_calls=0)
        session = Mock()
        with patch.object(a, 'load_plan', return_value=plan), patch.object(a, 'budget_document', return_value=budget), \
             patch('boto3.Session', return_value=session), patch.object(a, 'verify_lambda'), \
             patch.object(a, 'verify_completed'), patch.object(a, 'write_json'), \
             patch.object(a, 'invocation_cost', return_value=26), patch.object(a, 'campaign_status', return_value={}), \
             patch('signal.signal'):
            # The budget limit stops before any invocation, after the real
            # platform guard and repair pending selection have both run.
            with self.assertRaisesRegex(RuntimeError, 'paused'): a.cloud_run(args, plan)
        self.assertEqual([], budget['attempts'])
        self.assertEqual(0, budget['sessions'][0]['dispatchedCalls'])


class RepairGateTests(unittest.TestCase):
    def setUp(self):
        self.old_doc = {'version':'4.0.4', 'baselineCommit':'old', 'channel':'detached', 'totalBytes':10,
                        'files':{'modules/support_settlement.py':{'bytes':10, 'sha256':r.OLD_SUPPORT_SHA256}}}
        self.new_doc = {'version':'4.0.4', 'baselineCommit':'new', 'channel':'detached', 'totalBytes':11,
                        'files':{'modules/support_settlement.py':{'bytes':11, 'sha256':r.NEW_SUPPORT_SHA256}}}
        common = {'version':'4.0.4', 'blenderSha256':'blender', 'packageSha256':'package',
                  'pythonVersion':'python', 'dependencies':{}, 'localHardware':{'memoryBytes':8192, 'cpu':'cpu'}}
        old = dict(common, sourceCommit='old', provenanceSha256='old-prov',
                   files={'modules/support_settlement.py':r.OLD_SUPPORT_SHA256}, executionFiles={'controller':'same'})
        self.snapshot = dict(common, sourceCommit='new', provenanceSha256='new-prov',
                   files={'modules/support_settlement.py':r.NEW_SUPPORT_SHA256}, executionFiles={'controller':'same'})
        self.parent = {'planSha256':'parent', 'configuration':{'runtimeSnapshot':old, 'provenance':'old', 'function':'f:3', 'image':'repo@sha256:' + 'a'*64}}
        self.receipt = {'passed':True, 'parentPlanSha256':'parent', 'parentProvenanceSha256':'old-prov',
                        'runtimeProvenanceSha256':'new-prov', 'parentSourceCommit':'old', 'sourceCommit':'new',
                        'modelChanges':{'modules/support_settlement.py':{'from':self.old_doc['files']['modules/support_settlement.py'],
                                                                          'to':self.new_doc['files']['modules/support_settlement.py']}},
                        'executionChanges':{}, 'localHardware':{'from':old['localHardware'], 'to':self.snapshot['localHardware']}}

    def check_bridge(self, snapshot=None, receipt=None):
        with patch.object(a, 'file_digest', side_effect=lambda p: 'old-prov' if str(p)=='old' else 'new-prov'), \
             patch.object(a, 'read', side_effect=lambda p: self.old_doc if str(p)=='old' else self.new_doc), \
             patch('subprocess.run', return_value=SimpleNamespace(stdout=b'modules/support_settlement.py\0')):
            r.validate_source_bridge(self.parent, snapshot or self.snapshot, Path('old'), Path('new'),
                                     receipt or self.receipt, Path('runtime'))

    def test_bridge_rejects_extra_execution_and_unaligned_memory(self):
        self.check_bridge()
        changed = deepcopy(self.snapshot)
        changed['executionFiles']['serverless/common/engine.py'] = 'tampered'
        with self.assertRaises(ValueError): self.check_bridge(changed)
        changed = deepcopy(self.snapshot)
        changed['localHardware']['memoryBytes'] += 1
        with self.assertRaises(ValueError): self.check_bridge(changed)
        self.new_doc['files']['extra'] = {'bytes':1, 'sha256':'unexpected'}
        with self.assertRaises(ValueError): self.check_bridge()

    def test_gate_rejects_changed_test_evidence(self):
        snapshot = self.snapshot
        config = {'provenance':'new', 'runtime':'runtime', 'function':'f:4', 'image':'repo@sha256:' + 'b'*64}
        doc = {'parentPlanSha256':'parent', 'sourceCommit':'new', 'runtimeSnapshotSha256':a.digest(snapshot),
               'function':'f:4', 'image':'repo@sha256:' + 'b'*64, 'evidence':[{'path':'log', 'sha256':'expected'}]}
        with patch.object(r, 'validate_source_bridge'), patch.object(a, 'passed_gate', return_value='gate'), \
             patch.object(a, 'read', return_value=doc), patch.object(a, 'file_digest', return_value='tampered'):
            with self.assertRaises(ValueError): r.validate_gates(self.parent, snapshot, config, 'bridge', 'unit', 'blender')

    def test_freeze_rejects_unknown_before_publication(self):
        budget = {'budgetUSD':25.0, 'attempts':[{'status':'unknown', 'reservedUSD':1}], 'sessions':[]}
        parent = {'planSha256':'parent', 'requests':[], 'timingPolicy':{}, 'reviewPolicy':{},
                  'configuration':{'budgetRoot':str(Path('budget').resolve())}}
        args = SimpleNamespace(**{key:Path(value) for key,value in {
            'root':'new-repair', 'parent':'parent', 'runtime':'runtime', 'provenance':'provenance',
            'blender':'blender', 'bridge':'bridge', 'unit':'unit', 'blender_gate':'blender-gate',
            'parity':'parity', 'parity_root':'parity-root'}.items()}, function='function:4', image='image')
        with patch.object(Path, 'exists', return_value=False), patch.object(Path, 'read_bytes', return_value=b'{}'), \
             patch.object(Path, 'mkdir') as mkdir, patch.object(a, 'run_lock', return_value=nullcontext()), \
             patch.object(a, 'load_plan', return_value=parent), patch.object(a, 'read', return_value=budget), \
             patch.object(a, 'attempt_rows', return_value=[]), patch.object(r, 'repair_scope', return_value=[]), \
             patch.object(a, 'runtime_snapshot', return_value={}), patch.object(a, 'versioned_function'), \
             patch.object(r, 'validate_gates', return_value={}), patch.object(a, 'file_digest', return_value='sha'):
            with self.assertRaises(ValueError): r.freeze(args)
            mkdir.assert_not_called()


if __name__ == '__main__':
    unittest.main()

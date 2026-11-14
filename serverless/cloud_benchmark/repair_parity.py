"""Evidence-bound preflight comparisons for the repaired Lambda runtime.

This module spends from the existing budget only when explicitly invoked. It
never retries a failed or uncertain invocation. All control receipts stay local.
"""
from __future__ import annotations

import argparse
from copy import deepcopy
from datetime import UTC, datetime
from pathlib import Path
import uuid

from serverless.cloud_benchmark import authoritative as a
from serverless.cloud_benchmark import repair_continuation as repair
from serverless.cloud_benchmark.evidence_store import _client
from serverless.cloud_benchmark.pilot import compare_placements

KIND = 'lambda-repair-parity-v1'
PARENT_SHA256 = '533c3429368c581fa04b3d10a974db78e92569d2389613b67621b90e355698ff'


def parent_rows(parent, budget):
    return [row for row in budget['attempts'] if row.get('planSha256') == parent['planSha256']
            and row.get('role') != 'parity']


def selected(parent, rows):
    # repair_scope validates the entire historical ledger, including the one
    # previously reconciled failure, before sample selection.
    repair.repair_scope(parent, rows)
    successes = {}
    for row in rows:
        if row.get('status') == 'complete':
            if row['requestId'] in successes:
                raise ValueError('Duplicate completed parent attempts')
            successes[row['requestId']] = row
    cells = {}
    for task in parent['requests']:
        if task['id'] not in successes:
            continue
        cell = (task['request']['roomType'], task['request']['objectCount'])
        cells.setdefault(cell, task)
    if set(cells) != {(room, count) for room in a.ROOMS for count in range(3, 9)}:
        raise ValueError('Completed parent evidence does not cover every parity cell')
    return [{'id': 'repair-parity-' + task['id'], 'platform': 'lambda', 'request': task['request']}
            for task in cells.values()]


def parity_config(config):
    # Qualification attempts are not public benchmark rooms. Keep their small
    # payloads local, with no output archive or public namespace configured.
    return {k: v for k, v in config.items() if k not in ('outputArchive', 'publicRunNamespace')}


def parity_plan(parent, rows, config, parent_root, bridge_sha):
    body = {'schemaVersion': 1, 'kind': KIND, 'phase': 'pilot', 'platforms': ['lambda'],
            'configuration': parity_config(config), 'parentRoot': str(Path(parent_root).resolve()),
            'parentPlanSha256': parent['planSha256'], 'parentRowsSha256': a.digest(rows),
            'parentRequestsSha256': a.digest(parent['requests']), 'bridgeSha256': bridge_sha,
            'requests': selected(parent, rows)}
    body['planSha256'] = a.digest(body)
    return body


def _comparison(parent_root, parent, parent_attempt, root, plan, attempt):
    original = a.verify_attempt_evidence(parent_root, parent_attempt, parent, client=_client(parent))
    task_id = attempt['requestId'].removeprefix('repair-parity-')
    original_task = next(task for task in parent['requests'] if task['id'] == task_id)
    a.validate_artifact(original, original_task, parent)
    remote = a.verify_attempt_evidence(root, attempt, plan)
    a.validate_artifact(remote, {'request': attempt['request']}, plan)
    # The bridge independently validates the only allowed model change. Ignore
    # solely sourceCommit for geometric comparison, never alter either artifact.
    comparable = deepcopy(remote)
    comparable['implementation']['sourceCommit'] = original['implementation']['sourceCommit']
    return compare_placements(original, comparable, tolerance=0.0)


def validate_attempts(plan, budget, root):
    """Reject hidden repeats, uncertain work, unallocated IDs and other roots."""
    tasks = {task['id']: task for task in plan['requests']}
    rows = [row for row in budget['attempts'] if row.get('planSha256') == plan['planSha256']]
    if any(row.get('role') == 'parity' and row.get('requestId') in tasks
           and row.get('planSha256') != plan['planSha256'] for row in budget['attempts']):
        raise ValueError('Repair parity identity already belongs to another plan; reconcile it')
    seen = set()
    for row in rows:
        task = tasks.get(row.get('requestId'))
        if (task is None or row['requestId'] in seen or row.get('request') != task['request']
                or row.get('status') != 'complete' or row.get('role') != 'parity'
                or row.get('attempt') != 1 or row.get('campaignRoot') != str(root)):
            raise ValueError('Prior parity work is unallocated, repeated, failed or uncertain')
        seen.add(row['requestId'])
    return rows


def verify_attempt(parent_root, parent, old, root, plan, task, attempt):
    if (attempt.get('role') != 'parity' or attempt.get('status') != 'complete'
            or attempt.get('attempt') != 1 or attempt.get('request') != task['request']
            or attempt.get('parentPlanSha256') != parent['planSha256']
            or attempt.get('campaignRoot') != str(root)
            or attempt.get('function') != plan['configuration']['function']
            or attempt.get('image') != plan['configuration']['image']
            or not attempt.get('receiptSha256') or not attempt.get('invocationIdentitySha256')):
        raise ValueError('Repair parity attempt identity differs')
    verification_path = Path(attempt['verification']).resolve()
    if (not verification_path.is_relative_to(root) or a.file_digest(verification_path) != attempt['verificationSha256']):
        raise ValueError('Lambda verification receipt changed or escaped its root')
    verification = a.read(verification_path)
    expected = {'function': plan['configuration']['function'], 'image': plan['configuration']['image'],
                'runtimeSnapshotSha256': a.digest(plan['configuration']['runtimeSnapshot']),
                'parentPlanSha256': parent['planSha256'], 'parityPlanSha256': plan['planSha256']}
    if any(verification.get(key) != value for key, value in expected.items()) or not verification.get('verifiedAt'):
        raise ValueError('Lambda verification does not bind the exact parity plan')
    # Copy: saved_invocation_identity normalizes its argument in place.
    identity = a.saved_invocation_identity(root, plan, dict(attempt))
    receipt = a.read(root / attempt['receipt'])
    if not identity or not identity.get('awsRequestId') or receipt.get('awsRequestId') != identity['awsRequestId']:
        raise ValueError('Parity Lambda invocation identity differs')
    return _comparison(parent_root, parent, old, root, plan, attempt)


def verify_parity(document, parent, child_plan, budget):
    """Recompute the plan and compare twelve retained original/new artifacts."""
    rows = parent_rows(parent, budget)
    root = Path(child_plan['parity']['root']).resolve()
    parent_root = Path(child_plan['parent']['root']).resolve()
    plan = parity_plan(parent, rows, child_plan['configuration'], parent_root, child_plan['bridge']['sha256'])
    manifest = root / 'parity-plan.json'
    if not manifest.is_file() or a.read(manifest) != plan:
        raise ValueError('Frozen repair parity plan differs')
    if (document.get('passed') is not True or document.get('parentPlanSha256') != parent['planSha256']
            or document.get('parityPlanSha256') != plan['planSha256']
            or document.get('function') != plan['configuration']['function']
            or document.get('image') != plan['configuration']['image']
            or document.get('runtimeProvenanceSha256') != plan['configuration']['runtimeSnapshot']['provenanceSha256']
            or document.get('runtimeSnapshotSha256') != a.digest(plan['configuration']['runtimeSnapshot'])
            or document.get('sourceCommit') != plan['configuration']['runtimeSnapshot']['sourceCommit']
            or document.get('checks', {}).get('localLambdaParity') is not True):
        raise ValueError('Repair parity does not identify the parent and qualified image')
    scenes = document.get('scenes', [])
    if len(scenes) != 12 or len({row.get('requestId') for row in scenes}) != 12:
        raise ValueError('Repair parity requires exactly twelve unique scenes')
    by_id = {row.get('requestId'): row for row in scenes}
    successes = {row['requestId']: row for row in rows if row['status'] == 'complete'}
    attempts = validate_attempts(plan, budget, root)
    for task in plan['requests']:
        original_id = task['id'].removeprefix('repair-parity-')
        scene = by_id.get(original_id)
        old = successes[original_id]
        if (scene is None or scene.get('parentSha256') != old.get('sha256')
                or any(scene.get(key) != task['request'][key] for key in ('roomType', 'objectCount', 'seed'))):
            raise ValueError('Parity scene differs from its frozen parent request')
        matches = [row for row in attempts if row['requestId'] == task['id']]
        if len(matches) != 1 or matches[0].get('sha256') != scene.get('sha256'):
            raise ValueError('Parity scene requires its exact retained budget attempt')
        error = verify_attempt(parent_root, parent, old, root, plan, task, matches[0])
        if type(scene.get('maxGeometryErrorM')) not in (float, int) or scene['maxGeometryErrorM'] != error:
            raise ValueError('Parity geometry result differs from independently read evidence')
    return True


def produce(args):
    """Invoke twelve probes once; all reservations and identities are retained."""
    import boto3
    from botocore.config import Config
    from serverless.cloud_benchmark.pilot import invoke_and_download

    root, parent_root, budget_root = args.root.resolve(), args.parent.resolve(), args.budget_root.resolve()
    if any(root == p or root.is_relative_to(p) or p.is_relative_to(root) for p in (parent_root, budget_root)):
        raise ValueError('Repair parity, parent, and budget directories must be separate')
    with a.run_lock(budget_root):
        parent = a.load_plan(parent_root, verify_runtime=False)
        if parent.get('planSha256') != PARENT_SHA256:
            raise ValueError('Unexpected frozen parent plan')
        config = dict(parent['configuration'])
        config.update(runtime=str(args.runtime.resolve()), provenance=str(args.provenance.resolve()),
                      blender=str(args.blender.resolve()), function=args.function, image=args.image)
        if config['budgetRoot'] != str(budget_root):
            raise ValueError('The original cumulative budget root must be used')
        a.versioned_function(config['function'])
        snapshot = a.runtime_snapshot(args.runtime, args.provenance, args.blender)
        config['runtimeSnapshot'] = snapshot
        repair.validate_gates(parent, snapshot, config, args.bridge, args.unit, args.blender_gate)
        budget_path = budget_root / 'budget.json'
        if not budget_path.is_file():
            raise ValueError('Original budget ledger is missing')
        budget = a.budget_document({'kind': KIND, 'platforms': ['lambda'], 'configuration': config})
        if any(row.get('status') in a.UNCERTAIN for row in budget['attempts']) or a.spent(budget) > 25:
            raise ValueError('Budget contains uncertain work or exceeds its original cap')
        rows = parent_rows(parent, budget)
        plan = parity_plan(parent, rows, config, parent_root, a.file_digest(args.bridge))
        root.mkdir(parents=True, exist_ok=True)
        manifest = root / 'parity-plan.json'
        if manifest.exists() and a.read(manifest) != plan:
            raise ValueError('A different repair parity plan already exists')
        if not manifest.exists():
            a.write_json(manifest, plan)
        attempts = validate_attempts(plan, budget, root)
        successes = {row['requestId']: row for row in rows if row['status'] == 'complete'}
        old_tasks = {task['id']: task for task in parent['requests']}
        # Check every retained original before incurring any new charge. A
        # resumed parity plan must also revalidate every already-paid attempt.
        parent_client = _client(parent)
        for task in plan['requests']:
            original_id = task['id'].removeprefix('repair-parity-')
            old = successes[original_id]
            original = a.verify_attempt_evidence(parent_root, old, parent, client=parent_client)
            a.validate_artifact(original, old_tasks[original_id], parent)
            match = next((row for row in attempts if row['requestId'] == task['id']), None)
            if match:
                verify_attempt(parent_root, parent, old, root, plan, task, match)
        session = boto3.Session(profile_name=config['profile'], region_name=config['region'])
        a.verify_lambda(config, session)
        verification = {'function': config['function'], 'image': config['image'],
                        'runtimeSnapshotSha256': a.digest(snapshot), 'parentPlanSha256': parent['planSha256'],
                        'parityPlanSha256': plan['planSha256'], 'verifiedAt': datetime.now(UTC).isoformat()}
        verification_path = root / ('lambda-verification-' + uuid.uuid4().hex + '.json')
        a.write_json(verification_path, verification)
        clients = {'lambda': session.client('lambda', config=Config(read_timeout=930, connect_timeout=15,
                    retries={'total_max_attempts': 1})), 's3': session.client('s3')}
        for task in plan['requests']:
            if any(row['requestId'] == task['id'] for row in attempts):
                continue
            reserve = a.invocation_cost(915, config['rateCard'])
            if a.spent(budget) + reserve > 25:
                raise ValueError('The original cumulative budget cannot reserve this invocation')
            attempt = a.next_attempt(root, plan, task, attempts)
            attempt.update(role='parity', campaignRoot=str(root), reservedUSD=reserve,
                           parentPlanSha256=parent['planSha256'], verification=str(verification_path),
                           verificationSha256=a.file_digest(verification_path), function=config['function'], image=config['image'])
            budget['attempts'].append(attempt)
            attempts.append(attempt)
            a.write_json(budget_path, budget)
            event = {key: task['request'][key] for key in ('seed', 'objectCount', 'roomType')}
            try:
                invoke_and_download(None, config['function'], config['bucket'], event,
                                    root / attempt['directory'], False, clients)
            except Exception as error:
                attempt['dispatchError'] = str(error)
            try:
                a.finish_cloud(root, plan, attempt, client=clients['s3'])
                identity = a.saved_invocation_identity(root, plan, attempt)
                if not identity or not identity.get('awsRequestId'):
                    raise ValueError('Durable invocation identity missing')
            except Exception as error:
                attempt.update(status='unknown', error=str(error))
            attempt['finishedAt'] = datetime.now(UTC).isoformat()
            a.write_json(budget_path, budget)
            if attempt['status'] != 'complete':
                raise ValueError('Parity stopped on a failed or uncertain invocation; reconcile original evidence')
            original_id = task['id'].removeprefix('repair-parity-')
            verify_attempt(parent_root, parent, successes[original_id], root, plan, task, attempt)
        successes = {row['requestId']: row for row in rows if row['status'] == 'complete'}
        scenes = []
        for task in plan['requests']:
            original_id = task['id'].removeprefix('repair-parity-')
            old = successes[original_id]
            attempt = next(row for row in attempts if row['requestId'] == task['id'])
            scenes.append({'requestId': original_id, **{key: task['request'][key] for key in ('roomType', 'objectCount', 'seed')},
                           'parentSha256': old['sha256'], 'sha256': attempt['sha256'],
                           'maxGeometryErrorM': verify_attempt(parent_root, parent, old, root, plan, task, attempt)})
        document = {'passed': True, 'parentPlanSha256': parent['planSha256'], 'parityPlanSha256': plan['planSha256'],
                    'function': config['function'], 'image': config['image'], 'scenes': scenes,
                    'runtimeProvenanceSha256': snapshot['provenanceSha256'],
                    'runtimeSnapshotSha256': a.digest(snapshot), 'sourceCommit': snapshot['sourceCommit'],
                    'checks': {'localLambdaParity': True}}
        child = {'parent': {'root': str(parent_root)}, 'configuration': config,
                 'bridge': {'sha256': a.file_digest(args.bridge)}, 'parity': {'root': str(root)}}
        verify_parity(document, parent, child, budget)
        result = root / 'parity-results.json'
        if result.exists() and a.read(result) != document:
            raise ValueError('Existing repair parity result differs')
        if not result.exists():
            a.write_json(result, document)
        return document


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ('root', 'parent', 'runtime', 'provenance', 'blender',
                 'bridge', 'unit', 'blender-gate', 'budget-root'):
        parser.add_argument('--' + name, type=Path, required=True)
    parser.add_argument('--function', required=True)
    parser.add_argument('--image', required=True)
    args = parser.parse_args()
    result = produce(args)
    print('Repair parity passed: ' + result['parityPlanSha256'], flush=True)


if __name__ == '__main__':
    main()

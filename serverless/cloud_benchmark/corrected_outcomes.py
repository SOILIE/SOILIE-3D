"""Account for the frozen corrected cohort without treating failures as layouts.

Source-specific readers must first verify their original artifact and receipt
identities. This module accepts only reconciled outcome metadata, not raw
unverified runtime events. It does not dispatch, retry, render, or publish.
"""
from collections import Counter
import hashlib
import json
import math
import re

from serverless.cloud_benchmark.authoritative import allocation, digest, PLATFORMS, validate_artifact

POLICY = 'corrected-primary-outcomes-v1'
TERMINAL = ('complete', 'native-placement-timeout', 'native-geometry-refusal')


def validated_artifact_outcome(task, plan, receipt, artifact, *, model_failure=None):
    """Normalize an artifact-evidence pair after its reader checked byte custody.

    The reader checked the original artifact SHA against the original receipt
    and (for Lambda) the invocation identity. Recheck scientific semantics.
    """
    if (receipt['planSha256'] != plan['planSha256']
            or receipt['requestId'] != task['id'] or receipt['request'] != task['request']):
        raise ValueError('Receipt does not identify the frozen request')
    row = validate_artifact(artifact, task, plan)
    if receipt['status'] != row['status']:
        raise ValueError('Receipt and artifact terminal status disagree')
    result = {'requestId': task['id'], 'platform': task['platform'],
              'request': task['request'], 'scope': 'primary',
              'planSha256': plan['planSha256'], 'sourceSha256': receipt['sha256']}
    if row['status'] == 'complete':
        final = row['stages']['final']
        if final['id'] != row['id'] or final['roomType'] != task['request']['roomType']:
            raise ValueError('Successful placement identity differs')
        result.update(outcome='complete', sceneId=final['id'],
                      generationSeconds=row['generationSeconds'])
    elif row.get('errorCode') == 'TIMEOUT' and receipt.get('terminalFailure') == 'native-placement-timeout':
        result['outcome'] = 'native-placement-timeout'
    elif model_failure and receipt.get('modelFailure') == model_failure:
        result['outcome'] = 'native-geometry-refusal'
    else:
        raise ValueError('No verified native terminal outcome for this failed request')
    return result


def native_local_failure_metadata(row):
    """Only a retained native timeout or explicit geometry refusal is terminal."""
    if row.get('status') != 'failed' or row.get('errorCode') == 'POST_PLACEMENT_FAILURE':
        return {}
    wall = row.get('wallSeconds')
    if (row.get('errorCode') == 'TIMEOUT' and type(wall) in (int, float)
            and math.isfinite(wall) and wall >= 900):
        return {'terminalFailure': 'native-placement-timeout'}
    from serverless.cloud_benchmark.r2_direct_campaign import terminal_model_failure
    reason = terminal_model_failure(row)
    return {'modelFailure': reason} if reason else {}


def iter_local_primary_outcomes(root, plan, *, storage):
    """Read exact verified local receipts; never substitute local-only seeds."""
    from serverless.cloud_benchmark.authoritative import attempt_rows, verify_attempt_evidence
    mixed = allocation(8, 'authoritative', PLATFORMS)
    expected = [task for task in mixed if task['platform'] == 'local']
    if plan.get('mixedAllocationSha256') != digest(mixed) or plan['requests'] != expected:
        raise ValueError('Local plan is not the frozen mixed local half')
    from serverless.cloud_benchmark.local_r2_evidence import selected
    if storage is None or not selected(plan):
        raise ValueError('Corrected local originals require the private mixed-cohort archive')
    receipts = attempt_rows(root, plan, 'local')
    by_id = {receipt['requestId']: receipt for receipt in receipts}
    if len(by_id) != len(receipts) or set(by_id) != {task['id'] for task in expected}:
        raise ValueError('Missing or duplicate local original attempts')
    for task in expected:
        receipt = by_id[task['id']]
        row = verify_attempt_evidence(root, receipt, plan, client=storage)
        if not isinstance(row, dict):
            raise ValueError('Missing original local worker artifact')
        failure = native_local_failure_metadata(row)
        if receipt['status'] == 'failed' and (not failure or
                any(receipt.get(key) != value for key, value in failure.items())):
            raise ValueError('Local terminal refusal does not match native evidence')
        outcome = validated_artifact_outcome(task, plan, receipt, row,
                                             model_failure=failure.get('modelFailure'))
        yield outcome, row['stages']['final'] if outcome['outcome'] == 'complete' else None


def reconcile(tasks, outcomes):
    """Require one reconciled outcome per exact frozen request.

    A terminal refusal settles the allocation but is not a measured scene.
    Missing or repeated receipts, mismatched requests and diagnostic attempts
    are errors, not successes or exclusions.
    """
    tasks = list(tasks)
    expected = {task['id']: task for task in tasks}
    if len(expected) != len(tasks) or len({task['request']['seed'] for task in tasks}) != len(tasks):
        raise ValueError('Frozen request IDs and seeds must be unique')
    seen = {}
    scenes = set()
    cells = Counter()
    failures = Counter()
    for row in outcomes:
        identity = row.get('requestId')
        task = expected.get(identity)
        if task is None or identity in seen:
            raise ValueError('Unexpected or duplicate primary outcome')
        if row.get('platform') != task['platform'] or row.get('request') != task['request']:
            raise ValueError('Outcome differs from the frozen request')
        if row.get('scope') != 'primary' or row.get('outcome') not in TERMINAL:
            raise ValueError('Unreconciled or non-primary outcome')
        for key in ('planSha256', 'sourceSha256'):
            if not isinstance(row.get(key), str) or not re.fullmatch('[0-9a-f]{64}', row[key]):
                raise ValueError('Missing immutable source identity')
        disposition = row['outcome']
        room = task['request']['roomType']
        cells[(task['platform'], room, disposition)] += 1
        if disposition == 'complete':
            scene = row.get('sceneId')
            seconds = row.get('generationSeconds')
            if (not isinstance(scene, str) or not scene or scene in scenes
                    or type(seconds) not in (int, float) or not math.isfinite(seconds) or seconds <= 0):
                raise ValueError('Invalid or duplicate successful scene/timing')
            scenes.add(scene)
        else:
            if row.get('sceneId') is not None or row.get('generationSeconds') is not None:
                raise ValueError('A failed attempt cannot contribute geometry or successful latency')
            failures[disposition] += 1
        seen[identity] = row
    if set(seen) != set(expected):
        raise ValueError('Missing frozen primary outcomes')
    ordered = [seen[task['id']] for task in tasks]
    return {
        'policy': POLICY, 'complete': True, 'attemptCount': len(tasks),
        'sceneCount': len(scenes), 'failureCounts': dict(sorted(failures.items())),
        'cells': [
            {'platform': platform, 'roomType': room, 'outcome': kind, 'count': count}
            for (platform, room, kind), count in sorted(cells.items())
        ],
        'attempts': ordered, 'attemptsSha256': digest(ordered),
    }


def reconcile_publication(outcomes):
    """Use exactly the mixed 3Ã¢â‚¬â€œ8-object allocation, never a local-only reseed."""
    return reconcile(allocation(8, 'authoritative', PLATFORMS), outcomes)


def verify_measured_rows(ledger, rows):
    """Require every and only successful primary layout, plus baseline rows."""
    verified = reconcile_publication(ledger['attempts'])
    if ledger != verified:
        raise ValueError('Corrected outcome ledger or aggregate differs')
    successes = {row['sceneId']: row['request']['roomType']
                 for row in verified['attempts'] if row['outcome'] == 'complete'}
    actual = {row['scene']['id']: row['scene']['roomType']
              for row in rows if row['scene']['model'] == 'soilie'}
    if len({row['scene']['id'] for row in rows}) != len(rows) or actual != successes:
        raise ValueError('Measured scenes do not match the verified primary successes')
    return verified


def compile_corrected_measurements(local_outcomes, cloud_outcomes, baseline_raw):
    """Build private evidence in memory from the verified original readers.

    The caller may publish the resulting bytes into a new private namespace
    only after this succeeds. No intermediate raw room collection is written.
    """
    from itertools import chain
    from serverless.benchmark.geometry import measure
    from serverless.benchmark.publish_comparison import attach_front_directions

    outcomes, rows = [], []
    for outcome, final in chain(local_outcomes, cloud_outcomes):
        outcomes.append(outcome)
        if outcome['outcome'] != 'complete':
            if final is not None:
                raise ValueError('Failed original cannot supply a measured layout')
            continue
        if not isinstance(final, dict) or final.get('id') != outcome['sceneId']:
            raise ValueError('Successful native final geometry is missing or differs')
        scene = attach_front_directions(final)
        rows.append({'scene': scene, 'metrics': measure(scene)})
    ledger = reconcile_publication(outcomes)
    baselines = [row for row in json.loads(baseline_raw)['rows']
                 if row['scene']['model'] in ('layoutgpt', 'infinigen_controlled')]
    expected = {(model, room): 120 for model in ('layoutgpt', 'infinigen_controlled')
                for room in ('bedroom', 'living_room')}
    if Counter((row['scene']['model'], row['scene']['roomType']) for row in baselines) != expected:
        raise ValueError('Require the canonical two 240-room baseline banks')
    rows.extend(baselines)
    verify_measured_rows(ledger, rows)
    raw = json.dumps({'schemaVersion': 2, 'rows': rows}, sort_keys=True,
                     separators=(',', ':'), allow_nan=False).encode()
    cohort = {'schemaVersion': 2, 'complete': True, 'soilieScenes': ledger['sceneCount'],
              'outcomeLedger': ledger, 'roomCounts': dict(Counter(
                  row['scene']['roomType'] for row in rows if row['scene']['model'] == 'soilie')),
              'measurementsSha256': hashlib.sha256(raw).hexdigest(),
              'baselineEvidenceSha256': hashlib.sha256(baseline_raw).hexdigest(),
              'selection': 'All successful primary layouts from the exact reconciled mixed allocation.'}
    return cohort, raw

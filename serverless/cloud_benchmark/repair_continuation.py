"""Validation primitives for an evidence-linked Lambda repair continuation.

This module does not authorize or dispatch calls. A successor may only be
published after its runtime, image, source bridge, and parity are qualified.
"""
from __future__ import annotations

from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from serverless.cloud_benchmark import authoritative as a
from serverless.cloud_benchmark.evidence_store import _client

KIND = 'lambda-repair-continuation-v1'
FAILED_REQUEST = 'lambda-bedroom-2150'
FAILED_SEED = 2009272100
OLD_SUPPORT_SHA256 = 'cd14f0573c0dd41592757c8375b16cb21b4e7c074b9e4cfd8d3d22160ad5e65b'
NEW_SUPPORT_SHA256 = '446489f8489ce97e4e5129bdf967b3b6813dbc25c491d079b0757920ee432f01'


def repair_scope(parent, rows):
    """Derive the only permissible successor requests from the immutable parent."""
    if parent.get('kind') != 'lambda-continuation-v1' or len(parent.get('requests', [])) != 5000:
        raise ValueError('Expected the frozen 5000-request Lambda continuation')
    tasks = {task['id']: task for task in parent['requests']}
    if len(tasks) != 5000:
        raise ValueError('Parent request identities are not unique')
    if (FAILED_REQUEST not in tasks or tasks[FAILED_REQUEST]['request'].get('seed') != FAILED_SEED):
        raise ValueError('The explicitly authorized failed request differs')
    history = {}
    for row in rows:
        task = tasks.get(row.get('requestId'))
        if (task is None or row.get('planSha256') != parent['planSha256']
                or row.get('request') != task['request']):
            raise ValueError('Parent contains an unallocated attempt')
        if row.get('status') not in ('complete', 'failed'):
            raise ValueError('Parent contains an uncertain attempt')
        history.setdefault(row['requestId'], []).append(row)
    for identity, attempts in history.items():
        if len(attempts) > 1 and not (identity == 'lambda-living_room-1568'
                and len(attempts) == 2 and attempts[0]['status'] == 'failed'
                and attempts[1]['status'] == 'complete'
                and [row.get('attempt') for row in attempts] == [1, 2]):
            raise ValueError('Unexpected duplicate parent attempt history')
    latest = {key: attempts[-1] for key, attempts in history.items()}
    failures = [key for key, row in latest.items() if row['status'] == 'failed']
    if (failures != [FAILED_REQUEST] or not latest[FAILED_REQUEST].get('reconciledAt')
            or not latest[FAILED_REQUEST].get('recoveredAwsRequestId')
            or not latest[FAILED_REQUEST].get('receiptSha256')):
        raise ValueError('Only the explicitly reconciled failed request can be repaired')
    completed = {key for key, row in latest.items() if row['status'] == 'complete'}
    selected = [task for task in parent['requests'] if task['id'] not in completed]
    if len(completed) != 4779 or len(selected) != 221 or len(latest) != 4780:
        raise ValueError('Parent completion or undispatched counts differ from the approved scope')
    return selected


def verify_parent_completions(root, parent, rows):
    """Verify all parent successes using bounded workers and one shared client."""
    tasks = {task['id']: task for task in parent['requests']}
    completed = [row for row in rows if row['status'] == 'complete']
    client = _client(parent) if any(not (Path(root) / row['artifact']).is_file() for row in completed) else None
    def verify(row):
        artifact = a.verify_attempt_evidence(root, row, parent, client=client)
        a.validate_artifact(artifact, tasks[row['requestId']], parent)
        return row['requestId']
    with ThreadPoolExecutor(max_workers=8) as pool:
        verified = list(pool.map(verify, completed))
    if len(verified) != 4779 or len(set(verified)) != 4779:
        raise ValueError('Parent success evidence is incomplete or duplicated')
    return set(verified)


def validate_budget_prefix(plan, budget, *, require_settled=True):
    """Keep the entire pre-freeze budget history intact as the ledger grows."""
    anchor = plan['budgetPrefix']
    for name in ('attempts', 'sessions'):
        count = anchor[name + 'Count']
        values = budget.get(name, [])
        if type(count) is not int or count < 0 or len(values) < count:
            raise ValueError('Cumulative budget history was truncated')
        if a.digest(values[:count]) != anchor[name + 'Sha256']:
            raise ValueError('Cumulative budget history changed: ' + name)
    if budget.get('budgetUSD') != 25.0 or a.spent(budget) > 25.0:
        raise ValueError('Shared budget differs or is exceeded')
    if require_settled and any(row.get('status') in a.UNCERTAIN for row in budget['attempts']):
        raise ValueError('Reconcile every uncertain cumulative invocation')


def pending(plan, rows, retry_ids=()):
    """Dispatch each successor identity once and stop on every new failure."""
    if retry_ids:
        raise ValueError('Repair successor does not retry its own attempts')
    tasks = {task['id']: task for task in plan['requests']}
    seen = set()
    for row in rows:
        task = tasks.get(row.get('requestId'))
        if (task is None or row.get('request') != task['request']
                or row.get('planSha256') != plan['planSha256'] or row['requestId'] in seen):
            raise ValueError('Repair attempt is duplicate or outside its frozen scope')
        seen.add(row['requestId'])
        if row.get('status') != 'complete':
            raise ValueError('Repair paused after failed or uncertain invocation')
    return [task for task in plan['requests'] if task['id'] not in seen]


def combined_status(parent, parent_rows, child, child_rows):
    """Aggregate metadata with one success per original Lambda request."""
    selected = repair_scope(parent, parent_rows)
    if child['requests'] != selected:
        raise ValueError('Repair scope differs from parent history')
    tasks = {task['id']: task for task in parent['requests']}
    success = {row['requestId'] for row in parent_rows if row['status'] == 'complete'}
    seen = set()
    for row in child_rows:
        task = tasks.get(row.get('requestId'))
        if (task is None or row['requestId'] not in {t['id'] for t in selected}
                or row.get('request') != task['request'] or row.get('planSha256') != child['planSha256']
                or row['requestId'] in seen or row['requestId'] in success):
            raise ValueError('Repair evidence duplicates or changes an original request')
        seen.add(row['requestId'])
        if row.get('status') == 'complete':
            success.add(row['requestId'])
        elif row.get('status') not in ('failed', *a.UNCERTAIN):
            raise ValueError('Unknown repair attempt status')
    counts = Counter(tasks[key]['request']['roomType'] for key in success)
    cells = [{'platform': 'lambda', 'roomType': room, 'complete': counts[room],
              'target': sum(t['request']['roomType'] == room for t in parent['requests'])}
             for room in a.ROOMS]
    return {'phase': 'authoritative', 'planSha256': child['planSha256'], 'cells': cells,
            'complete': len(success) == 5000, 'attempts': len(parent_rows) + len(child_rows),
            'failedAttempts': sum(r['status'] == 'failed' for r in parent_rows + child_rows),
            'unknownAttempts': sum(r['status'] in a.UNCERTAIN for r in parent_rows + child_rows),
            'platforms': ['lambda'], 'parentEvidenceReadback': 'not performed; status uses frozen ledger metadata'}


def validate_source_bridge(parent, snapshot, old_provenance, new_provenance, receipt, runtime):
    """Check the exact audited core patch and all execution-file deltas."""
    import subprocess
    old = parent['configuration']['runtimeSnapshot']
    if (a.file_digest(old_provenance) != old['provenanceSha256']
            or a.file_digest(new_provenance) != snapshot['provenanceSha256']):
        raise ValueError('Source provenance bytes changed')
    before, after = a.read(old_provenance), a.read(new_provenance)
    old_files, new_files = before['files'], after['files']
    differences = {key: {'from': old_files.get(key), 'to': new_files.get(key)}
                   for key in set(old_files) | set(new_files) if old_files.get(key) != new_files.get(key)}
    name = 'modules/support_settlement.py'
    if (set(differences) != {name} or differences[name]['from']['sha256'] != OLD_SUPPORT_SHA256
            or differences[name]['to']['sha256'] != NEW_SUPPORT_SHA256):
        raise ValueError('Model source differs beyond the exact reviewed support settlement patch')
    if (old['files'] != {k: v['sha256'] for k, v in old_files.items()}
            or snapshot['files'] != {k: v['sha256'] for k, v in new_files.items()}):
        raise ValueError('Runtime file hashes differ from provenance')
    ignored_metadata = {'files', 'baselineCommit', 'channel', 'totalBytes'}
    if ({k: v for k, v in before.items() if k not in ignored_metadata}
            != {k: v for k, v in after.items() if k not in ignored_metadata}
            or before.get('baselineCommit') != old['sourceCommit']
            or after.get('baselineCommit') != snapshot['sourceCommit']
            or (before.get('channel') != after.get('channel')
                and (before.get('channel'), after.get('channel')) != ('main', 'detached'))
            or after.get('totalBytes') != before.get('totalBytes') + differences[name]['to']['bytes'] - differences[name]['from']['bytes']):
        raise ValueError('Model provenance metadata differs beyond the audited patch')
    ignored = {'sourceCommit', 'provenanceSha256', 'executionFiles', 'localHardware', 'files'}
    if ({k: v for k, v in old.items() if k not in ignored}
            != {k: v for k, v in snapshot.items() if k not in ignored} or snapshot.get('version') != '4.0.4'):
        raise ValueError('Version, dependencies or runtime environment changed')
    old_hw, new_hw = old['localHardware'], snapshot['localHardware']
    if ({k: v for k, v in old_hw.items() if k != 'memoryBytes'}
            != {k: v for k, v in new_hw.items() if k != 'memoryBytes'}
            or abs(old_hw['memoryBytes'] - new_hw['memoryBytes']) > 1024 * 1024
            or (old_hw['memoryBytes'] - new_hw['memoryBytes']) % 4096 != 0):
        raise ValueError('Local controller hardware differs beyond the observed page variation')
    execution = {k: {'from': old['executionFiles'].get(k), 'to': snapshot['executionFiles'].get(k)}
                 for k in set(old['executionFiles']) | set(snapshot['executionFiles'])
                 if old['executionFiles'].get(k) != snapshot['executionFiles'].get(k)}
    allowed = {'serverless/cloud_benchmark/authoritative.py',
               'serverless/cloud_benchmark/repair_continuation.py',
               'serverless/cloud_benchmark/progress.py',
               'serverless/cloud_benchmark/repair_parity.py'}
    if set(execution) - allowed or any(v['to'] is None for v in execution.values()):
        raise ValueError('Unreviewed execution source changed')
    paths = subprocess.run(['git', '-C', str(runtime), 'diff', '--name-only', '-z',
                            old['sourceCommit'], snapshot['sourceCommit']],
                           check=True, capture_output=True).stdout.decode('utf-8').split('\0')
    allowed_paths = allowed | {name, 'serverless/tests/test_authoritative_campaign.py',
                              'serverless/tests/test_repair_continuation.py', 'serverless/tests/test_repair_parity.py',
                              'serverless/tests/test_model_parity.py'}
    if set(paths) - (allowed_paths | {''}) or name not in paths:
        raise ValueError('Git source bridge contains unreviewed paths')
    expected = {'passed': True, 'parentPlanSha256': parent['planSha256'],
                'parentProvenanceSha256': old['provenanceSha256'],
                'runtimeProvenanceSha256': snapshot['provenanceSha256'],
                'parentSourceCommit': old['sourceCommit'], 'sourceCommit': snapshot['sourceCommit'],
                'modelChanges': differences, 'executionChanges': execution,
                'localHardware': {'from': old_hw, 'to': new_hw}}
    if receipt != expected:
        raise ValueError('Source bridge receipt does not bind exact source and execution changes')


def validate(plan, root, verify_runtime=True, metadata_only=False):
    """Revalidate both immutable segments and the full cumulative ledger prefix."""
    import re
    parent_root = Path(plan['parent']['root'])
    parent = a.load_plan(parent_root, verify_runtime=False)
    if (parent['planSha256'] != plan['parent']['planSha256']
            or a.digest(parent['requests']) != plan['parent']['requestsSha256']):
        raise ValueError('Original continuation plan or allocation changed')
    config = plan['configuration']
    previous = parent['configuration']
    for key in ('budgetRoot', 'budgetUSD', 'rateCard', 'region', 'profile', 'bucket',
                'lambdaConcurrency', 'memoryMB', 'ephemeralMB', 'objectCountDefinition',
                'objectCountPolicy', 'outputArchive', 'publicRunNamespace'):
        if config.get(key) != previous.get(key):
            raise ValueError('Repair must retain the original campaign setting: ' + key)
    if (plan.get('kind') != KIND or plan.get('phase') != 'authoritative'
            or plan.get('platforms') != ['lambda'] or plan.get('maxObjectCount') != 8
            or config['budgetUSD'] != 25.0 or config['lambdaConcurrency'] != 16
            or config['memoryMB'] != 4096 or config['ephemeralMB'] != 1024
            or not re.fullmatch(r'.+@sha256:[0-9a-f]{64}', config['image'])
            or config['image'] == previous['image'] or config['function'] == previous['function']
            or config['function'].rpartition(':')[0] != previous['function'].rpartition(':')[0]):
        raise ValueError('Invalid successor campaign settings')
    a.versioned_function(config['function'])
    budget = a.budget_document(plan)
    anchor = plan['budgetPrefix']
    snapshot_path = Path(root) / 'budget-snapshot.json'
    if a.file_digest(snapshot_path) != anchor['snapshotSha256']:
        raise ValueError('Frozen budget snapshot changed')
    snapshot = a.read(snapshot_path)
    for key in ('attempts', 'sessions'):
        if (len(snapshot.get(key, [])) != anchor[key + 'Count']
                or a.digest(snapshot.get(key, [])) != anchor[key + 'Sha256']):
            raise ValueError('Frozen budget snapshot does not match its prefix')
    # Status can report a newly uncertain child; dispatch cannot proceed with one.
    validate_budget_prefix(plan, budget, require_settled=not metadata_only)
    parent_rows = a.attempt_rows(parent_root, parent, 'lambda')
    if plan['requests'] != repair_scope(parent, parent_rows):
        raise ValueError('Frozen successor scope changed')
    if plan.get('timingPolicy') != parent['timingPolicy'] or plan.get('reviewPolicy') != parent['reviewPolicy']:
        raise ValueError('Timing or review policy changed')
    if verify_runtime:
        observed = a.runtime_snapshot(Path(config['runtime']), Path(config['provenance']), Path(config['blender']))
        if observed != config['runtimeSnapshot']:
            raise ValueError('Repair runtime differs from its frozen snapshot')
    bridge = plan['bridge']
    if a.file_digest(Path(bridge['path'])) != bridge['sha256']:
        raise ValueError('Source bridge receipt changed')
    validate_source_bridge(parent, config['runtimeSnapshot'], Path(previous['provenance']),
                           Path(config['provenance']), a.read(Path(bridge['path'])), Path(config['runtime']))
    for name, required in (('unit', 'unitTests'), ('blender', 'blenderTests'), ('parity', 'localLambdaParity')):
        entry = plan['qualification'][name]
        path = Path(entry['path'])
        if a.passed_gate(path, config['runtimeSnapshot']['provenanceSha256'], name, {required}) != entry['sha256']:
            raise ValueError('Qualification receipt changed: ' + name)
        doc = a.read(path)
        if (doc.get('parentPlanSha256') != parent['planSha256']
                or doc.get('sourceCommit') != config['runtimeSnapshot']['sourceCommit']
                or doc.get('runtimeSnapshotSha256') != a.digest(config['runtimeSnapshot'])
                or doc.get('function') != config['function'] or doc.get('image') != config['image']):
            raise ValueError('Qualification does not bind the repair configuration: ' + name)
    validate_gates(parent, config['runtimeSnapshot'], config, Path(bridge['path']),
                   Path(plan['qualification']['unit']['path']), Path(plan['qualification']['blender']['path']))
    if not metadata_only:
        verify_parent_completions(parent_root, parent, parent_rows)
        failure = next(row for row in parent_rows if row['requestId'] == FAILED_REQUEST)
        a.verify_attempt_evidence(parent_root, failure, parent)
        # The parity verifier checks the retained individual Lambda invocation
        # evidence and sampled geometry; the receipt alone is not sufficient.
        from serverless.cloud_benchmark import repair_parity
        repair_parity.verify_parity(a.read(Path(plan['qualification']['parity']['path'])), parent, plan, budget)
    return plan


def status(root, plan):
    parent_root = Path(plan['parent']['root'])
    parent = a.load_plan(parent_root, verify_runtime=False)
    rows = a.attempt_rows(parent_root, parent, 'lambda')
    child_rows = a.attempt_rows(root, plan, 'lambda')
    result = combined_status(parent, rows, plan, child_rows)
    budget = a.budget_document(plan)
    result.update(costPlusReservedUSD=a.spent(budget), budgetUSD=budget['budgetUSD'])
    return result


def export_evidence(root, plan, output):
    """Release each original request once, preserving its source segment."""
    if not status(root, plan)['complete']:
        raise ValueError('All 5000 original Lambda requests must be complete')
    parent_root = Path(plan['parent']['root'])
    parent = a.load_plan(parent_root, verify_runtime=False)
    parent_rows = a.attempt_rows(parent_root, parent, 'lambda')
    child_rows = a.attempt_rows(root, plan, 'lambda')
    verify_parent_completions(parent_root, parent, parent_rows)
    child_complete = a.verify_completed(root, plan, 'lambda', child_rows)
    if child_complete != {t['id'] for t in plan['requests']}:
        raise ValueError('Successor is incomplete or has duplicate successes')
    lookup = {r['requestId']: (parent_root, parent, r) for r in parent_rows if r['status'] == 'complete'}
    for row in child_rows:
        if row['status'] == 'complete':
            if row['requestId'] in lookup:
                raise ValueError('Original request has more than one successful segment')
            lookup[row['requestId']] = (root, plan, row)
    scenes = []
    for task in parent['requests']:
        source_root, source, row = lookup[task['id']]
        scenes.append({'requestId': task['id'], 'platform': 'lambda', 'request': task['request'],
                       'planSha256': source['planSha256'], 'sha256': row['sha256'],
                       'artifact': row['artifact'], 'scene': a.load_artifact(source_root, row, source)})
    budget = a.budget_document(plan)
    sessions = {'lambda': [s for s in budget.get('sessions', [])
                           if s['planSha256'] in {parent['planSha256'], plan['planSha256']}]}
    attempts = parent_rows + child_rows
    doc = {'schemaVersion': 1, 'kind': 'linked-repair-evidence-v1', 'complete': True,
           'sources': [{'planSha256': source['planSha256'], 'configuration': source['configuration']}
                       for source in (parent, plan)], 'parent': plan['parent'],
           'repairPlanSha256': plan['planSha256'], 'coverage': status(root, plan), 'scenes': scenes,
           'attempts': attempts, 'executionSessions': sessions, 'lambdaBudgetAccounting': budget,
           'authoritativeGenerationDate': a.generation_date(attempts, sessions),
           'generationDateTimezone': 'America/Toronto', 'timingPolicy': plan['timingPolicy'],
           'qualification': plan['qualification'], 'bridge': plan['bridge'], 'reviewApproved': False}
    doc['evidenceSha256'] = a.digest(doc)
    if output.exists() and a.read(output) != doc:
        raise ValueError('Existing export differs; preserve original evidence')
    output.parent.mkdir(parents=True, exist_ok=True)
    a.write_json(output, doc)
    return {'complete': True, 'scenes': len(scenes), 'attempts': len(attempts), 'evidenceSha256': doc['evidenceSha256']}


def validate_gates(parent, snapshot, config, bridge_path, unit_path, blender_path):
    """Validate audited source and the actual retained unit/Blender test evidence."""
    import re
    bridge_path = Path(bridge_path).resolve()
    previous = parent['configuration']
    a.versioned_function(config['function'])
    if (not re.fullmatch(r'.+@sha256:[0-9a-f]{64}', config['image'])
            or config['image'] == previous['image'] or config['function'] == previous['function']
            or config['function'].rpartition(':')[0] != previous['function'].rpartition(':')[0]):
        raise ValueError('Qualification requires a newly published function and immutable image')
    validate_source_bridge(parent, snapshot, Path(previous['provenance']), Path(config['provenance']),
                           a.read(bridge_path), Path(config['runtime']))
    result = {}
    for name, path, check in (('unit', unit_path, 'unitTests'), ('blender', blender_path, 'blenderTests')):
        path = Path(path).resolve()
        sha = a.passed_gate(path, snapshot['provenanceSha256'], name, {check})
        doc = a.read(path)
        if (doc.get('parentPlanSha256') != parent['planSha256']
                or doc.get('sourceCommit') != snapshot['sourceCommit']
                or doc.get('runtimeSnapshotSha256') != a.digest(snapshot)
                or doc.get('function') != config['function'] or doc.get('image') != config['image']):
            raise ValueError('Qualification does not bind the exact repair runtime: ' + name)
        evidence = doc.get('evidence')
        if not isinstance(evidence, list) or not evidence:
            raise ValueError('Qualification requires retained test evidence: ' + name)
        for item in evidence:
            if a.file_digest(Path(item['path'])) != item['sha256']:
                raise ValueError('Qualification test evidence changed: ' + name)
        result[name] = {'path': str(path), 'sha256': sha}
    return result


def freeze(args):
    """Publish a new immutable plan only after verifying every required proof."""
    import json
    import os
    import tempfile
    root, parent_root = args.root.resolve(), args.parent.resolve()
    if root.exists() or root == parent_root or root.is_relative_to(parent_root) or parent_root.is_relative_to(root):
        raise ValueError('Repair root must be new and separate from the parent')
    parent = a.load_plan(parent_root, verify_runtime=False)
    budget_root = Path(parent['configuration']['budgetRoot']).resolve()
    if root == budget_root or root.is_relative_to(budget_root) or budget_root.is_relative_to(root):
        raise ValueError('Repair root must be separate from the cumulative budget')
    with a.run_lock(budget_root):
        # Re-read inside the shared budget lock; no previous history may change.
        parent = a.load_plan(parent_root, verify_runtime=False)
        budget_path = Path(parent['configuration']['budgetRoot']) / 'budget.json'
        raw = budget_path.read_bytes()
        budget = a.read(budget_path)
        rows = a.attempt_rows(parent_root, parent, 'lambda')
        selected = repair_scope(parent, rows)
        snapshot = a.runtime_snapshot(args.runtime.resolve(), args.provenance.resolve(), args.blender.resolve())
        config = dict(parent['configuration'])
        config.update(runtime=str(args.runtime.resolve()), provenance=str(args.provenance.resolve()),
                      blender=str(args.blender.resolve()), runtimeSnapshot=snapshot,
                      function=args.function, image=args.image)
        a.versioned_function(config['function'])
        gates = validate_gates(parent, snapshot, config, args.bridge, args.unit, args.blender_gate)
        parity_path = args.parity.resolve()
        gates['parity'] = {'path': str(parity_path), 'sha256': a.file_digest(parity_path)}
        prefix = {key + suffix: value for key in ('attempts', 'sessions')
                  for suffix, value in (('Count', len(budget.get(key, []))),
                                        ('Sha256', a.digest(budget.get(key, []))))}
        import hashlib
        prefix['snapshotSha256'] = hashlib.sha256(raw).hexdigest()
        body = {'schemaVersion': 1, 'kind': KIND, 'platforms': ['lambda'], 'phase': 'authoritative',
                'maxObjectCount': 8, 'parent': {'root': str(parent_root), 'planSha256': parent['planSha256'],
                    'requestsSha256': a.digest(parent['requests'])}, 'requests': selected,
                'configuration': config, 'budgetPrefix': prefix,
                'bridge': {'path': str(args.bridge.resolve()), 'sha256': a.file_digest(args.bridge)},
                'parity': {'root': str(args.parity_root.resolve())}, 'qualification': gates,
                'timingPolicy': parent['timingPolicy'], 'reviewPolicy': parent['reviewPolicy']}
        body['planSha256'] = a.digest(body)
        # Fail before creating any publication directory if spending is uncertain.
        validate_budget_prefix(body, budget)
        root.parent.mkdir(parents=True, exist_ok=True)
        with tempfile.TemporaryDirectory(prefix='.repair-stage-', dir=root.parent) as temp:
            stage = Path(temp) / 'publication'
            stage.mkdir()
            (stage / 'budget-snapshot.json').write_bytes(raw)
            (stage / 'plan.json').write_text(json.dumps(body, sort_keys=True, separators=(',', ':')), encoding='utf-8')
            validate(body, stage, verify_runtime=True)
            os.rename(stage, root)
        return body


def main():
    import argparse
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('command', choices=('freeze',))
    for name in ('root', 'parent', 'runtime', 'provenance', 'blender', 'bridge', 'unit', 'blender-gate', 'parity', 'parity-root'):
        parser.add_argument('--' + name, type=Path, required=True)
    parser.add_argument('--function', required=True)
    parser.add_argument('--image', required=True)
    args = parser.parse_args()
    print(freeze(args)['planSha256'])


if __name__ == '__main__':
    main()

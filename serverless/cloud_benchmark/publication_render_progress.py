"""Standard-library-only corrected selection projection for local monitors."""
import hashlib
import json
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
ORIGINAL = ROOT / '.codex/publication-render-20261209'
STATE = ROOT / '.codex/publication-render-supplement-20261210'
PROTOCOL = '97264c15393835e6cdedac5a9770c7f46b78ec7e8ef131351ffc41e6f19147e8'
SEALED = 'f22923725aac9f87a5cacddc7f492dc3645c4ea9cedd857f59634eb216a218c1'
EXTRA = 'soilie-local-common-targeted-0034'
COMPARISONS = {'set-a': 'LayoutGPT', 'set-b': 'Infinigen'}


def corrected_progress(status_path, status):
    """Count corrected pairs from unique verified room IDs, never legacy totals.

    The optional binding is installed after authenticated immutable R2 readback.
    This local projection is display evidence and cannot skip render work.
    """
    if Path(status_path).resolve() != (ORIGINAL / 'status.json').resolve():
        return status
    state = Path(status_path).parent.parent / STATE.name
    if not (state / 'binding.json').is_file():
        return status
    raw = (state / 'binding.json').read_bytes()
    supervisor = json.loads((state / 'supervisor.json').read_bytes())
    doc = json.loads(raw)
    if (hashlib.sha256(raw).hexdigest() != supervisor['bindingSha256']
            or doc['protocolSha256'] != PROTOCOL or doc['sealedManifestSha256'] != SEALED
            or doc['originalSelectionSha256'] != status['selectionSha256']):
        raise ValueError('Corrected display binding differs')
    rows = {row['sceneId']: row for row in doc['rooms']}
    pair_ids = [pid for row in rows.values() for pid in row['pairIds']]
    groups = {platform + '/' + room: {'done': 0, 'total': 0}
              for platform in ('local', 'lambda') for room in ('bedroom', 'living_room')}
    if (len(rows) != len(doc['rooms']) or len(rows) != 386 or len(pair_ids) != 480
            or len(set(pair_ids)) != 480 or doc['additionalRoomIds'] != [EXTRA]
            or any(row['group'] not in groups for row in rows.values())):
        raise ValueError('Corrected display membership differs')
    done = set(status['completed'])
    if not done <= set(rows) - {EXTRA}:
        raise ValueError('Original display includes an unselected room')
    worker_path = state / 'status.json'
    worker = json.loads(worker_path.read_bytes()) if worker_path.is_file() else {}
    if worker:
        if worker['selectionSha256'] != doc['selectionSha256'] or not set(worker['completed']) <= {EXTRA}:
            raise ValueError('Supplemental display scope differs')
        done.update(worker['completed'])
    conditions = {f'{baseline} {kind}': {'done': 0, 'total': 0}
                  for baseline in COMPARISONS.values() for kind in ('bedroom', 'living room')}
    for sid, row in rows.items():
        groups[row['group']]['total'] += 1
        groups[row['group']]['done'] += int(sid in done)
        kind = row['group'].split('/')[1].replace('_', ' ')
        for pair_id in row['pairIds']:
            baseline = COMPARISONS[pair_id.split(':', 1)[0]]
            condition = conditions[f'{baseline} {kind}']
            condition['total'] += 1
            condition['done'] += int(sid in done)
    if any(condition['total'] != 120 for condition in conditions.values()):
        raise ValueError('Corrected publication pair counts differ by condition')
    result = dict(status, rooms=len(rows), pairs=len(pair_ids), groups=groups,
                  pairConditions=conditions,
                  completed=sorted(done), coveredPairs=sum(len(rows[sid]['pairIds']) for sid in done),
                  originalSelectionSha256=status['selectionSha256'], selectionSha256=doc['selectionSha256'],
                  supplementPhase=supervisor['phase'])
    if status['phase'] == 'complete' or (worker and (
            worker.get('active') == EXTRA or worker.get('failed') or EXTRA in worker['completed'])):
        result['phase'] = (worker.get('phase') if worker.get('phase') != 'complete' else None) or supervisor['phase']
        result['active'] = worker.get('active')
        result['failed'] = {**status.get('failed', {}), **worker.get('failed', {})}
        result['updatedAt'] = worker.get('updatedAt', status.get('updatedAt'))
        if supervisor['phase'] == 'requires attention':
            result['phase'] = 'requires attention'
        if result['active'] == EXTRA:
            result['stagingRoot'] = str(state / 'staging')
    return result

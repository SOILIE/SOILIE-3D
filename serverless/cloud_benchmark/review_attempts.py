"""Immutable retries of unusable judgments on exactly one frozen assignment.

Attempt one retains the original storage layout. Later attempts isolate their
dispatch and raw captures; only a validated answer enters the single canonical
checkpoint. A reservation without a terminal observation never permits retry.
"""
from __future__ import annotations

import json
import re

from serverless.cloud_benchmark.review_r2 import BUCKET, Vault, sha
from serverless.cloud_benchmark import review_agent_packet as packets


def _identity(assignment_id, attempt):
    if not isinstance(assignment_id, str) or not re.fullmatch(r'[A-Za-z0-9_-]{1,128}', assignment_id):
        raise ValueError('Unsafe review assignment')
    if type(attempt) is not int or attempt < 1:
        raise ValueError('Attempt must be a positive integer')


class _AttemptClient:
    """Translate only per-attempt transport; frozen inputs/checkpoint stay shared.

    Listing results remain in the logical layout understood by the existing
    immutable broker. No object is renamed, overwritten, or removed in R2.
    """
    def __init__(self, client, prefix, assignment_id, attempt):
        self.client = client
        self.routes = []
        if attempt > 1:
            physical = prefix + f'attempts/{assignment_id}/{attempt}/'
            for category in ('agent-dispatches', 'agent-deliveries', 'acquisitions', 'capture-bytes'):
                self.routes.append((prefix + f'{category}/{assignment_id}/', physical + category + '/'))

    def physical(self, key):
        for logical, physical in self.routes:
            if key.startswith(logical):
                return physical + key[len(logical):]
        return key

    def logical(self, key):
        for logical, physical in self.routes:
            if key.startswith(physical):
                return logical + key[len(physical):]
        return key

    def get_object(self, **kwargs):
        return self.client.get_object(**{**kwargs, 'Key': self.physical(kwargs['Key'])})

    def put_object(self, **kwargs):
        return self.client.put_object(**{**kwargs, 'Key': self.physical(kwargs['Key'])})

    def get_paginator(self, operation):
        if operation != 'list_objects_v2':
            raise ValueError('Unexpected attempt operation')
        return self

    def paginate(self, **kwargs):
        prefix = kwargs['Prefix']
        # Existing broker requests both assignment-specific and global dispatch
        # scans. Its recovery API is always called assignment-specifically here.
        for page in self.client.get_paginator('list_objects_v2').paginate(
                **{**kwargs, 'Prefix': self.physical(prefix)}):
            yield {**page, 'Contents': [{**item, 'Key': self.logical(item['Key'])}
                                       for item in page.get('Contents', [])]}


class AttemptVault(Vault):
    def __init__(self, vault, assignment_id, attempt):
        _identity(assignment_id, attempt)
        self.base = vault
        self.assignment_id, self.attempt = assignment_id, attempt
        super().__init__(_AttemptClient(vault.client, vault.prefix, assignment_id, attempt),
                         vault.prefix.split('/')[1], vault.owner)

    def validate_subagent_reservation(self, assignment_id, receipt):
        if assignment_id != self.assignment_id or receipt.get('attempt', 1) != self.attempt:
            raise ValueError('Accepted receipt attempt identity differs')
        return super().validate_subagent_reservation(assignment_id, receipt)


def attempt_vault(vault, assignment_id, attempt):
    return AttemptVault(vault, assignment_id, attempt)


def _keys(vault, suffix):
    for page in vault.client.get_paginator('list_objects_v2').paginate(Bucket=BUCKET, Prefix=vault.prefix + suffix):
        for item in page.get('Contents', []):
            yield item['Key']


def recover_attempts(vault, assignment_id):
    """Read and validate all archived dispatches, including original attempt one."""
    _identity(assignment_id, 1)
    numbers = {1}
    prefix = vault.prefix + f'attempts/{assignment_id}/'
    for key in _keys(vault, f'attempts/{assignment_id}/'):
        parts = key[len(prefix):].split('/')
        if (len(parts) < 3 or not re.fullmatch(r'[1-9][0-9]*', parts[0])
                or int(parts[0]) < 2):
            raise ValueError('Unknown review attempt artifact')
        numbers.add(int(parts[0]))
    result = []
    for attempt in sorted(numbers):
        records = packets.recover_dispatches(attempt_vault(vault, assignment_id, attempt), assignment_id)
        for record in records:
            terminal = record['terminal']
            if terminal is not None and (terminal.get('status') != 'terminal_unscored_failure'
                                         or terminal.get('counted') is not False
                                         or not isinstance(terminal.get('reason'), str)
                                         or not terminal['reason'].strip()):
                raise ValueError('Attempt has no definite terminal unusable observation')
            result.append({**record, 'assignmentId': assignment_id, 'attempt': attempt})
    # A prepared packet may exist without reservation; that is safe to prepare
    # again. Reserved attempt numbers, however, must form one unbroken chain.
    if result and [row['attempt'] for row in result] != list(range(1, result[-1]['attempt'] + 1)):
        raise ValueError('Review attempt reservation chain is incomplete')
    return result


def next_attempt(vault, assignment_id, manifest_sha):
    """Return next eligible ordinal, refusing accepted or uncertain execution."""
    _identity(assignment_id, 1)
    vault.check_owner()
    _, order, frozen_captured, frozen_responses = _frozen_snapshot(vault, manifest_sha)
    if assignment_id not in order:
        raise ValueError('Unknown review assignment')
    if assignment_id in frozen_captured or assignment_id in frozen_responses:
        raise ValueError('Sealed execution requires reconciliation')
    checkpoint = vault.prefix + f'checkpoints/{assignment_id}.json'
    if checkpoint in _keys(vault, f'checkpoints/{assignment_id}.json'):
        raise ValueError('An accepted checkpoint already exists')
    records = recover_attempts(vault, assignment_id)
    for row in records:
        if row['terminal'] is None:
            raise ValueError('Unresolved dispatch requires reconciliation')
    if not records and any(_keys(vault, f'acquisitions/{assignment_id}/')):
        raise ValueError('Unresolved capture requires reconciliation')
    return len(records) + 1


def _frozen_snapshot(vault, manifest_sha):
    # Immutable sealed membership is safe to reuse only under the identical
    # owner/protocol/manifest tuple. Export and reservation still independently
    # reconstruct and validate the actual frozen source bytes before a spawn.
    identity = (vault.prefix, vault.owner, manifest_sha)
    cached = getattr(vault, '_retry_frozen_snapshot', None)
    if cached is None or cached[0] != identity:
        cached = (identity, packets._load_queue_snapshot(vault, manifest_sha))
        vault._retry_frozen_snapshot = cached
    return cached[1]


def export_attempt(vault, assignment_id, manifest_sha, attempt, scratch=None):
    if next_attempt(vault, assignment_id, manifest_sha) != attempt:
        raise ValueError('Attempt is not the next terminal-successor')
    view = attempt_vault(vault, assignment_id, attempt)
    result = packets.export_packet(view, assignment_id, manifest_sha, scratch)
    return {**result, 'attempt': attempt, 'archiveKey': view.client.physical(result['archiveKey'])}


def begin_attempt(vault, assignment_id, manifest_sha, attempt, packet_path, packet_sha256):
    view = attempt_vault(vault, assignment_id, attempt)
    existing = packets.recover_dispatches(view, assignment_id)
    if existing:
        return {**existing[0], 'attempt': attempt}
    if next_attempt(vault, assignment_id, manifest_sha) != attempt:
        raise ValueError('Attempt is not the next terminal-successor')
    return {**packets.begin_dispatch(view, assignment_id, manifest_sha, packet_path, packet_sha256),
            'attempt': attempt}


def fail_attempt(vault, assignment_id, attempt, reason, raw_response=None):
    checkpoint = vault.prefix + f'checkpoints/{assignment_id}.json'
    if checkpoint in _keys(vault, f'checkpoints/{assignment_id}.json'):
        raise ValueError('An accepted checkpoint cannot become a failed attempt')
    return {**packets.record_dispatch_failure(attempt_vault(vault, assignment_id, attempt),
                                              assignment_id, reason, raw_response), 'attempt': attempt}


def evict_attempt(vault, assignment_id, attempt, packet_path, archive_key, packet_sha256):
    view = attempt_vault(vault, assignment_id, attempt)
    return packets.evict_packet(view, packet_path, view.client.logical(archive_key), packet_sha256)


def read_attempt_markers(vault, assignment_ids):
    """Four paginated scans, no historical payload downloads or judgments."""
    known = set(assignment_ids)
    records = {name: {} for name in assignment_ids}
    checkpoints = set()
    unexpected = 0
    for category in ('agent-dispatches/', 'acquisitions/', 'checkpoints/', 'attempts/'):
        prefix = vault.prefix + category
        for page in vault.client.get_paginator('list_objects_v2').paginate(Bucket=BUCKET, Prefix=prefix):
            for item in page.get('Contents', []):
                parts = item['Key'][len(prefix):].split('/')
                attempt = 1
                if category == 'checkpoints/':
                    name = parts[0].removesuffix('.json')
                    if len(parts) != 1 or parts[0] != name + '.json' or name not in known:
                        unexpected += 1
                    else:
                        checkpoints.add(name)
                    continue
                name = parts[0]
                namespace = category.rstrip('/')
                if category == 'attempts/':
                    if len(parts) < 4 or not re.fullmatch(r'[1-9][0-9]*', parts[1]) or int(parts[1]) < 2:
                        unexpected += 1
                        continue
                    attempt, namespace, parts = int(parts[1]), parts[2], [parts[0], *parts[3:]]
                if name not in known:
                    unexpected += 1
                    continue
                state = records[name].setdefault(attempt, {'reserved': False, 'terminal': False, 'captured': False,
                                                         'reservedAt': None})
                if namespace == 'agent-dispatches' and len(parts) == 2:
                    if parts[1] == 'reservation.json':
                        state['reserved'], state['reservedAt'] = True, item.get('LastModified')
                    elif parts[1] == 'terminal.json':
                        state['terminal'] = True
                    elif parts[1] != 'failure-response.bin':
                        unexpected += 1
                elif namespace == 'acquisitions' and len(parts) == 2:
                    state['captured'] = True
                elif namespace not in ('agent-deliveries', 'capture-bytes'):
                    unexpected += 1
    return records, checkpoints, unexpected


class AttemptQueuePlanner:
    """Pin shared metadata once; refresh only marker keys between waves."""
    def __init__(self, vault, manifest_sha):
        self.vault, self.manifest_sha = vault, manifest_sha
        self.snapshot = _frozen_snapshot(vault, manifest_sha)

    def plan(self, *, slots=3, limit=None):
        return plan_attempt_queue(self.vault, self.manifest_sha, slots=slots, limit=limit, _snapshot=self.snapshot)


def plan_attempt_queue(vault, manifest_sha, *, slots=3, limit=None, _snapshot=None):
    """Retry unusable attempts first; frozen order within retry/new groups."""
    if type(slots) is not int or not 1 <= slots <= 64:
        raise ValueError('Slots must be an integer between 1 and 64')
    if limit is not None and (type(limit) is not int or not 0 <= limit <= 64):
        raise ValueError('Limit must be an integer between 0 and 64')
    vault.check_owner()
    _, order, captured, responses = _snapshot or _frozen_snapshot(vault, manifest_sha)
    markers, checkpointed, unexpected = read_attempt_markers(vault, order)
    if unexpected:
        raise ValueError('Unknown review progress artifact')
    retries, unopened, busy = [], [], 0
    for assignment_id in order:
        if assignment_id in checkpointed:
            continue
        if assignment_id in captured or assignment_id in responses:
            busy += 1
            continue
        records = markers[assignment_id]
        reserved = sorted(number for number, state in records.items() if state['reserved'])
        # Prepared packet archives are harmless. An orphan terminal/capture,
        # hole, or any unresolved predecessor is advisory busy, never eligible.
        if (reserved and reserved != list(range(1, reserved[-1] + 1))
                or any((state['terminal'] or state['captured']) and not state['reserved'] for state in records.values())
                or any(state['reserved'] and not state['terminal'] for state in records.values())):
            busy += 1
            continue
        entry = {'assignmentId': assignment_id, 'attempt': reserved[-1] + 1 if reserved else 1}
        (retries if reserved else unopened).append(entry)
    available = max(0, slots - busy)
    maximum = available if limit is None else min(available, limit)
    selected = (retries + unopened)[:maximum]
    return {'status': 'attempt_queue_plan_only', 'protocolSha256': vault.prefix.split('/')[1],
            'manifestSha256': manifest_sha, 'selectedAttempts': selected,
            'selectedAssignmentIds': [row['assignmentId'] for row in selected],
            'busy': busy, 'availableCapacity': available, 'slots': slots,
            'totalAssignments': len(order), 'checkpointedAssignments': len(checkpointed),
            'launchAuthorized': False, 'reviewCalls': 0, 'cloudWrites': 0}


def finalize_attempt(vault, root, assignment_id, manifest_sha, capture_dir, packet_path, packet_sha, attempt):
    """Use the normal frozen validators with a direct attempt identity in receipt."""
    from serverless.cloud_benchmark.review_r2 import finalize_subagent
    return {**finalize_subagent(attempt_vault(vault, assignment_id, attempt), root, assignment_id,
                               manifest_sha, capture_dir, packet_path, packet_sha), 'attempt': attempt}


def main():
    import argparse
    import os
    from serverless.cloud_benchmark.research_storage import ENDPOINT, r2_client
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--credentials', required=True)
    parser.add_argument('--protocol-sha256', required=True)
    parser.add_argument('--owner', required=True)
    sub = parser.add_subparsers(dest='command', required=True)
    plan = sub.add_parser('plan', help='Read-only retry-aware queue plan; never dispatches')
    plan.add_argument('--manifest-sha256', required=True)
    plan.add_argument('--slots', type=int, default=3)
    plan.add_argument('--limit', type=int)
    recover = sub.add_parser('recover', help='Read immutable attempt reservations and terminal observations')
    recover.add_argument('--assignment', required=True)
    args = parser.parse_args()
    os.environ['SOILIE_R2_CREDENTIAL_FILE'] = args.credentials
    os.environ['SOILIE_R2_ENDPOINT'] = ENDPOINT
    vault = Vault(r2_client().client, args.protocol_sha256, args.owner)
    if args.command == 'plan':
        result = plan_attempt_queue(vault, args.manifest_sha256, slots=args.slots, limit=args.limit)
    else:
        result = recover_attempts(vault, args.assignment)
    print(json.dumps(result))


if __name__ == '__main__':
    main()

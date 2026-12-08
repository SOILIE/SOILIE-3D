"""Collector-only, memory-bounded-in-lifetime export of one blinded judge packet.

This module neither launches judges nor certifies their provenance. Only the
neutral packet is child-visible; export receipts and R2 credentials stay with
collector orchestration. Instruction-only tool restrictions are not a sandbox.
"""
from __future__ import annotations

import argparse
import base64
from dataclasses import dataclass
import json
import os
from pathlib import Path
import re
import uuid

from botocore.exceptions import ClientError

from serverless.cloud_benchmark.review_r2 import Vault, sha, safe_relative, local_path
from serverless.cloud_benchmark.staged_pilot import digest, delivery_prompt
from serverless.cloud_benchmark.review_provider import compose_chatgpt_message, validate_protocol_execution


@dataclass(frozen=True)
class Delivery:
    """Private collector binding; never serialize this object into child input."""
    message: str
    image: bytes
    assignment_id: str
    protocol_sha256: str
    manifest_sha256: str
    review_execution: dict

    def neutral_bytes(self):
        return (json.dumps({'message': self.message,
                            'imagePngBase64': base64.b64encode(self.image).decode('ascii'),
                            'messageSha256': sha(self.message.encode('utf-8')),
                            'imageSha256': sha(self.image)}, sort_keys=True) + '\n').encode('utf-8')


def reconstruct(vault, assignment_id, manifest_sha):
    """Fetch frozen inputs in RAM, validate, and select exactly one PNG.

    Shared protocol/index/private retention bytes are never written to disk or
    included in the returned neutral packet. No local cache is trusted here.
    """
    if not re.fullmatch(r'[A-Za-z0-9_-]{1,128}', assignment_id):
        raise ValueError('Unsafe review assignment')
    vault.check_owner()
    raw = vault.get(vault.prefix + 'sealed.json')
    if sha(raw) != manifest_sha:
        raise ValueError('Frozen sealed manifest differs from package receipt')
    sealed = json.loads(raw)
    if sealed['owner'] != vault.owner:
        raise ValueError('Frozen review owner differs')
    files = {safe_relative(item['path']): item for item in sealed['files']}
    if len(files) != len(sealed['files']):
        raise ValueError('Duplicate sealed artifact path')

    def fetch(name):
        item = files[safe_relative(name)]
        # Sealed source artifacts must use their frozen canonical storage key.
        if 'key' in item:
            raise ValueError('Unexpected sealed artifact storage override')
        value = vault.get(vault.prefix + 'artifacts/' + safe_relative(name))
        if len(value) != item['bytes'] or sha(value) != item['sha256']:
            raise ValueError('Review artifact checksum mismatch')
        return value

    protocol = json.loads(fetch('protocol.json'))
    protocol_sha = digest(protocol)
    if (protocol_sha != json.loads(fetch('protocol-sha256.json'))['sha256']
            or vault.prefix != 'reviews/' + protocol_sha + '/'):
        raise ValueError('Frozen protocol identity differs')
    if digest(json.loads(fetch('private/retained-room-function.json'))) != protocol['retainedRoomFunctionSha256']:
        raise ValueError('Retained responses changed')
    validate_protocol_execution(protocol)
    if protocol.get('stage') != 'full_counterbalanced' or protocol.get('fullCampaignAuthorized') is not True:
        raise ValueError('A frozen authorized full review is required')
    audit = json.loads(fetch('diagram-audit.json'))
    packets = json.loads(fetch('packets/index.json'))
    preflight = json.loads(fetch('preflight.json'))
    if (audit.get('passed') is not True or audit.get('protocolSha256') != protocol_sha
            or preflight.get('passed') is not True or preflight.get('protocolSha256') != protocol_sha
            or preflight.get('packetIndexSha256') != digest(packets)):
        raise ValueError('Frozen diagram/packet audit differs')
    rows = [row for row in protocol['assignments'] if row['assignmentId'] == assignment_id]
    if len(rows) != 1:
        raise ValueError('Unknown review assignment')
    assignment = rows[0]
    # An export is not permission to repeat an execution that already exists.
    prefix = 'execution/' + assignment_id + '/'
    delivery_names = {'pair.png', 'prompt.txt', 'system.txt', 'message.txt'}
    if any(name == 'responses/' + assignment_id + '.json'
           or (name.startswith(prefix) and name[len(prefix):] not in delivery_names) for name in files):
        raise ValueError('Retained execution exists; recover instead of recollecting')
    paginator = vault.client.get_paginator('list_objects_v2')
    for suffix in ('acquisitions/' + assignment_id + '/', 'checkpoints/' + assignment_id + '.json'):
        for page in paginator.paginate(Bucket='soilie3d-publication-work', Prefix=vault.prefix + suffix):
            if any(not suffix.startswith('checkpoints/') or item['Key'] == vault.prefix + suffix
                   for item in page.get('Contents', [])):
                raise ValueError('Retained execution exists; recover instead of recollecting')
    packet = packets[assignment_id]
    image = fetch(packet['file'])
    if sha(image) != packet['imageSha256']:
        raise ValueError('Packet checksum mismatch')
    reviewer = next(row for row in protocol['reviewers'] if row['reviewerId'] == assignment['reviewerId'])
    message = compose_chatgpt_message(protocol, reviewer, delivery_prompt(protocol, assignment))
    return Delivery(message, image, assignment_id, protocol_sha, manifest_sha, protocol.get('reviewExecution', {}))


def export_packet(vault, assignment_id, manifest_sha, scratch=None):
    """Archive exact neutral payload before creating a fresh opaque local view."""
    delivery = reconstruct(vault, assignment_id, manifest_sha)
    raw = delivery.neutral_bytes()
    archive_key = vault.prefix + 'agent-deliveries/' + assignment_id + '/packet.json'
    vault.put(archive_key, raw)
    scratch = Path(scratch) if scratch is not None else Path(__file__).resolve().parents[2] / '.codex'
    # Only a new random directory is owned by this operation; never reuse a
    # caller-selected case directory that may contain another agent's work.
    scratch = scratch.resolve()
    project_scratch = (Path(__file__).resolve().parents[2] / '.codex').resolve()
    if not scratch.is_relative_to(project_scratch):
        raise ValueError('Packet working directory must be inside project .codex')
    scratch.mkdir(parents=True, exist_ok=True)
    folder = scratch / uuid.uuid4().hex
    folder.mkdir()
    path = local_path(folder, 'packet.json')
    with path.open('xb') as output:
        output.write(raw)
    return {'packetPath': str(path), 'packetSha256': sha(raw), 'archiveKey': archive_key,
            'assignmentId': assignment_id, 'protocolSha256': delivery.protocol_sha256,
            'manifestSha256': manifest_sha, 'messageSha256': sha(delivery.message.encode('utf-8')),
            'imageSha256': sha(delivery.image), 'reviewCalls': 0,
            'status': 'prepared_non_scoring', 'launchAuthorized': False}


def evict_packet(vault, packet_path, archive_key, packet_sha256):
    """Delete only exact exported bytes after a fresh authenticated R2 read."""
    path = Path(packet_path)
    scratch = (Path(__file__).resolve().parents[2] / '.codex').resolve()
    if (path.name != 'packet.json' or not re.fullmatch(r'[a-f0-9]{32}', path.parent.name)
            or not path.resolve().is_relative_to(scratch)):
        raise ValueError('Not an owned neutral packet path')
    local_path(scratch, path.absolute().relative_to(scratch).as_posix())
    if set(path.parent.iterdir()) != {path}:
        raise ValueError('Packet directory contains unrelated files')
    if not re.fullmatch(re.escape(vault.prefix) + r'agent-deliveries/[A-Za-z0-9_-]{1,128}/packet\.json', archive_key):
        raise ValueError('Archive key escaped frozen run')
    vault.check_owner()
    remote = vault.get(archive_key)
    if sha(remote) != packet_sha256 or path.read_bytes() != remote:
        raise ValueError('Local packet differs from authenticated archive')
    path.unlink()
    path.parent.rmdir()
    return {'evicted': True, 'remotePacketPreserved': True, 'reviewCalls': 0}



def _dispatch_prefix(vault, assignment_id):
    if not re.fullmatch(r'[A-Za-z0-9_-]{1,128}', assignment_id):
        raise ValueError('Unsafe review assignment')
    return vault.prefix + 'agent-dispatches/' + assignment_id + '/'


def recover_dispatches(vault, assignment_id=None):
    """Read immutable dispatch identities; recovery never returns a launcher."""
    from serverless.cloud_benchmark.review_r2 import BUCKET
    vault.check_owner()
    prefix = (_dispatch_prefix(vault, assignment_id) if assignment_id is not None
              else vault.prefix + 'agent-dispatches/')
    records = []
    paginator = vault.client.get_paginator('list_objects_v2')
    for page in paginator.paginate(Bucket=BUCKET, Prefix=prefix):
        for item in page.get('Contents', []):
            if not item['Key'].endswith('/reservation.json'):
                continue
            reservation = json.loads(vault.get(item['Key']))
            expected = _dispatch_prefix(vault, reservation['assignmentId'])
            if (item['Key'] != expected + 'reservation.json' or reservation['owner'] != vault.owner
                    or reservation['protocolSha256'] != vault.prefix.split('/')[1]):
                raise ValueError('Dispatch reservation identity differs')
            terminal = None
            for terminal_page in paginator.paginate(Bucket=BUCKET, Prefix=expected + 'terminal.json'):
                for entry in terminal_page.get('Contents', []):
                    if entry['Key'] == expected + 'terminal.json':
                        terminal = json.loads(vault.get(entry['Key']))
                        if (terminal.get('reservationSha256') != sha(json.dumps(reservation, sort_keys=True).encode())
                                or terminal.get('owner') != vault.owner):
                            raise ValueError('Dispatch terminal identity differs')
                        if terminal.get('rawResponseSha256') is not None:
                            raw_key = expected + 'failure-response.bin'
                            if (terminal.get('rawResponseKey') != raw_key
                                    or sha(vault.get(raw_key)) != terminal['rawResponseSha256']):
                                raise ValueError('Retained dispatch failure response differs')
            records.append({'status': 'terminal_unscored_failure' if terminal else 'reconciliation_required',
                            'reservation': reservation, 'terminal': terminal, 'launchAuthorized': False})
    return sorted(records, key=lambda item: item['reservation']['assignmentId'])


def begin_dispatch(vault, assignment_id, manifest_sha, packet_path, packet_sha256):
    """Authorize one spawn only after an atomic immutable R2 reservation.

    This reservation never expires or recycles. A timeout or crash after the
    conditional write has an uncertain outcome and requires reconciliation,
    even when the collector did not receive this function's return value.
    """
    from serverless.cloud_benchmark.review_r2 import BUCKET
    prefix = _dispatch_prefix(vault, assignment_id)
    existing = recover_dispatches(vault, assignment_id)
    if existing:
        return existing[0]
    delivery = reconstruct(vault, assignment_id, manifest_sha)
    if (delivery.review_execution.get('schemaVersion') != 4
            or delivery.review_execution.get('declared', {}).get('provider') != 'codex-subagent'):
        raise ValueError('An explicitly frozen isolated-subagent review is required')
    raw = delivery.neutral_bytes()
    path = Path(packet_path)
    scratch = (Path(__file__).resolve().parents[2] / '.codex').resolve()
    local_path(scratch, path.absolute().relative_to(scratch).as_posix())
    if path.name != 'packet.json' or not re.fullmatch(r'[a-f0-9]{32}', path.parent.name):
        raise ValueError('Not an owned neutral packet path')
    if sha(raw) != packet_sha256 or path.read_bytes() != raw:
        raise ValueError('Prepared neutral packet differs from frozen source')
    archive_key = vault.prefix + 'agent-deliveries/' + assignment_id + '/packet.json'
    if vault.get(archive_key) != raw:
        raise ValueError('Prepared neutral archive differs from frozen source')
    launcher = launcher_message(str(path), packet_sha256)
    task_name = 'judge_' + uuid.uuid4().hex
    reservation = {'schemaVersion': 1, 'owner': vault.owner, 'assignmentId': assignment_id,
                   'protocolSha256': delivery.protocol_sha256, 'manifestSha256': manifest_sha,
                   'packetSha256': packet_sha256, 'packetArchiveKey': archive_key, 'packetPath': str(path),
                   'launcherMessageSha256': sha(launcher.encode('utf-8')), 'taskName': task_name,
                   'model': 'gpt-6.2-astra', 'reasoningEffort': 'max', 'forkTurns': 'none'}
    reservation_raw = json.dumps(reservation, sort_keys=True).encode()
    try:
        # Vault.put intentionally treats identical replay as successful; dispatch
        # authorization cannot do that. Only the first conditional create wins.
        vault.client.put_object(Bucket=BUCKET, Key=prefix + 'reservation.json', Body=reservation_raw,
                                IfNoneMatch='*', ContentType='application/json', CacheControl='no-store')
    except ClientError as error:
        if error.response.get('Error', {}).get('Code') not in ('412', 'PreconditionFailed'):
            raise
        found = recover_dispatches(vault, assignment_id)
        if not found:
            raise ValueError('Dispatch conflict requires reconciliation') from error
        return found[0]
    if vault.get(prefix + 'reservation.json') != reservation_raw:
        raise ValueError('Dispatch reservation differs; reconciliation required')
    return {'status': 'launch_authorized_once', 'launchAuthorized': True, 'reservation': reservation,
            'spawn': {'task_name': task_name, 'fork_turns': 'none', 'model': 'gpt-6.2-astra',
                      'reasoning_effort': 'max', 'message': launcher}}


def record_dispatch_failure(vault, assignment_id, reason, raw_response=None):
    """Retain an unscored terminal failure without releasing its reservation.

    This records collector observations, never a judgment or provider proof.
    A real partial/failed response may be retained verbatim before the terminal
    marker; conflicting bytes fail closed and the caller keeps its local copy.
    """
    if not isinstance(reason, str) or not reason.strip():
        raise ValueError('A terminal failure reason is required')
    records = recover_dispatches(vault, assignment_id)
    if len(records) != 1:
        raise ValueError('An existing dispatch reservation is required')
    reservation = records[0]['reservation']
    prefix = _dispatch_prefix(vault, assignment_id)
    raw_sha = None
    if raw_response is not None:
        if not isinstance(raw_response, bytes):
            raise ValueError('Retained raw response must be bytes')
        raw_sha = sha(raw_response)
        vault.put(prefix + 'failure-response.bin', raw_response)
    terminal = {'schemaVersion': 1, 'owner': vault.owner, 'status': 'terminal_unscored_failure',
                'reservationSha256': sha(json.dumps(reservation, sort_keys=True).encode()),
                'reason': reason, 'rawResponseSha256': raw_sha,
                'rawResponseKey': prefix + 'failure-response.bin' if raw_sha is not None else None, 'counted': False}
    vault.put(prefix + 'terminal.json', json.dumps(terminal, sort_keys=True).encode())
    return recover_dispatches(vault, assignment_id)[0]



def _load_queue_snapshot(vault, manifest_sha):
    vault.check_owner()
    sealed_raw = vault.get(vault.prefix + 'sealed.json')
    if sha(sealed_raw) != manifest_sha:
        raise ValueError('Frozen sealed manifest differs from package receipt')
    sealed = json.loads(sealed_raw)
    if sealed['owner'] != vault.owner:
        raise ValueError('Frozen review owner differs')
    files = {safe_relative(item['path']): item for item in sealed['files']}
    if len(files) != len(sealed['files']):
        raise ValueError('Duplicate sealed artifact path')
    def read_frozen(name):
        item = files[name]
        if 'key' in item:
            raise ValueError('Unexpected sealed artifact storage override')
        raw = vault.get(vault.prefix + 'artifacts/' + name)
        if len(raw) != item['bytes'] or sha(raw) != item['sha256']:
            raise ValueError('Review artifact checksum mismatch')
        return json.loads(raw)
    protocol = read_frozen('protocol.json')
    protocol_sha = digest(protocol)
    if (protocol_sha != read_frozen('protocol-sha256.json')['sha256']
            or vault.prefix != 'reviews/' + protocol_sha + '/'):
        raise ValueError('Frozen protocol identity differs')
    validate_protocol_execution(protocol)
    if (protocol.get('stage') != 'full_counterbalanced' or protocol.get('fullCampaignAuthorized') is not True
            or protocol.get('reviewExecution', {}).get('schemaVersion') != 4):
        raise ValueError('An authorized frozen isolated-subagent review is required')
    order = [row['assignmentId'] for row in protocol['assignments']]
    order_set = set(order)
    if len(order_set) != len(order):
        raise ValueError('Duplicate frozen assignment identity')
    for assignment_id in order:
        _dispatch_prefix(vault, assignment_id)
    captured, sealed_responses = set(), set()
    delivery_names = {'pair.png', 'prompt.txt', 'system.txt', 'message.txt'}
    for name in files:
        parts = name.split('/')
        if len(parts) >= 3 and parts[0] == 'execution' and '/'.join(parts[2:]) not in delivery_names:
            captured.add(parts[1])
        if len(parts) == 2 and parts[0] == 'responses' and parts[1].endswith('.json'):
            sealed_responses.add(parts[1][:-5])
    return protocol_sha, tuple(order), frozenset(captured), frozenset(sealed_responses)


class QueuePlanner:
    """Keep only pinned assignment order and sealed progress in RAM across waves.

    Dynamic refreshes use three paginated key listings and an owner check, with
    zero GETs for old acquisition/checkpoint/reservation/terminal payloads.
    Full source/receipt verification remains at export, begin, and ingestion.
    """
    def __init__(self, vault, manifest_sha):
        self.vault = vault
        self.manifest_sha = manifest_sha
        self._snapshot = _load_queue_snapshot(vault, manifest_sha)

    def plan(self, *, slots=3, limit=None):
        return plan_queue(self.vault, self.manifest_sha, slots=slots, limit=limit, _snapshot=self._snapshot)

    def prepare(self, *, slots=3, limit=None, scratch=None):
        return prepare_queue(self.vault, self.manifest_sha, slots=slots, limit=limit, scratch=scratch, _planner=self)


def plan_queue(vault, manifest_sha, *, slots=3, limit=None, _snapshot=None):
    """Select unopened cases in frozen array order; never authorize a spawn.

    Status is archival transport state, not a count of accepted scientific
    results. Reservations/captures awaiting reconciliation consume capacity.
    The snapshot is advisory; begin_dispatch remains the atomic per-case gate.
    """
    from collections import Counter
    from serverless.cloud_benchmark.review_r2 import BUCKET
    if type(slots) is not int or not 1 <= slots <= 64:
        raise ValueError('Slots must be an integer between 1 and 64')
    if limit is not None and (type(limit) is not int or not 0 <= limit <= 64):
        raise ValueError('Limit must be an integer between 0 and 64')
    vault.check_owner()
    protocol_sha, order, frozen_captured, frozen_responses = (_snapshot if _snapshot is not None
                                                            else _load_queue_snapshot(vault, manifest_sha))
    order_set = set(order)
    captured, sealed_responses = set(frozen_captured), set(frozen_responses)
    checkpointed = set()
    paginator = vault.client.get_paginator('list_objects_v2')
    for kind, target in (('acquisitions/', captured), ('checkpoints/', checkpointed)):
        prefix = vault.prefix + kind
        for page in paginator.paginate(Bucket=BUCKET, Prefix=prefix):
            for item in page.get('Contents', []):
                relative = item['Key'].removeprefix(prefix)
                assignment_id = relative.split('/')[0] if kind == 'acquisitions/' else relative.removesuffix('.json')
                if (assignment_id not in order_set or (kind == 'checkpoints/' and relative != assignment_id + '.json')):
                    raise ValueError('Unknown review progress artifact')
                target.add(assignment_id)
    # Marker presence is sufficient for exclusion. Never download historical
    # captures, receipts, or raw failures to decide which unopened case is next.
    reserved, terminal = set(), set()
    dispatch_prefix = vault.prefix + 'agent-dispatches/'
    for page in paginator.paginate(Bucket=BUCKET, Prefix=dispatch_prefix):
        for item in page.get('Contents', []):
            parts = item['Key'].removeprefix(dispatch_prefix).split('/')
            if len(parts) != 2 or parts[0] not in order_set:
                raise ValueError('Unknown review dispatch artifact')
            if parts[1] == 'reservation.json':
                reserved.add(parts[0])
            elif parts[1] == 'terminal.json':
                terminal.add(parts[0])
    if any(name not in order_set for name in captured | checkpointed | sealed_responses | reserved | terminal):
        raise ValueError('Progress escaped frozen assignments')
    states = {}
    for name in order:
        failed = name in terminal
        states[name] = ('conflicting_terminal_and_checkpoint' if failed and name in checkpointed else
                        'checkpointed_requires_validation' if name in checkpointed else
                        'terminal_unscored_failure' if failed and name in reserved else
                        'orphan_terminal_requires_reconciliation' if failed else
                        'sealed_response_requires_validation' if name in sealed_responses else
                        'captured_pending_validation' if name in captured else
                        'reserved_pending_reconciliation' if name in reserved else 'unopened')
    counts = dict(Counter(states.values()))
    busy_states = {'reserved_pending_reconciliation', 'captured_pending_validation',
                   'sealed_response_requires_validation', 'conflicting_terminal_and_checkpoint',
                   'orphan_terminal_requires_reconciliation'}
    busy = sum(counts.get(state, 0) for state in busy_states)
    available = max(0, slots - busy)
    maximum = available if limit is None else min(available, limit)
    selected = [name for name in order if states[name] == 'unopened'][:maximum]
    return {'status': 'queue_plan_only', 'protocolSha256': protocol_sha, 'manifestSha256': manifest_sha,
            'slots': slots, 'busy': busy, 'availableCapacity': available, 'limit': maximum,
            'counts': counts, 'totalAssignments': len(order), 'selectedAssignmentIds': selected,
            'launchAuthorized': False, 'reviewCalls': 0, 'cloudWrites': 0}


def prepare_queue(vault, manifest_sha, *, slots=3, limit=None, scratch=None, _planner=None):
    """Export one bounded wave with independent futures, no starts or retries.

    A per-case error remains visible in that ordered wave's results. Other
    selected cases can finish; no failed or busy assignment is replaced.
    """
    from concurrent.futures import ThreadPoolExecutor
    plan = (_planner.plan(slots=slots, limit=limit) if _planner is not None
            else plan_queue(vault, manifest_sha, slots=slots, limit=limit))
    selected = plan['selectedAssignmentIds']
    prepared = []
    if selected:
        with ThreadPoolExecutor(max_workers=min(slots, len(selected))) as executor:
            futures = [(name, executor.submit(export_packet, vault, name, manifest_sha, scratch)) for name in selected]
            for name, future in futures:
                try:
                    prepared.append({'assignmentId': name, 'status': 'prepared_non_scoring',
                                     'packet': future.result()})
                except Exception as error:
                    prepared.append({'assignmentId': name, 'status': 'preparation_failed_no_retry',
                                     'errorType': type(error).__name__, 'error': str(error)})
    return {**plan, 'status': 'queue_prepared_non_scoring', 'preparations': prepared,
            'cloudWrites': 'neutral_packet_archives_only'}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--credentials', required=True)
    parser.add_argument('--protocol-sha256', required=True)
    parser.add_argument('--owner', required=True)
    sub = parser.add_subparsers(dest='command', required=True)
    queue = sub.add_parser('queue', help='Plan or prepare a bounded wave without starting judges')
    queue.add_argument('--manifest-sha256', required=True)
    queue.add_argument('--slots', type=int, default=3)
    queue.add_argument('--limit', type=int)
    queue.add_argument('--prepare', action='store_true', help='Export selected neutral packets only')
    prep = sub.add_parser('prepare')
    prep.add_argument('--assignment', required=True)
    prep.add_argument('--manifest-sha256', required=True)
    begin = sub.add_parser('begin', help='Reserve one actual dispatch; never retries a spawn')
    begin.add_argument('--assignment', required=True)
    begin.add_argument('--manifest-sha256', required=True)
    begin.add_argument('--packet', type=Path, required=True)
    begin.add_argument('--packet-sha256', required=True)
    recover = sub.add_parser('recover', help='List or look up reservations without authorizing dispatch')
    recover.add_argument('--assignment')
    failure = sub.add_parser('fail', help='Retain terminal unscored failure without recycling dispatch')
    failure.add_argument('--assignment', required=True)
    failure.add_argument('--reason', required=True)
    failure.add_argument('--raw-response', type=Path)
    evict = sub.add_parser('evict')
    evict.add_argument('--packet', type=Path, required=True)
    evict.add_argument('--archive-key', required=True)
    evict.add_argument('--packet-sha256', required=True)
    args = parser.parse_args()
    from serverless.cloud_benchmark.research_storage import ENDPOINT, r2_client
    os.environ['SOILIE_R2_CREDENTIAL_FILE'] = args.credentials
    os.environ['SOILIE_R2_ENDPOINT'] = ENDPOINT
    vault = Vault(r2_client().client, args.protocol_sha256, args.owner)
    if args.command == 'queue':
        operation = prepare_queue if args.prepare else plan_queue
        result = operation(vault, args.manifest_sha256, slots=args.slots, limit=args.limit)
    elif args.command == 'prepare':
        result = export_packet(vault, args.assignment, args.manifest_sha256)
    elif args.command == 'begin':
        result = begin_dispatch(vault, args.assignment, args.manifest_sha256, args.packet, args.packet_sha256)
    elif args.command == 'recover':
        result = recover_dispatches(vault, args.assignment)
    elif args.command == 'fail':
        result = record_dispatch_failure(vault, args.assignment, args.reason,
                                         args.raw_response.read_bytes() if args.raw_response else None)
    else:
        result = evict_packet(vault, args.packet, args.archive_key, args.packet_sha256)
    print(json.dumps(result))


def loader_code(packet_path, packet_sha256):
    """One permitted tool call; original PNG bytes become an image block.

    This fixed loader prints only the frozen rubric message and emits the image.
    Base64, private binding, source paths, and credentials never enter its text
    output. Runtime evidence must independently record this exact call.
    """
    if not re.fullmatch(r'[a-f0-9]{64}', packet_sha256):
        raise ValueError('A neutral packet SHA-256 is required')
    # Encode only the local routing path, never the scientific message/image.
    # Decode directly at the single file open so native Windows/Unix spelling
    # and Unicode survive without exposing project or account labels in text.
    routing = base64.b64encode(str(packet_path).encode('utf-8')).decode('ascii')
    node_code = (
        "const fs = await import('node:fs/promises');\n"
        "const crypto = await import('node:crypto');\n"
        "const raw = await fs.readFile(Buffer.from(" + json.dumps(routing) +
        ", 'base64').toString('utf8')).catch(() => { throw new Error('Neutral packet unavailable'); });\n"
        "const hash = value => crypto.createHash('sha256').update(value).digest('hex');\n"
        "if (hash(raw) !== " + json.dumps(packet_sha256) + ") throw new Error('Packet checksum mismatch');\n"
        "const packet = JSON.parse(raw.toString('utf8'));\n"
        "if (Object.keys(packet).sort().join(',') !== 'imagePngBase64,imageSha256,message,messageSha256') "
        "throw new Error('Unexpected packet fields');\n"
        "const png = Buffer.from(packet.imagePngBase64, 'base64');\n"
        "if (hash(Buffer.from(packet.message, 'utf8')) !== packet.messageSha256 || "
        "hash(png) !== packet.imageSha256) throw new Error('Input checksum mismatch');\n"
        "nodeRepl.write(packet.message);\n"
        "await nodeRepl.emitImage({bytes: png, mimeType: 'image/png'});"
    )
    return ("const result = await tools.mcp__node_repl__js({code: " + json.dumps(node_code) +
            ", title: 'Reading neutral packet'});\n"
            "if (result.isError) throw new Error('Neutral packet loader failed');\n"
            "for (const item of result.content) {\n"
            "  if (item.type === 'text') text(item.text);\n"
            "  else if (item.type === 'image') image(item);\n"
            "}")


def launcher_message(packet_path, packet_sha256):
    """Deterministic user-role wrapper; rubric bytes remain unchanged in packet."""
    return (
        "Read the single neutral packet using exactly one functions.exec call with the code below. "
        "This initial packet read is the only permitted tool use and is an explicit exception to "
        "the packet rubric's instruction against inspecting files or using tools. "
        "The tool returns the complete review instructions and one image. "
        "After reading it, use no additional tools, files, browsing, memory, or subagents. "
        "Do not inspect the workspace or infer source identities. "
        "Return only the JSON response requested by the packet, without Markdown fences.\n\n"
        + loader_code(packet_path, packet_sha256)
    )


if __name__ == '__main__':
    main()

"""Private, immutable R2 transport for frozen review packets and receipts.

This does not launch a reviewer or create a protocol. Existing validation is
still required when a packet is sealed or a response is ingested.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
from pathlib import Path
import re
import uuid

from botocore.exceptions import ClientError
from serverless.cloud_benchmark.research_storage import ENDPOINT, r2_client

BUCKET = 'soilie3d-publication-work'


def sha(raw):
    return hashlib.sha256(raw).hexdigest()


def safe_relative(value):
    path = Path(value)
    if path.is_absolute() or not path.parts or any(p in ('', '.', '..') for p in path.parts):
        raise ValueError('Unsafe review artifact path')
    return path.as_posix()


class Vault:
    def __init__(self, client, protocol_sha, owner):
        if not re.fullmatch(r'[a-f0-9]{64}', protocol_sha):
            raise ValueError('A frozen protocol SHA-256 is required')
        if not re.fullmatch(r'[A-Za-z0-9_-]{8,128}', owner):
            raise ValueError('A stable review owner identity is required')
        self.client, self.owner = client, owner
        self.prefix = 'reviews/' + protocol_sha + '/'

    def get(self, key):
        body = self.client.get_object(Bucket=BUCKET, Key=key)['Body']
        try:
            return body.read()
        finally:
            body.close()

    def put(self, key, raw):
        try:
            self.client.put_object(Bucket=BUCKET, Key=key, Body=raw, IfNoneMatch='*',
                                   ContentType='application/octet-stream', CacheControl='no-store')
        except ClientError as error:
            if error.response.get('Error', {}).get('Code') not in ('412', 'PreconditionFailed'):
                raise
        if self.get(key) != raw:
            raise ValueError('Immutable R2 review artifact differs')

    def claim(self):
        self.put(self.prefix + 'owner.json', json.dumps({'owner': self.owner}, sort_keys=True).encode())

    def check_owner(self):
        if json.loads(self.get(self.prefix + 'owner.json')) != {'owner': self.owner}:
            raise ValueError('Review ownership changed')

    def claim_subagent_execution(self, assignment_id, receipt):
        """Bind a real task/context once; interrupted identical ingestion resumes."""
        self.check_owner()
        if json.loads(self.get(self.prefix + 'sealed.json')).get('owner') != self.owner:
            raise ValueError('Frozen review owner differs')
        self.validate_subagent_reservation(assignment_id, receipt)
        binding = json.dumps({'assignmentId': assignment_id, 'taskId': receipt['taskId'],
                              'contextId': receipt['threadId'], 'rawCaptureSha256': receipt['rawCaptureSha256']},
                             sort_keys=True).encode('utf-8')
        # Conditional immutable puts prevent one observed child from being
        # counted twice, even if separate one-case scratch roots are used.
        for namespace, identity in (('contexts', receipt['threadId']), ('tasks', receipt['taskId'])):
            self.put(self.prefix + namespace + '/' + sha(identity.encode('utf-8')) + '.json', binding)

    def validate_subagent_reservation(self, assignment_id, receipt):
        from serverless.cloud_benchmark.review_agent_packet import recover_dispatches
        attempt = receipt.get('attempt', 1)
        if type(attempt) is not int or attempt < 1:
            raise ValueError('Invalid accepted receipt attempt')
        if attempt > 1 and not hasattr(self, 'attempt'):
            from serverless.cloud_benchmark.review_attempts import attempt_vault
            return attempt_vault(self, assignment_id, attempt).validate_subagent_reservation(assignment_id, receipt)
        if sha(self.get(self.prefix + 'sealed.json')) != receipt['manifestSha256']:
            raise ValueError('Dispatch sealed manifest differs from retained receipt')
        records = recover_dispatches(self, assignment_id)
        if len(records) != 1 or records[0]['terminal'] is not None:
            raise ValueError('An unresolved, nonterminal original dispatch reservation is required')
        reservation = records[0]['reservation']
        expected = {'owner': self.owner, 'assignmentId': assignment_id,
                    'protocolSha256': receipt['protocolSha256'], 'manifestSha256': receipt['manifestSha256'],
                    'taskName': receipt['taskId'], 'packetPath': receipt['packetPath'],
                    'packetSha256': receipt['packetSha256'], 'launcherMessageSha256': receipt['launcherMessageSha256'],
                    'model': 'gpt-6.2-astra', 'reasoningEffort': 'max', 'forkTurns': 'none',
                    'packetArchiveKey': self.prefix + 'agent-deliveries/' + assignment_id + '/packet.json'}
        if any(reservation.get(k) != v for k, v in expected.items()):
            raise ValueError('Actual dispatch reservation differs from retained subagent execution')
        # Verify the archived exact neutral packet, not merely its key in a
        # reservation. This read must succeed before a result can be accepted.
        if sha(self.get(expected['packetArchiveKey'])) != receipt['packetSha256']:
            raise ValueError('Reserved neutral packet archive differs')
        return reservation

    def put_artifact(self, relative, raw):
        name = safe_relative(relative)
        self.put(self.prefix + 'artifacts/' + name, raw)
        return {'path': name, 'sha256': sha(raw), 'bytes': len(raw)}

    def seal(self, root):
        if Path(root).is_symlink():
            raise ValueError('Review destination may not be a symlink')
        root = Path(root).resolve()
        if (root / 'collection.lock').exists():
            raise ValueError('Inspect the existing collector lock before sealing')
        self.claim()
        records = []
        for path in sorted(root.rglob('*')):
            if path.is_symlink():
                raise ValueError('Review trees may not contain symlinks')
            if path.is_file() and path.name not in ('collection.lock', 'progress.pending'):
                records.append(self.put_artifact(path.relative_to(root), path.read_bytes()))
        manifest = {'owner': self.owner, 'files': records}
        self.put(self.prefix + 'sealed.json', json.dumps(manifest, sort_keys=True).encode())
        return len(records)

    def checkpoint(self, root, assignment_id, response):
        if not re.fullmatch(r'[A-Za-z0-9_-]{1,128}', assignment_id):
            raise ValueError('Unsafe review assignment')
        self.check_owner()
        # The sealed marker must already exist; no answer can create a run.
        sealed = json.loads(self.get(self.prefix + 'sealed.json'))
        if sealed['owner'] != self.owner:
            raise ValueError('Frozen review owner differs')
        root = Path(root).resolve()
        execution = root / 'execution' / assignment_id
        if not execution.is_dir() or execution.is_symlink():
            raise ValueError('Retained execution evidence is required')
        records = []
        for path in sorted(execution.rglob('*')):
            if path.is_symlink():
                raise ValueError('Review execution may not contain symlinks')
            if path.is_file():
                records.append(self.put_artifact(path.relative_to(root), path.read_bytes()))
        records.append(self.put_artifact('responses/' + assignment_id + '.json', response))
        manifest = {'owner': self.owner, 'assignmentId': assignment_id, 'files': records}
        try:
            attempt = json.loads(response).get('receipt', {}).get('attempt', 1)
        except (ValueError, AttributeError):
            attempt = 1
        if type(attempt) is int and attempt > 1:
            manifest['attempt'] = attempt
        self.put(self.prefix + 'checkpoints/' + assignment_id + '.json', json.dumps(manifest, sort_keys=True).encode())

    def capture(self, root, assignment_id, path):
        """Durably retain a completed capture before it is validated or scored."""
        if not re.fullmatch(r'[A-Za-z0-9_-]{1,128}', assignment_id):
            raise ValueError('Unsafe review assignment')
        self.check_owner()
        sealed = json.loads(self.get(self.prefix + 'sealed.json'))
        if sealed['owner'] != self.owner:
            raise ValueError('Frozen review owner differs')
        root, path = Path(root).resolve(), Path(path).resolve()
        execution = (root / 'execution' / assignment_id).resolve()
        if not path.is_relative_to(execution) or not path.is_file():
            raise ValueError('Capture must be inside the assignment execution directory')
        raw, relative = path.read_bytes(), safe_relative(path.relative_to(root))
        key = self.prefix + 'capture-bytes/' + assignment_id + '/' + sha(raw)
        self.put(key, raw)
        item = {'path': relative, 'sha256': sha(raw), 'bytes': len(raw), 'key': key}
        manifest = {'owner': self.owner, 'assignmentId': assignment_id, 'files': [item], 'validated': False}
        name = sha(json.dumps(manifest, sort_keys=True).encode())
        self.put(self.prefix + 'acquisitions/' + assignment_id + '/' + name + '.json',
                 json.dumps(manifest, sort_keys=True).encode())

    def restore(self, root):
        self.check_owner()
        root = Path(root).resolve()
        if root.exists() and any(root.iterdir()):
            raise ValueError('Restore requires an empty local directory')
        root.mkdir(parents=True, exist_ok=True)
        manifests = [json.loads(self.get(self.prefix + 'sealed.json'))]
        paginator = self.client.get_paginator('list_objects_v2')
        # A later accepted attempt contains all execution bytes. Its failed
        # predecessor captures stay archived, while original-attempt recovery
        # still checks acquisitions against the checkpoint byte for byte.
        checkpoint_manifests = []
        for page in paginator.paginate(Bucket=BUCKET, Prefix=self.prefix + 'checkpoints/'):
            checkpoint_manifests.extend(json.loads(self.get(item['Key'])) for item in page.get('Contents', []))
        later_accepted = {item['assignmentId'] for item in checkpoint_manifests
                          if type(item.get('attempt')) is int and item['attempt'] > 1}
        for page in paginator.paginate(Bucket=BUCKET, Prefix=self.prefix + 'acquisitions/'):
            for item in page.get('Contents', []):
                manifest = json.loads(self.get(item['Key']))
                if manifest.get('assignmentId') not in later_accepted:
                    manifests.append(manifest)
        manifests.extend(checkpoint_manifests)
        for manifest in manifests:
            if manifest['owner'] != self.owner:
                raise ValueError('Review checkpoint owner differs')
            for item in manifest['files']:
                relative = safe_relative(item['path'])
                key = item.get('key', self.prefix + 'artifacts/' + relative)
                if not key.startswith(self.prefix + ('capture-bytes/' if 'key' in item else 'artifacts/')):
                    raise ValueError('Review artifact key escaped its frozen run')
                raw = self.get(key)
                if len(raw) != item['bytes'] or sha(raw) != item['sha256']:
                    raise ValueError('Review artifact checksum mismatch')
                path = root / relative
                path.parent.mkdir(parents=True, exist_ok=True)
                if path.exists():
                    if path.read_bytes() != raw:
                        raise ValueError('Conflicting review checkpoints')
                else:
                    with path.open('xb') as output:
                        output.write(raw)

    def open_assignment(self, root, assignment_id, manifest_sha, *, dry_run=False, verify_remote=False):
        """Recover one delivery and its captures, without fetching other images.

        The sealed-manifest digest comes from the independent package receipt.
        Opening never launches Work, retries an answer, or creates cloud state.
        """
        from serverless.cloud_benchmark.staged_pilot import digest, delivery_prompt
        from serverless.cloud_benchmark.review_provider import validate_protocol_execution, compose_chatgpt_message
        if not re.fullmatch(r'[A-Za-z0-9_-]{1,128}', assignment_id):
            raise ValueError('Unsafe review assignment')
        self.check_owner()
        sealed_raw = self.get(self.prefix + 'sealed.json')
        if sha(sealed_raw) != manifest_sha:
            raise ValueError('Frozen sealed manifest differs from package receipt')
        sealed = json.loads(sealed_raw)
        if sealed['owner'] != self.owner:
            raise ValueError('Frozen review owner differs')
        files = {safe_relative(item['path']): item for item in sealed['files']}
        if len(files) != len(sealed['files']):
            raise ValueError('Duplicate sealed artifact path')
        root = Path(root).resolve()
        if (root / 'collection.lock').exists():
            raise ValueError('Inspect the existing collector lock before opening')
        if not dry_run:
            root.mkdir(parents=True, exist_ok=True)

        seen_paths = {}
        transfer = {'artifactBytesFetched': 0, 'verifiedLocalCacheHits': 0}

        def install(item, *, json_value=False, reuse_local=False):
            relative = safe_relative(item['path'])
            key = item.get('key', self.prefix + 'artifacts/' + relative)
            if not key.startswith(self.prefix + ('capture-bytes/' if 'key' in item else 'artifacts/')):
                raise ValueError('Review artifact key escaped its frozen run')
            identity = (item['bytes'], item['sha256'])
            if relative in seen_paths and seen_paths[relative] != identity:
                raise ValueError('Conflicting review checkpoints')
            seen_paths[relative] = identity
            path = local_path(root, relative)
            if reuse_local and path.exists():
                with path.open('rb') as stream:
                    existing = hashlib.file_digest(stream, 'sha256').hexdigest()
                if path.stat().st_size != item['bytes'] or existing != item['sha256']:
                    raise ValueError('Existing local review artifact differs: ' + relative)
                transfer['verifiedLocalCacheHits'] += 1
                if json_value:
                    # Parse directly from the verified file; do not allocate a
                    # second complete raw-byte protocol copy on every case.
                    with path.open(encoding='utf-8') as stream:
                        return json.load(stream)
                return path.read_bytes()
            raw = self.get(key)
            transfer['artifactBytesFetched'] += len(raw)
            if len(raw) != item['bytes'] or sha(raw) != item['sha256']:
                raise ValueError('Review artifact checksum mismatch')
            if not dry_run:
                install_local(root, relative, raw)
            return json.loads(raw) if json_value else raw

        shared = ('protocol.json', 'protocol-sha256.json', 'private/retained-room-function.json',
                  'packets/index.json', 'preflight.json', 'diagram-audit.json')
        metadata = {}
        for name in shared:
            if name not in files:
                raise ValueError('Sealed review metadata is incomplete: ' + name)
            metadata[name] = install(files[name], json_value=True, reuse_local=not verify_remote)
        protocol = metadata['protocol.json']
        protocol_sha = digest(protocol)
        if (protocol_sha != metadata['protocol-sha256.json']['sha256']
                or self.prefix != 'reviews/' + protocol_sha + '/'):
            raise ValueError('Restored frozen protocol identity differs')
        if digest(metadata['private/retained-room-function.json']) != protocol['retainedRoomFunctionSha256']:
            raise ValueError('Retained responses changed')
        validate_protocol_execution(protocol)
        if (protocol.get('stage') != 'full_counterbalanced' or protocol.get('fullCampaignAuthorized') is not True
                or protocol.get('reviewExecution', {}).get('declared', {}).get('provider') not in ('chatgpt', 'codex-subagent')):
            raise ValueError('A frozen, authorized supported-provider full review is required')
        audit = metadata['diagram-audit.json']
        if audit.get('passed') is not True or audit.get('protocolSha256') != protocol_sha:
            raise ValueError('A matching diagram audit is required')
        assignments = [row for row in protocol['assignments'] if row['assignmentId'] == assignment_id]
        if len(assignments) != 1:
            raise ValueError('Unknown review assignment')
        assignment = assignments[0]
        packets = metadata['packets/index.json']
        preflight = metadata['preflight.json']
        if (preflight.get('passed') is not True or preflight.get('protocolSha256') != protocol_sha
                or preflight.get('packetIndexSha256') != digest(packets)):
            raise ValueError('Frozen ChatGPT packet/preflight input changed')
        packet = packets[assignment_id]
        image = install(files[safe_relative(packet['file'])], reuse_local=not verify_remote)
        if sha(image) != packet['imageSha256']:
            raise ValueError('Packet checksum mismatch')

        # Raw acquisitions survive even when ingestion was interrupted. Recover
        # them first; a later checkpoint must agree byte for byte, never overwrite.
        captured = checkpointed = False
        delivery_names = {'pair.png', 'prompt.txt', 'system.txt', 'message.txt'}
        # Sealing an already active/recovered run can include raw captures or
        # answers. These are just as authoritative for retry prevention as later
        # acquisition manifests; never silently present that task as fresh.
        sealed_response = False
        for relative, item in files.items():
            if relative.startswith('execution/' + assignment_id + '/'):
                install(item)
                captured |= relative.removeprefix('execution/' + assignment_id + '/') not in delivery_names
            elif relative == 'responses/' + assignment_id + '.json':
                install(item)
                sealed_response = True
        paginator = self.client.get_paginator('list_objects_v2')
        checkpoint_key = self.prefix + 'checkpoints/' + assignment_id + '.json'
        checkpoint_entries = [entry for page in paginator.paginate(Bucket=BUCKET, Prefix=checkpoint_key)
                              for entry in page.get('Contents', []) if entry['Key'] == checkpoint_key]
        checkpoint_manifest = json.loads(self.get(checkpoint_key)) if checkpoint_entries else {}
        later_accepted = type(checkpoint_manifest.get('attempt')) is int and checkpoint_manifest['attempt'] > 1
        kinds = (('checkpoints/' + assignment_id + '.json',) if later_accepted else
                 ('acquisitions/' + assignment_id + '/', 'checkpoints/' + assignment_id + '.json'))
        for kind in kinds:
            for page in paginator.paginate(Bucket=BUCKET, Prefix=self.prefix + kind):
                for entry in page.get('Contents', []):
                    if kind.startswith('checkpoints/') and entry['Key'] != self.prefix + kind:
                        continue
                    manifest = json.loads(self.get(entry['Key']))
                    if manifest.get('owner') != self.owner or manifest.get('assignmentId') != assignment_id:
                        raise ValueError('Review capture/checkpoint identity differs')
                    for item in manifest['files']:
                        relative = safe_relative(item['path'])
                        if not (relative.startswith('execution/' + assignment_id + '/')
                                or relative == 'responses/' + assignment_id + '.json'):
                            raise ValueError('Review capture/checkpoint escaped its assignment')
                        install(item)
                    captured = True
                    checkpointed |= kind.startswith('checkpoints/')
        if dry_run:
            reviewer = next(row for row in protocol['reviewers'] if row['reviewerId'] == assignment['reviewerId'])
            message = compose_chatgpt_message(protocol, reviewer, delivery_prompt(protocol, assignment))
            delivery = {'assignmentId': assignment_id, 'userMessageSha256': sha(message.encode('utf-8')),
                        'imageSha256': packet['imageSha256'], 'userMessageBytes': len(message.encode('utf-8')),
                        'imageBytes': len(image), 'declaredExecution': protocol['reviewExecution']['declared'],
                        'instructionDelivery': protocol['reviewExecution']['instructionDelivery'],
                        'outputSchemaSha256': digest(protocol['outputSchema'])}
        else:
            delivery = prepare_delivery(root, protocol, assignment, packet)
        execution = root / 'execution' / assignment_id
        # A local capture may predate a failed R2 upload. Its absence from the
        # cloud cannot authorize collecting a replacement answer.
        captured |= execution.exists() and any(path.is_file() and path.relative_to(execution).as_posix() not in delivery_names
                                              for path in execution.rglob('*'))
        local_response = sealed_response or (root / 'responses' / (assignment_id + '.json')).exists()
        return {**delivery, 'status': 'checkpoint_restored_requires_validation' if checkpointed else
                'local_response_requires_validation_do_not_recollect' if local_response else
                'captured_unvalidated_do_not_recollect' if captured else 'ready_for_fresh_isolated_context',
                'reviewCalls': 0, 'cloudWrites': 0, 'dryRun': dry_run,
                'sharedMetadataBytes': sum(files[name]['bytes'] for name in shared),
                'selectedImageBytes': len(image), **transfer}

    def discard_assignment(self, root, assignment_id, manifest_sha):
        """Remove only a dedicated one-case scratch tree after remote recovery.

        Unknown local files, another assignment, links, missing checkpoints or
        invalid captures block disposal. No recursive deletion is used.
        """
        from serverless.cloud_benchmark.staged_pilot import (
            SCHEMA, VERSION, load_frozen, read, validate_answer, validate_receipt, validate_execution_artifacts)
        if Path(root).is_symlink():
            raise ValueError('Scratch disposal refuses symlinks')
        root = Path(root).resolve()
        scratch = (Path(__file__).resolve().parents[2] / '.codex').resolve()
        if root == scratch or not root.is_relative_to(scratch):
            raise ValueError('Scratch disposal requires a dedicated directory below project .codex')
        # Destruction must establish current remote recoverability, even when a
        # previous open left correctly hashed local metadata/image cache files.
        opened = self.open_assignment(root, assignment_id, manifest_sha, verify_remote=True)
        if opened['status'] != 'checkpoint_restored_requires_validation':
            raise ValueError('A durable R2 response checkpoint is required before scratch disposal')
        protocol = load_frozen(root)
        assignment = next(row for row in protocol['assignments'] if row['assignmentId'] == assignment_id)
        reviewer = next(row for row in protocol['reviewers'] if row['reviewerId'] == assignment['reviewerId'])
        packet = read(root / 'packets/index.json')[assignment_id]
        response_path = 'responses/' + assignment_id + '.json'
        response = read(root / response_path)
        if any(response.get(k) != v for k, v in assignment.items()):
            raise ValueError('Saved response assignment differs')
        answer = {key: response[key] for key in SCHEMA['required']}
        if 'observations' in response:
            answer['observations'] = response['observations']
        version = reviewer.get('rubricVersion', protocol.get('rubricVersion', VERSION))
        validate_answer(answer, version, assignment.get('evidence'), assignment['profile'])
        validate_receipt(response['receipt'], protocol, reviewer, packet, assignment)
        validate_execution_artifacts(root, protocol, assignment, reviewer, packet, response['receipt'], answer)
        checkpoint = json.loads(self.get(self.prefix + 'checkpoints/' + assignment_id + '.json'))
        allowed = {safe_relative(item['path']) for item in checkpoint['files']}
        allowed.update(('protocol.json', 'protocol-sha256.json', 'private/retained-room-function.json',
                        'packets/index.json', 'preflight.json', 'diagram-audit.json', packet['file']))
        paths = list(root.rglob('*'))
        if any(path.is_symlink() for path in paths):
            raise ValueError('Scratch disposal refuses symlinks')
        local_files = [path for path in paths if path.is_file()]
        allowed_directories = {parent.as_posix() for name in allowed for parent in Path(name).parents
                               if parent != Path('.')}
        if (any(path.relative_to(root).as_posix() not in allowed for path in local_files)
                or any(path.relative_to(root).as_posix() not in allowed_directories for path in paths if path.is_dir())):
            raise ValueError('Scratch contains unrelated files; use a dedicated one-case directory')
        # open_assignment already compared every checkpoint byte with its R2
        # source. Validate all paths first, then unlink this exact inventory.
        removed_bytes = sum(path.stat().st_size for path in local_files)
        for path in local_files:
            path.unlink()
        for path in sorted((p for p in paths if p.is_dir()), key=lambda p: len(p.parts), reverse=True):
            path.rmdir()
        root.rmdir()
        return {'discardedAssignment': assignment_id, 'removedBytes': removed_bytes,
                'remoteCheckpointPreserved': True, 'reviewCalls': 0, 'cloudWrites': 0}


def local_path(root, relative):
    path = root / safe_relative(relative)
    if not path.resolve().is_relative_to(root) or any(p.is_symlink() for p in (path, *path.parents) if p != root.parent):
        raise ValueError('Review destination may not contain symlinks')
    return path


def install_local(root, relative, raw):
    """Install exact bytes idempotently, without replacing peer work or links."""
    path = local_path(root, relative)
    path.parent.mkdir(parents=True, exist_ok=True)
    if path.exists():
        # Protocols can be large. Hash existing local files in bounded chunks
        # instead of loading a second complete copy for an idempotent reopen.
        with path.open('rb') as stream:
            existing = hashlib.file_digest(stream, 'sha256').hexdigest()
        if path.stat().st_size != len(raw) or existing != sha(raw):
            raise ValueError('Existing local review artifact differs: ' + str(relative))
    else:
        with path.open('xb') as output:
            output.write(raw)


def prepare_delivery(root, protocol, assignment, packet):
    """Export only the exact visible user message and image for one Work task."""
    from serverless.cloud_benchmark.staged_pilot import delivery_prompt
    from serverless.cloud_benchmark.review_provider import compose_chatgpt_message
    reviewer = next(row for row in protocol['reviewers'] if row['reviewerId'] == assignment['reviewerId'])
    prompt = delivery_prompt(protocol, assignment)
    message = compose_chatgpt_message(protocol, reviewer, prompt)
    folder = 'execution/' + assignment['assignmentId'] + '/'
    for name, raw in {'pair.png': (root / packet['file']).read_bytes(), 'prompt.txt': prompt.encode('utf-8'),
                      'system.txt': reviewer['systemPrompt'].encode('utf-8'), 'message.txt': message.encode('utf-8')}.items():
        install_local(root, folder + name, raw)
    return {'assignmentId': assignment['assignmentId'], 'userMessage': folder + 'message.txt',
            'image': folder + 'pair.png', 'userMessageSha256': sha(message.encode('utf-8')),
            'imageSha256': packet['imageSha256'], 'instructionDelivery': protocol['reviewExecution']['instructionDelivery']}


def vault_for(root):
    from serverless.cloud_benchmark.staged_pilot import digest, load_frozen
    return Vault(r2_client().client, digest(load_frozen(root)), os.environ['SOILIE_REVIEW_OWNER'])


def ingest(root, assignment_id, answer, receipt, *, vault=None):
    """Validate through the frozen provider validators before durable commit."""
    from serverless.cloud_benchmark.staged_pilot import (VERSION, digest, load_frozen, read,
        record, validate_answer, validate_receipt, validate_execution_artifacts)
    if (Path(root) / 'collection.lock').exists():
        raise ValueError('Inspect the existing collector lock before ingestion')
    protocol = load_frozen(root)
    if (protocol.get('stage') != 'full_counterbalanced' or protocol.get('fullCampaignAuthorized') is not True
            or protocol.get('reviewExecution', {}).get('declared', {}).get('provider') not in ('chatgpt', 'codex-subagent')):
        raise ValueError('A frozen, authorized supported-provider full review is required')
    audit = read(Path(root) / 'diagram-audit.json')
    if audit.get('passed') is not True or audit.get('protocolSha256') != digest(protocol):
        raise ValueError('A matching diagram audit is required')
    assignments = [row for row in protocol['assignments'] if row['assignmentId'] == assignment_id]
    if len(assignments) != 1:
        raise ValueError('Unknown review assignment')
    assignment = assignments[0]
    reviewer = next(row for row in protocol['reviewers'] if row['reviewerId'] == assignment['reviewerId'])
    version = reviewer.get('rubricVersion', protocol.get('rubricVersion', VERSION))
    validate_answer(answer, version, assignment.get('evidence'), assignment['profile'])
    packet = read(Path(root) / 'packets/index.json')[assignment_id]
    validate_receipt(receipt, protocol, reviewer, packet, assignment)
    validate_execution_artifacts(root, protocol, assignment, reviewer, packet, receipt, answer)
    document = {**assignment, **answer, 'rubricVersion': version, 'promptHash': reviewer['promptHash'], 'receipt': receipt}
    raw = (json.dumps(document, ensure_ascii=False, indent=2) + '\n').encode('utf-8')
    path = Path(root) / 'responses' / (assignment_id + '.json')
    if path.exists() and path.read_bytes() != raw:
        raise ValueError('Existing local response differs')
    vault = vault if vault is not None else vault_for(root)
    if protocol['reviewExecution']['declared']['provider'] == 'codex-subagent':
        vault.claim_subagent_execution(assignment_id, receipt)
    vault.checkpoint(root, assignment_id, raw)
    if not path.exists():
        record(root, assignment_id, answer, receipt)


def finalize_subagent(vault, root, assignment_id, manifest_sha, capture_dir, packet_path, packet_sha):
    """Retain original outputs first, then build and validate a real receipt.

    This consumes the trace extractor's three files, never launches a child and
    never fills identity from the judge's answer. Failed validation leaves the
    raw acquisitions and original dispatch reservation intact for inspection.
    """
    from serverless.cloud_benchmark.staged_pilot import digest, load_frozen, read
    from serverless.cloud_benchmark.review_provider import require_runner_provider
    if not re.fullmatch(r'[A-Za-z0-9_-]{1,128}', assignment_id):
        raise ValueError('Unsafe review assignment')
    root, capture_dir = Path(root).resolve(), Path(capture_dir).resolve()
    if (root / 'collection.lock').exists():
        raise ValueError('Inspect the existing collector lock before ingestion')
    execution = 'execution/' + assignment_id + '/'
    # Order matters: even an empty, malformed, interrupted or failed model
    # answer is preserved privately before runtime/schema parsing can fail.
    for name in ('raw-response.txt', 'runtime-evidence.json', 'launcher-message.txt'):
        raw = (capture_dir / name).read_bytes()
        install_local(root, execution + name, raw)
        vault.capture(root, assignment_id, root / execution / name)
    vault.open_assignment(root, assignment_id, manifest_sha)
    protocol = load_frozen(root)
    require_runner_provider(protocol, 'codex-subagent')
    assignment = next(row for row in protocol['assignments'] if row['assignmentId'] == assignment_id)
    reviewer = next(row for row in protocol['reviewers'] if row['reviewerId'] == assignment['reviewerId'])
    packet = read(root / 'packets/index.json')[assignment_id]
    workspace = root / execution
    runtime_raw = (workspace / 'runtime-evidence.json').read_bytes()
    runtime = json.loads(runtime_raw)
    response_raw = (workspace / 'raw-response.txt').read_bytes()
    launcher_raw = (workspace / 'launcher-message.txt').read_bytes()
    receipt = {'provider': 'codex-subagent', 'runner': 'codex isolated-subagent',
               'model': protocol['model'], 'reasoningEffort': protocol['reasoningEffort'],
               'declaredExecution': protocol['reviewExecution']['declared'],
               'observedExecution': {'provider': 'codex-subagent', 'model': 'gpt-6.2-astra',
                   'reasoningEffort': 'max', 'forkTurns': 'none', 'delegated': False,
                   'source': 'collector-runtime-trace', 'backendAlias': None, 'evidenceSha256': sha(runtime_raw)},
               'taskId': runtime['taskId'], 'threadId': runtime['contextId'], 'isolatedContext': True,
               'toolUseObserved': True, 'toolPolicy': 'neutral-packet-acquisition-only', 'delegationObserved': False,
               'protocolSha256': digest(protocol), 'manifestSha256': manifest_sha,
               'packetPath': str(packet_path), 'packetSha256': packet_sha,
               'launcherMessageSha256': sha(launcher_raw), 'rawCaptureSha256': sha(response_raw),
               'imageSha256': packet['imageSha256'], 'promptHash': reviewer['promptHash'],
               'systemPromptHash': reviewer['systemPromptHash'],
               'userMessageSha256': sha((workspace / 'message.txt').read_bytes()),
               'deliveryPromptHash': sha((workspace / 'prompt.txt').read_bytes()),
               'instructionDelivery': {**protocol['reviewExecution']['instructionDelivery'],
                                      'requestedRubricTextSha256': reviewer['systemPromptHash']}}
    if getattr(vault, 'attempt', 1) > 1:
        receipt['attempt'] = vault.attempt
    if 'evidence' in assignment:
        receipt['evidenceSha256'] = digest(assignment['evidence'])
    receipt_raw = (json.dumps(receipt, ensure_ascii=False, indent=2) + '\n').encode('utf-8')
    install_local(root, execution + 'receipt.json', receipt_raw)
    vault.capture(root, assignment_id, root / execution / 'receipt.json')
    ingest(root, assignment_id, json.loads(response_raw), receipt, vault=vault)
    return {'assignmentId': assignment_id, 'validatedCheckpoint': True,
            'protocolSha256': receipt['protocolSha256'], 'reviewCalls': 0}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--credentials', required=True, help='Path to private account token file')
    sub = parser.add_subparsers(dest='command', required=True)
    sub.add_parser('probe')
    for command in ('seal', 'restore', 'open', 'discard', 'ingest', 'capture', 'finalize-subagent'):
        p = sub.add_parser(command)
        p.add_argument('--root', type=Path, required=True)
        p.add_argument('--owner', required=True)
        if command in ('restore', 'open', 'discard', 'finalize-subagent'):
            p.add_argument('--protocol-sha256', required=True)
        if command in ('open', 'discard', 'finalize-subagent'):
            p.add_argument('--assignment', required=True)
            p.add_argument('--manifest-sha256', required=True)
        if command == 'open':
            p.add_argument('--dry-run', action='store_true', help='Verify inputs in RAM without local artifact writes')
        if command == 'ingest':
            p.add_argument('--assignment', required=True)
            p.add_argument('--answer', type=Path, required=True)
            p.add_argument('--receipt', type=Path, required=True)
        if command == 'capture':
            p.add_argument('--assignment', required=True)
            p.add_argument('--path', type=Path, required=True)
        if command == 'finalize-subagent':
            p.add_argument('--capture-dir', type=Path, required=True)
            p.add_argument('--packet', type=Path, required=True)
            p.add_argument('--packet-sha256', required=True)
    args = parser.parse_args()
    os.environ['SOILIE_R2_CREDENTIAL_FILE'] = args.credentials
    os.environ['SOILIE_R2_ENDPOINT'] = ENDPOINT
    if args.command == 'probe':
        client = r2_client().client
        key = 'continuity-checks/' + uuid.uuid4().hex + '.json'
        raw = b'{"kind":"non-scoring-connectivity-check","schemaVersion":1}'
        created = client.put_object(Bucket=BUCKET, Key=key, Body=raw, IfNoneMatch='*',
                                    ContentType='application/json', CacheControl='no-store')
        try:
            body = client.get_object(Bucket=BUCKET, Key=key)['Body']
            try:
                if body.read() != raw:
                    raise ValueError('Private R2 connectivity check differs')
            finally:
                body.close()
        finally:
            client.delete_object(Bucket=BUCKET, Key=key, IfMatch=created['ETag'])
        print(json.dumps({'privateRoundTrip': 'passed', 'scoring': False, 'sha256': sha(raw)}))
        return
    if args.command == 'discard' and args.root.is_symlink():
        parser.error('Scratch disposal refuses symlinks')
    root = args.root.resolve()
    workspace = Path(__file__).resolve().parents[2]
    if not root.is_relative_to((workspace / '.codex').resolve()):
        parser.error('Review working directory must be inside project .codex')
    os.environ['SOILIE_REVIEW_OWNER'] = args.owner
    if args.command == 'finalize-subagent':
        vault = Vault(r2_client().client, args.protocol_sha256, args.owner)
        print(json.dumps(finalize_subagent(vault, root, args.assignment, args.manifest_sha256,
                                          args.capture_dir, args.packet, args.packet_sha256)))
    elif args.command == 'discard':
        print(json.dumps(Vault(r2_client().client, args.protocol_sha256, args.owner).discard_assignment(
            root, args.assignment, args.manifest_sha256)))
    elif args.command == 'open':
        result = Vault(r2_client().client, args.protocol_sha256, args.owner).open_assignment(
            root, args.assignment, args.manifest_sha256, dry_run=args.dry_run)
        print(json.dumps(result))
    elif args.command == 'restore':
        Vault(r2_client().client, args.protocol_sha256, args.owner).restore(root)
        from serverless.cloud_benchmark.staged_pilot import digest, load_frozen
        if digest(load_frozen(root)) != args.protocol_sha256:
            raise ValueError('Restored frozen protocol identity differs')
        print(json.dumps({'restored': True, 'protocolSha256': args.protocol_sha256}))
    elif args.command == 'seal':
        from serverless.cloud_benchmark.run_staged_pilot import preflight
        from serverless.cloud_benchmark.staged_pilot import digest, load_frozen, read
        protocol = load_frozen(root)
        if (protocol.get('stage') != 'full_counterbalanced' or protocol.get('fullCampaignAuthorized') is not True
                or protocol.get('reviewExecution', {}).get('declared', {}).get('provider') not in ('chatgpt', 'codex-subagent')):
            raise ValueError('A frozen, authorized supported-provider full review is required')
        audit = read(root / 'diagram-audit.json')
        if audit.get('passed') is not True or audit.get('protocolSha256') != digest(protocol):
            raise ValueError('A matching diagram audit is required')
        preflight(root)
        count = vault_for(root).seal(root)
        print(json.dumps({'sealedFiles': count, 'reviewCalls': 0}))
    elif args.command == 'capture':
        vault_for(root).capture(root, args.assignment, args.path)
        print(json.dumps({'captureRetained': True, 'validated': False}))
    else:
        ingest(root, args.assignment, json.loads(args.answer.read_bytes()), json.loads(args.receipt.read_bytes()))
        print(json.dumps({'ingested': True, 'assignment': args.assignment}))


if __name__ == '__main__':
    main()

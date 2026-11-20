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

    def put_artifact(self, relative, raw):
        name = safe_relative(relative)
        self.put(self.prefix + 'artifacts/' + name, raw)
        return {'path': name, 'sha256': sha(raw), 'bytes': len(raw)}

    def seal(self, root):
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
        for kind in ('acquisitions/', 'checkpoints/'):
            for page in paginator.paginate(Bucket=BUCKET, Prefix=self.prefix + kind):
                for item in page.get('Contents', []):
                    manifests.append(json.loads(self.get(item['Key'])))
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


def vault_for(root):
    from serverless.cloud_benchmark.staged_pilot import digest, load_frozen
    return Vault(r2_client().client, digest(load_frozen(root)), os.environ['SOILIE_REVIEW_OWNER'])


def ingest(root, assignment_id, answer, receipt):
    """Validate through the frozen Work/UI validators before durable commit."""
    from serverless.cloud_benchmark.staged_pilot import (VERSION, digest, load_frozen, read,
        record, validate_answer, validate_receipt, validate_execution_artifacts)
    if (Path(root) / 'collection.lock').exists():
        raise ValueError('Inspect the existing collector lock before ingestion')
    protocol = load_frozen(root)
    if (protocol.get('stage') != 'full_counterbalanced' or protocol.get('fullCampaignAuthorized') is not True
            or protocol.get('reviewExecution', {}).get('declared', {}).get('provider') != 'chatgpt'):
        raise ValueError('A frozen, authorized ChatGPT full review is required')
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
    vault_for(root).checkpoint(root, assignment_id, raw)
    if not path.exists():
        record(root, assignment_id, answer, receipt)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--credentials', required=True, help='Path to private account token file')
    sub = parser.add_subparsers(dest='command', required=True)
    sub.add_parser('probe')
    for command in ('seal', 'restore', 'ingest', 'capture'):
        p = sub.add_parser(command)
        p.add_argument('--root', type=Path, required=True)
        p.add_argument('--owner', required=True)
        if command == 'restore':
            p.add_argument('--protocol-sha256', required=True)
        if command == 'ingest':
            p.add_argument('--assignment', required=True)
            p.add_argument('--answer', type=Path, required=True)
            p.add_argument('--receipt', type=Path, required=True)
        if command == 'capture':
            p.add_argument('--assignment', required=True)
            p.add_argument('--path', type=Path, required=True)
    args = parser.parse_args()
    os.environ['SOILIE_R2_CREDENTIAL_FILE'] = args.credentials
    os.environ['SOILIE_R2_ENDPOINT'] = ENDPOINT
    if args.command == 'probe':
        client = r2_client().client
        key = 'continuity-checks/' + uuid.uuid4().hex + '.json'
        raw = b'{"kind":"non-scoring-connectivity-check","schemaVersion":1}'
        client.put_object(Bucket=BUCKET, Key=key, Body=raw, IfNoneMatch='*', ContentType='application/json', CacheControl='no-store')
        body = client.get_object(Bucket=BUCKET, Key=key)['Body']
        try:
            if body.read() != raw:
                raise ValueError('Private R2 connectivity check differs')
        finally:
            body.close()
        print(json.dumps({'privateRoundTrip': 'passed', 'scoring': False, 'sha256': sha(raw)}))
        return
    root = args.root.resolve()
    workspace = Path(__file__).resolve().parents[2]
    if not root.is_relative_to((workspace / '.codex').resolve()):
        parser.error('Review working directory must be inside project .codex')
    os.environ['SOILIE_REVIEW_OWNER'] = args.owner
    if args.command == 'restore':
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
                or protocol.get('reviewExecution', {}).get('declared', {}).get('provider') != 'chatgpt'):
            raise ValueError('A frozen, authorized ChatGPT full review is required')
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

from __future__ import annotations

import io
import hashlib
import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import MagicMock, patch

from botocore.exceptions import ClientError

from serverless.cloud_benchmark.research_storage import ResearchR2, ENDPOINT, r2_client
from serverless.cloud_benchmark.review_r2 import Vault
from serverless.tests.test_review_provider import ReviewProviderTests


class MemoryR2:
    def __init__(self):
        self.values = {}

    def put_object(self, Bucket, Key, Body, **kwargs):
        if (Bucket, Key) in self.values:
            raise ClientError({'Error': {'Code': 'PreconditionFailed'}}, 'PutObject')
        self.values[Bucket, Key] = bytes(Body)

    def get_object(self, Bucket, Key):
        return {'Body': io.BytesIO(self.values[Bucket, Key])}

    def head_object(self, Bucket, Key):
        return {'ContentLength': len(self.values[Bucket, Key])}

    def get_paginator(self, name):
        return self

    def paginate(self, Bucket, Prefix):
        yield {'Contents': [{'Key': key} for bucket, key in self.values if bucket == Bucket and key.startswith(Prefix)]}


class ResearchStorageTests(unittest.TestCase):
    def test_r2_requires_explicit_credentials_and_never_creates_aws_session(self):
        with patch.dict(os.environ, {'SOILIE_R2_ENDPOINT': ENDPOINT,
             'SOILIE_R2_ACCESS_KEY_ID': 'r2-access', 'SOILIE_R2_SECRET_ACCESS_KEY': 'r2-secret'}, clear=True), \
             patch('serverless.cloud_benchmark.research_storage.boto3.Session') as aws, \
             patch('serverless.cloud_benchmark.research_storage.botocore.session.Session') as isolated:
            result = r2_client()
            self.assertIsInstance(result, ResearchR2)
            aws.assert_not_called()
            client = isolated.return_value.create_client
            self.assertEqual(ENDPOINT, client.call_args.kwargs['endpoint_url'])
            self.assertEqual('r2-access', client.call_args.kwargs['aws_access_key_id'])
        with patch.dict(os.environ, {'SOILIE_R2_ENDPOINT': ENDPOINT}, clear=True), \
             patch('serverless.cloud_benchmark.research_storage.botocore.session.Session') as client:
            with self.assertRaises(ValueError):
                r2_client()
            client.assert_not_called()
        with patch.dict(os.environ, {'SOILIE_R2_ENDPOINT': ENDPOINT, 'SOILIE_R2_ACCESS_KEY_ID': 'r2-access',
             'SOILIE_R2_SECRET_ACCESS_KEY': 'r2-secret', 'AWS_PROFILE': 'nonexistent-profile',
             'AWS_CONFIG_FILE': os.devnull, 'AWS_SHARED_CREDENTIALS_FILE': os.devnull,
             'AWS_EC2_METADATA_DISABLED': 'true'}, clear=True):
            self.assertIsInstance(r2_client(), ResearchR2)

    def test_frozen_keys_route_to_separate_buckets_and_forbid_unsafe_paths(self):
        target = MagicMock()
        proxy = ResearchR2(target)
        proxy.put_object(Bucket='soilie3d-data', Key='private/new-benchmark-20261119/x',
                         Body=b'x', ServerSideEncryption='AES256', ChecksumSHA256='ignored')
        self.assertEqual('soilie3d-private-staging', target.put_object.call_args.kwargs['Bucket'])
        self.assertNotIn('ServerSideEncryption', target.put_object.call_args.kwargs)
        proxy.get_object(Bucket='soilie3d-research-private-204357388741', Key='research-checkpoints/x')
        self.assertEqual('soilie3d-research-checkpoints', target.get_object.call_args.kwargs['Bucket'])
        proxy.get_object(Bucket='soilie3d-benchmark-temporary-results-3xvd6xnlrbbs', Key='attempts/x')
        self.assertEqual('soilie3d-benchmark-attempts', target.get_object.call_args.kwargs['Bucket'])
        with self.assertRaises(ValueError):
            proxy.get_object(Bucket='soilie3d-data', Key='private/../outside')

    def test_existing_publication_uploader_verifies_r2_bytes(self):
        from serverless.benchmark.stream_archive import upload
        fake = MemoryR2()
        raw = b'public artifact fixture'
        digest = hashlib.sha256(raw).hexdigest()
        key = 'files/outputs/website-comparisons/fixture.json'
        self.assertEqual(digest, upload(ResearchR2(fake), 'soilie3d-data', key, raw,
                                        'application/json', digest, len(raw))['sha256'])
        self.assertEqual(raw, fake.values['soilie3d-data-staging', key])

    def test_checkpoint_restore_is_immutable_owner_scoped_and_validates_hashes(self):
        fake = MemoryR2()
        vault = Vault(fake, 'a' * 64, 'owner-123')
        base = Path(__file__).resolve().parents[2] / '.codex' / 'tests'
        base.mkdir(parents=True, exist_ok=True)
        with tempfile.TemporaryDirectory(dir=base) as temp:
            root, restored = Path(temp) / 'root', Path(temp) / 'restored'
            root.mkdir()
            (root / 'protocol.json').write_bytes(b'frozen')
            vault.seal(root)
            execution = root / 'execution' / 'case-1'
            execution.mkdir(parents=True)
            (execution / 'raw-response.txt').write_bytes(b'genuine-capture')
            vault.capture(root, 'case-1', execution / 'raw-response.txt')
            vault.checkpoint(root, 'case-1', b'response')
            vault.checkpoint(root, 'case-1', b'response')
            with self.assertRaises(ValueError):
                vault.checkpoint(root, 'case-1', b'altered')
            vault.restore(restored)
            self.assertEqual(b'response', (restored / 'responses/case-1.json').read_bytes())
            self.assertEqual(b'genuine-capture', (restored / 'execution/case-1/raw-response.txt').read_bytes())
            with self.assertRaises(ValueError):
                Vault(fake, 'a' * 64, 'owner-other').check_owner()
            with self.assertRaises(ValueError):
                vault.capture(root, 'case-1', root / 'protocol.json')
            fake.values['soilie3d-publication-work', vault.prefix + 'artifacts/protocol.json'] = b'tampered'
            with self.assertRaises(ValueError):
                vault.restore(Path(temp) / 'bad-restore')

    def test_original_version_receipt_restores_exact_r2_bytes(self):
        from serverless.cloud_benchmark.research_restore import restore
        fake = MemoryR2()
        key = 'research-checkpoints/example/archive.tar.gz'
        fake.values['soilie3d-research-checkpoints', key] = b'archived'
        receipt = {'bucket': 'soilie3d-research-private-204357388741', 'key': key,
                   'versionId': 'original-aws-version', 'sha256': hashlib.sha256(b'archived').hexdigest(), 'bytes': 8}
        base = Path(__file__).resolve().parents[2] / '.codex' / 'tests'
        base.mkdir(parents=True, exist_ok=True)
        with tempfile.TemporaryDirectory(dir=base) as temp:
            output = Path(temp) / 'archive.tar.gz'
            self.assertTrue(restore(ResearchR2(fake), receipt, output)['originalVersionRetainedAsProvenance'])
            self.assertEqual(b'archived', output.read_bytes())
            with self.assertRaises(FileExistsError):
                restore(ResearchR2(fake), receipt, output)
            fake.values['soilie3d-research-checkpoints', key] = b'tampered'
            with self.assertRaises(ValueError):
                restore(ResearchR2(fake), receipt, Path(temp) / 'tampered')

    def test_handoff_open_checks_frozen_manifest_and_artifact(self):
        from serverless.cloud_benchmark.handoff_r2 import open_artifact
        fake = MemoryR2()
        prefix = 'handoffs/example/'
        key = prefix + 'files/decision.md'
        payload = b'authoritative fixture'
        manifest = json.dumps({'files': [{'key': key, 'bytes': len(payload),
                                          'sha256': hashlib.sha256(payload).hexdigest()}]}).encode()
        fake.values['soilie3d-publication-work', prefix + 'manifest.json'] = manifest
        fake.values['soilie3d-publication-work', key] = payload
        base = Path(__file__).resolve().parents[2] / '.codex' / 'tests'
        base.mkdir(parents=True, exist_ok=True)
        with tempfile.TemporaryDirectory(dir=base) as temp:
            output = Path(temp) / 'decision.md'
            result = open_artifact(fake, prefix + 'manifest.json', hashlib.sha256(manifest).hexdigest(), key, output)
            self.assertEqual(hashlib.sha256(payload).hexdigest(), result['sha256'])
            with self.assertRaises(ValueError):
                open_artifact(fake, prefix + 'manifest.json', '0' * 64, key, Path(temp) / 'bad')

    def test_luna_raw_stdin_preserves_bytes_and_clipboard_uses_utf8(self):
        import io
        from serverless.cloud_benchmark.luna_work_r2 import raw_response
        payload = b'line\r\n\xff\x00 end'
        with patch('serverless.cloud_benchmark.luna_work_r2.sys.stdin', new=type('Input', (), {'buffer': io.BytesIO(payload)})()):
            self.assertEqual(payload, raw_response('-'))
        with patch('tkinter.Tk') as tk:
            tk.return_value.clipboard_get.return_value = 'actual\r\n response é'
            self.assertEqual('actual\r\n response é'.encode('utf-8'), raw_response(None, True))
            tk.return_value.destroy.assert_called_once()

    def test_luna_work_packet_capture_and_restore_stay_unscored(self):
        from serverless.cloud_benchmark.luna_work_r2 import canonical, stage, read_packet, capture, recover
        from serverless.cloud_benchmark.review_r2 import sha
        payload = {'model': 'gpt-4', 'messages': [{'role': 'user', 'content': 'Frozen target Layout:\n'}]}
        plan = canonical({'requests': [{'id': 'bedroom-1', 'request': payload, 'requestSha256': sha(canonical(payload))}]})
        gate = {'schemaVersion': 1, 'study': 'layoutgpt-luna-work-120x120', 'passed': True,
                'planSha256': sha(plan), 'provider': 'chatgpt-work', 'model': 'GPT-6 Luna', 'effort': 'lowest',
                'targets': {'bedroom': 120, 'living_room': 120}, 'methodChecksPassed': True,
                'eligibleTaskIds': ['bedroom-1'], 'phase': 'pilot'}
        fake = MemoryR2()
        packet = stage(fake, 'owner-123', plan, canonical(gate), 'bedroom-1')
        self.assertNotIn('model', packet['messages'][0])
        self.assertEqual(packet, read_packet(fake, 'owner-123', sha(plan), 'bedroom-1')[1])
        for raw, ui in ((b'', b'ui fixture'), (b'raw fixture', b'')):
            with self.assertRaisesRegex(ValueError, 'both required'):
                capture(fake, 'owner-123', sha(plan), 'bedroom-1', raw, ui)
        captured = capture(fake, 'owner-123', sha(plan), 'bedroom-1', b'raw fixture', b'ui fixture')
        self.assertEqual('captured_unvalidated', captured['status'])
        base = Path(__file__).resolve().parents[2] / '.codex' / 'tests'
        base.mkdir(parents=True, exist_ok=True)
        with tempfile.TemporaryDirectory(dir=base) as temp:
            output = Path(temp) / 'restore'
            recover(fake, 'owner-123', sha(plan), 'bedroom-1', captured['captureSha256'], output)
            self.assertEqual(b'raw fixture', (output / 'raw-response.txt').read_bytes())
        gate['phase'] = 'full'
        with self.assertRaisesRegex(ValueError, 'pilot'):
            stage(MemoryR2(), 'owner-123', plan, canonical(gate), 'bedroom-1')


class WorkIngestionTests(ReviewProviderTests):
    def test_frozen_ui_fixture_is_validated_then_checkpointed_and_restored(self):
        from serverless.cloud_benchmark.review_r2 import ingest
        from serverless.cloud_benchmark.staged_pilot import digest
        protocol, row, reviewer, packet, receipt, answer = self.capture()
        protocol.update(stage='full_counterbalanced', fullCampaignAuthorized=True)
        for path, document in (
            ('protocol.json', protocol), ('protocol-sha256.json', {'sha256': digest(protocol)}),
            ('diagram-audit.json', {'passed': True, 'protocolSha256': digest(protocol)}),
            ('preflight.json', {'passed': True, 'protocolSha256': digest(protocol),
                                'packetIndexSha256': digest({'a': packet})}),
        ):
            (self.root / path).write_bytes(json.dumps(document).encode())
        fake = MemoryR2()
        vault = Vault(fake, digest(protocol), 'owner-123')
        vault.seal(self.root)
        with patch('serverless.cloud_benchmark.review_r2.vault_for', return_value=vault):
            ingest(self.root, 'a', answer, receipt)
            ingest(self.root, 'a', answer, receipt)
        restored = self.root / 'restored-fixture'
        vault.restore(restored)
        self.assertEqual((self.root / 'responses/a.json').read_bytes(), (restored / 'responses/a.json').read_bytes())
        self.assertEqual((self.root / 'execution/a/ui-evidence.json').read_bytes(),
                         (restored / 'execution/a/ui-evidence.json').read_bytes())

    def test_unready_protocol_never_writes_r2(self):
        from serverless.cloud_benchmark.review_r2 import ingest
        protocol, row, reviewer, packet, receipt, answer = self.capture()
        with patch('serverless.cloud_benchmark.review_r2.vault_for') as vault:
            with self.assertRaisesRegex(ValueError, 'authorized'):
                ingest(self.root, 'a', answer, receipt)
            vault.assert_not_called()


if __name__ == '__main__':
    unittest.main()

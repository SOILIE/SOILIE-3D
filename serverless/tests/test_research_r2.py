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
    def reserve_fixture(self, vault, receipt, assignment_id='a'):
        """Synthetic reservation/archive only; no real dispatch is represented."""
        import base64
        from serverless.cloud_benchmark.review_r2 import sha
        message = (self.root / 'execution/a/message.txt').read_text(encoding='utf-8')
        image = (self.root / 'execution/a/pair.png').read_bytes()
        neutral = (json.dumps({'message': message, 'imagePngBase64': base64.b64encode(image).decode('ascii'),
                              'messageSha256': sha(message.encode()), 'imageSha256': sha(image)},
                             sort_keys=True) + '\n').encode()
        archive_key = vault.prefix + 'agent-deliveries/' + assignment_id + '/packet.json'
        vault.put(archive_key, neutral)
        reservation = {'schemaVersion': 1, 'owner': vault.owner, 'assignmentId': assignment_id,
                       'protocolSha256': receipt['protocolSha256'], 'manifestSha256': receipt['manifestSha256'],
                       'taskName': receipt['taskId'], 'packetPath': receipt['packetPath'],
                       'packetSha256': receipt['packetSha256'], 'packetArchiveKey': archive_key,
                       'launcherMessageSha256': receipt['launcherMessageSha256'],
                       'model': 'gpt-6.2-astra', 'reasoningEffort': 'max', 'forkTurns': 'none'}
        vault.put(vault.prefix + 'agent-dispatches/' + assignment_id + '/reservation.json',
                  json.dumps(reservation, sort_keys=True).encode())

    def test_subagent_fixture_ingests_idempotently_with_unique_task_context_binding(self):
        from serverless.cloud_benchmark.review_r2 import ingest
        from serverless.cloud_benchmark.staged_pilot import digest
        protocol, row, reviewer, packet, receipt, answer = self.subagent_capture()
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
        receipt['protocolSha256'] = digest(protocol)
        receipt['manifestSha256'] = hashlib.sha256(fake.values['soilie3d-publication-work', vault.prefix + 'sealed.json']).hexdigest()
        self.reserve_fixture(vault, receipt)
        with patch('serverless.cloud_benchmark.review_r2.vault_for', return_value=vault):
            ingest(self.root, 'a', answer, receipt)
            ingest(self.root, 'a', answer, receipt)
        self.reserve_fixture(vault, receipt, 'different-assignment')
        with self.assertRaisesRegex(ValueError, 'Immutable'):
            vault.claim_subagent_execution('different-assignment', receipt)
        restored = self.root / 'subagent-restored'
        vault.restore(restored)
        self.assertEqual((self.root / 'responses/a.json').read_bytes(), (restored / 'responses/a.json').read_bytes())
        self.assertTrue((restored / 'execution/a/runtime-evidence.json').exists())
        self.assertFalse((restored / 'execution/a/ui-evidence.json').exists())

    def test_finalize_subagent_builds_receipt_and_retains_bad_raw_before_validation(self):
        from serverless.cloud_benchmark.review_r2 import finalize_subagent, sha
        from serverless.cloud_benchmark.staged_pilot import digest
        protocol, row, reviewer, packet, receipt, answer = self.subagent_capture()
        protocol.update(stage='full_counterbalanced', fullCampaignAuthorized=True)
        for name, value in (
            ('protocol.json', protocol), ('protocol-sha256.json', {'sha256': digest(protocol)}),
            ('diagram-audit.json', {'passed': True, 'protocolSha256': digest(protocol)}),
            ('preflight.json', {'passed': True, 'protocolSha256': digest(protocol),
                                'packetIndexSha256': digest({'a': packet})}),
        ):
            (self.root / name).write_bytes(json.dumps(value).encode())
        captures = self.root / 'extractor-output'
        captures.mkdir()
        for name in ('raw-response.txt', 'runtime-evidence.json', 'launcher-message.txt'):
            source = self.root / 'execution/a' / name
            (captures / name).write_bytes(source.read_bytes())
            source.unlink()
        for invalid_raw in (True, False):
            fake = MemoryR2()
            vault = Vault(fake, digest(protocol), 'owner-123')
            vault.seal(self.root)
            receipt['protocolSha256'] = digest(protocol)
            receipt['manifestSha256'] = sha(fake.values['soilie3d-publication-work', vault.prefix + 'sealed.json'])
            self.reserve_fixture(vault, receipt)
            collector = self.root / ('collector-' + str(invalid_raw))
            original = (captures / 'raw-response.txt').read_bytes()
            if invalid_raw:
                (captures / 'raw-response.txt').write_bytes(b'{invalid model output')
                with self.assertRaises(ValueError):
                    finalize_subagent(vault, collector, 'a', receipt['manifestSha256'], captures,
                                      receipt['packetPath'], receipt['packetSha256'])
                raw_key = vault.prefix + 'capture-bytes/a/' + sha(b'{invalid model output')
                self.assertEqual(b'{invalid model output', fake.values['soilie3d-publication-work', raw_key])
                self.assertFalse((collector / 'responses/a.json').exists())
                (captures / 'raw-response.txt').write_bytes(original)
            else:
                result = finalize_subagent(vault, collector, 'a', receipt['manifestSha256'], captures,
                                          receipt['packetPath'], receipt['packetSha256'])
                self.assertTrue(result['validatedCheckpoint'])
                saved = json.loads((collector / 'responses/a.json').read_bytes())
                self.assertEqual(receipt['taskId'], saved['receipt']['taskId'])
                self.assertEqual('codex-subagent', saved['receipt']['provider'])
                self.assertNotIn('attempt', saved['receipt'])
                self.assertEqual(result, finalize_subagent(vault, collector, 'a', receipt['manifestSha256'], captures,
                                                          receipt['packetPath'], receipt['packetSha256']))

    def test_single_packet_open_restores_exact_delivery_and_interrupted_captures(self):
        from serverless.cloud_benchmark.review_r2 import sha
        from serverless.cloud_benchmark.staged_pilot import digest
        protocol, row, reviewer, packet, receipt, answer = self.capture(model='GPT-6.2 Astra')
        protocol.update(stage='full_counterbalanced', fullCampaignAuthorized=True)
        for name, document in (
            ('protocol.json', protocol), ('protocol-sha256.json', {'sha256': digest(protocol)}),
            ('diagram-audit.json', {'passed': True, 'protocolSha256': digest(protocol)}),
            ('preflight.json', {'passed': True, 'protocolSha256': digest(protocol),
                                'packetIndexSha256': digest({'a': packet})}),
        ):
            (self.root / name).write_bytes(json.dumps(document).encode())
        unrelated = self.root / 'packets/not-this-assignment.png'
        unrelated.write_bytes(b'Unrelated image must stay remote')
        execution = self.root / 'execution/a'
        saved_execution = {path.name: path.read_bytes() for path in execution.iterdir()}
        for path in execution.iterdir():
            path.unlink()
        execution.rmdir()
        fake = MemoryR2()
        vault = Vault(fake, digest(protocol), 'owner-123')
        vault.seal(self.root)
        manifest_sha = sha(fake.values['soilie3d-publication-work', vault.prefix + 'sealed.json'])
        restored = self.root / 'selected'
        before = dict(fake.values)
        dry_root = self.root / 'dry-open-must-not-exist'
        dry = vault.open_assignment(dry_root, 'a', manifest_sha, dry_run=True)
        self.assertFalse(dry_root.exists())
        self.assertTrue(dry['dryRun'])
        self.assertEqual('ready_for_fresh_isolated_context', dry['status'])
        result = vault.open_assignment(restored, 'a', manifest_sha)
        self.assertEqual('ready_for_fresh_isolated_context', result['status'])
        self.assertEqual(0, result['reviewCalls'])
        self.assertEqual(before, fake.values)
        self.assertFalse((restored / 'packets/not-this-assignment.png').exists())
        self.assertEqual(saved_execution['message.txt'],
                         (restored / result['userMessage']).read_bytes())
        with patch.object(vault, 'get', wraps=vault.get) as remote_read:
            cached = vault.open_assignment(restored, 'a', manifest_sha)
        self.assertEqual('ready_for_fresh_isolated_context', cached['status'])
        self.assertEqual(7, cached['verifiedLocalCacheHits'])
        self.assertEqual(0, cached['artifactBytesFetched'])
        self.assertNotIn(vault.prefix + 'artifacts/protocol.json',
                         [call.args[0] for call in remote_read.call_args_list])
        execution.mkdir()
        for name, raw in saved_execution.items():
            (execution / name).write_bytes(raw)
        # Even a capture whose upload failed forbids an automatic replacement.
        (restored / 'execution/a/raw-response.txt').write_bytes(
            (self.root / 'execution/a/raw-response.txt').read_bytes())
        self.assertEqual('captured_unvalidated_do_not_recollect',
                         vault.open_assignment(restored, 'a', manifest_sha)['status'])
        for name in ('raw-response.txt', 'ui-evidence.json'):
            vault.capture(self.root, 'a', self.root / 'execution/a' / name)
        result = vault.open_assignment(restored, 'a', manifest_sha)
        self.assertEqual('captured_unvalidated_do_not_recollect', result['status'])
        self.assertEqual((self.root / 'execution/a/raw-response.txt').read_bytes(),
                         (restored / 'execution/a/raw-response.txt').read_bytes())
        from serverless.cloud_benchmark.review_r2 import ingest
        with patch('serverless.cloud_benchmark.review_r2.vault_for', return_value=vault):
            ingest(self.root, 'a', answer, receipt)
        self.assertEqual('checkpoint_restored_requires_validation',
                         vault.open_assignment(restored, 'a', manifest_sha)['status'])
        self.assertEqual((self.root / 'responses/a.json').read_bytes(),
                         (restored / 'responses/a.json').read_bytes())
        disposable = self.root / 'disposable-case'
        vault.open_assignment(disposable, 'a', manifest_sha)
        peer = disposable / 'peer-work.txt'
        peer.write_text('Preserve unrelated work', encoding='utf-8')
        with self.assertRaisesRegex(ValueError, 'unrelated'):
            vault.discard_assignment(disposable, 'a', manifest_sha)
        self.assertTrue((disposable / 'protocol.json').exists())
        peer.unlink()
        empty_peer = disposable / 'peer-empty-directory'
        empty_peer.mkdir()
        with self.assertRaisesRegex(ValueError, 'unrelated'):
            vault.discard_assignment(disposable, 'a', manifest_sha)
        empty_peer.rmdir()
        protocol_key = ('soilie3d-publication-work', vault.prefix + 'artifacts/protocol.json')
        remote_protocol = fake.values[protocol_key]
        fake.values[protocol_key] = b'damaged remote shared protocol despite valid local cache'
        with self.assertRaisesRegex(ValueError, 'checksum'):
            vault.discard_assignment(disposable, 'a', manifest_sha)
        self.assertTrue((disposable / 'protocol.json').exists())
        fake.values[protocol_key] = remote_protocol
        before_discard = dict(fake.values)
        self.assertTrue(vault.discard_assignment(disposable, 'a', manifest_sha)['remoteCheckpointPreserved'])
        self.assertFalse(disposable.exists())
        self.assertEqual(before_discard, fake.values)
        with self.assertRaisesRegex(ValueError, 'manifest'):
            vault.open_assignment(self.root / 'bad-manifest', 'a', '0' * 64)
        (restored / 'execution/a/message.txt').write_bytes(b'changed local message')
        with self.assertRaisesRegex(ValueError, 'Existing local'):
            vault.open_assignment(restored, 'a', manifest_sha)
        fake.values['soilie3d-publication-work', vault.prefix + 'artifacts/' + packet['file']] = b'tampered'
        with self.assertRaisesRegex(ValueError, 'checksum'):
            vault.open_assignment(self.root / 'bad-packet', 'a', manifest_sha)

    def test_sealed_active_capture_and_response_are_never_reported_as_fresh(self):
        from serverless.cloud_benchmark.review_r2 import sha
        from serverless.cloud_benchmark.staged_pilot import digest, record
        protocol, row, reviewer, packet, receipt, answer = self.capture(model='GPT-6.2 Astra')
        protocol.update(stage='full_counterbalanced', fullCampaignAuthorized=True)
        for name, document in (
            ('protocol.json', protocol), ('protocol-sha256.json', {'sha256': digest(protocol)}),
            ('diagram-audit.json', {'passed': True, 'protocolSha256': digest(protocol)}),
            ('preflight.json', {'passed': True, 'protocolSha256': digest(protocol),
                                'packetIndexSha256': digest({'a': packet})}),
        ):
            (self.root / name).write_bytes(json.dumps(document).encode())
        for has_response in (False, True):
            if has_response:
                record(self.root, 'a', answer, receipt)
            fake = MemoryR2()
            vault = Vault(fake, digest(protocol), 'owner-123')
            vault.seal(self.root)
            manifest_sha = sha(fake.values['soilie3d-publication-work', vault.prefix + 'sealed.json'])
            expected = ('local_response_requires_validation_do_not_recollect' if has_response
                        else 'captured_unvalidated_do_not_recollect')
            for dry_run in (True, False):
                output = self.root / ('opened-' + str(has_response) + '-' + str(dry_run))
                result = vault.open_assignment(output, 'a', manifest_sha, dry_run=dry_run)
                self.assertEqual(expected, result['status'])
                self.assertEqual(not dry_run, output.exists())
                if not dry_run:
                    self.assertEqual((self.root / 'execution/a/raw-response.txt').read_bytes(),
                                     (output / 'execution/a/raw-response.txt').read_bytes())
                    self.assertEqual(has_response, (output / 'responses/a.json').exists())
                    with self.assertRaisesRegex(ValueError, 'durable R2 response checkpoint'):
                        vault.discard_assignment(output, 'a', manifest_sha)
                    self.assertTrue((output / 'protocol.json').exists())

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

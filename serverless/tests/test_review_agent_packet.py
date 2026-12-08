"""Synthetic broker exports only: no judges, network calls, or study ratings."""
import json
from pathlib import Path
import unittest

from serverless.cloud_benchmark.review_agent_packet import export_packet, evict_packet, reconstruct
from serverless.cloud_benchmark.review_r2 import Vault, sha, BUCKET
from serverless.cloud_benchmark.staged_pilot import digest
from serverless.tests.test_research_r2 import MemoryR2
from serverless.tests import test_review_provider as fixtures


class AgentPacketTests(unittest.TestCase):
    setUp = fixtures.ReviewProviderTests.setUp
    protocol = fixtures.ReviewProviderTests.protocol
    capture = fixtures.ReviewProviderTests.capture

    def freeze(self, subagent=False, assignment_ids=None):
        protocol, row, reviewer, packet, receipt, answer = self.capture(model='GPT-6.2 Astra')
        if subagent:
            from serverless.cloud_benchmark.review_provider import apply_review_config, select_review_config
            apply_review_config(protocol, select_review_config('codex-subagent', 'GPT-6.2 Astra', 'max'))
        if assignment_ids is not None:
            protocol['assignments'] = [{**row, 'assignmentId': name} for name in assignment_ids]
        packet_index = {item['assignmentId']: packet for item in protocol['assignments']}
        (self.root / 'packets/index.json').write_text(json.dumps(packet_index), encoding='utf-8')
        protocol.update(stage='full_counterbalanced', fullCampaignAuthorized=True)
        for name, value in (
            ('protocol.json', protocol), ('protocol-sha256.json', {'sha256': digest(protocol)}),
            ('preflight.json', {'passed': True, 'protocolSha256': digest(protocol),
                                'packetIndexSha256': digest(packet_index)}),
            ('diagram-audit.json', {'passed': True, 'protocolSha256': digest(protocol)}),
        ):
            (self.root / name).write_text(json.dumps(value), encoding='utf-8')
        self.message = (self.root / 'execution/a/message.txt').read_text(encoding='utf-8')
        self.image = (self.root / packet['file']).read_bytes()
        for path in (self.root / 'execution/a').iterdir():
            path.unlink()
        (self.root / 'execution/a').rmdir()
        (self.root / 'execution').rmdir()
        fake = MemoryR2()
        vault = Vault(fake, digest(protocol), 'owner-123')
        vault.seal(self.root)
        manifest_sha = sha(fake.values[BUCKET, vault.prefix + 'sealed.json'])
        return fake, vault, manifest_sha, packet

    def export(self, subagent=False):
        fake, vault, manifest_sha, packet = self.freeze(subagent=subagent)
        export = export_packet(vault, 'a', manifest_sha, self.root / 'broker')
        return fake, vault, export, packet

    def test_neutral_export_archived_before_local_write_and_exactly_reconstructs(self):
        import base64
        fake, vault, export, packet = self.export()
        path = Path(export['packetPath'])
        raw = path.read_bytes()
        self.assertEqual(fake.values[BUCKET, export['archiveKey']], raw)
        neutral = json.loads(raw)
        self.assertEqual({'message', 'imagePngBase64', 'messageSha256', 'imageSha256'}, set(neutral))
        self.assertEqual(self.message, neutral['message'])
        self.assertEqual(self.image, base64.b64decode(neutral['imagePngBase64']))
        self.assertEqual(sha(raw), export['packetSha256'])
        self.assertEqual({'packet.json'}, {p.name for p in path.parent.iterdir()})
        # No frozen protocol, source mapping, generator label, or assignment is
        # written into this neutral directory. Source fixture lives elsewhere.
        self.assertNotIn('layoutgpt', raw.decode())
        self.assertNotIn('soilie', raw.decode().lower())
        self.assertNotIn('assignmentId', raw.decode())
        self.assertEqual(0, export['reviewCalls'])
        before = dict(fake.values)
        evict_packet(vault, path, export['archiveKey'], export['packetSha256'])
        self.assertFalse(path.parent.exists())
        self.assertEqual(before, fake.values)

    def test_missing_corrupt_remote_or_changed_local_bytes_never_allow_eviction(self):
        fake, vault, export, packet = self.export()
        path = Path(export['packetPath'])
        original = path.read_bytes()
        key = (BUCKET, export['archiveKey'])
        fake.values[key] = b'corrupt remote'
        with self.assertRaisesRegex(ValueError, 'differs'):
            evict_packet(vault, path, export['archiveKey'], export['packetSha256'])
        self.assertEqual(original, path.read_bytes())
        del fake.values[key]
        with self.assertRaises(KeyError):
            evict_packet(vault, path, export['archiveKey'], export['packetSha256'])
        self.assertTrue(path.exists())
        fake.values[key] = original
        path.write_bytes(b'local unarchived work')
        with self.assertRaisesRegex(ValueError, 'differs'):
            evict_packet(vault, path, export['archiveKey'], export['packetSha256'])
        self.assertEqual(b'local unarchived work', path.read_bytes())

    def test_peer_files_block_eviction_without_mutation(self):
        fake, vault, export, packet = self.export()
        path = Path(export['packetPath'])
        peer = path.parent / 'raw-response.txt'
        peer.write_bytes(b'unarchived response')
        with self.assertRaisesRegex(ValueError, 'unrelated'):
            evict_packet(vault, path, export['archiveKey'], export['packetSha256'])
        self.assertEqual(b'unarchived response', peer.read_bytes())
        self.assertTrue(path.exists())

    def test_source_tampering_and_existing_capture_refuse_new_delivery(self):
        fake, vault, manifest_sha, packet = self.freeze()
        with self.assertRaisesRegex(ValueError, 'manifest'):
            reconstruct(vault, 'a', '0' * 64)
        key = (BUCKET, vault.prefix + 'artifacts/' + packet['file'])
        original = fake.values[key]
        fake.values[key] = b'changed image'
        with self.assertRaisesRegex(ValueError, 'checksum'):
            reconstruct(vault, 'a', manifest_sha)
        fake.values[key] = original
        fake.values[BUCKET, vault.prefix + 'acquisitions/a/retained.json'] = b'{}'
        with self.assertRaisesRegex(ValueError, 'recover'):
            reconstruct(vault, 'a', manifest_sha)

    def test_launcher_has_one_loader_and_preserves_exact_neutral_image_path(self):
        from serverless.cloud_benchmark.review_agent_packet import loader_code, launcher_message
        path = r'C:\Users\PrivateAccount\SOILIE-3D\.codex\0123456789abcdef0123456789abcdef\packet.json'
        checksum = 'a' * 64
        code = loader_code(path, checksum)
        prompt = launcher_message(path, checksum)
        self.assertEqual(code, prompt.split('\n\n', 1)[1])
        self.assertEqual(1, code.count('tools.mcp__node_repl__js('))
        self.assertIn('fs.readFile(', code)
        self.assertIn('nodeRepl.emitImage({bytes: png', code)
        self.assertIn('nodeRepl.write(packet.message)', code)
        self.assertNotIn('nodeRepl.write(packet.imagePngBase64)', code)
        self.assertNotIn('SOILIE', prompt)
        self.assertNotIn('PrivateAccount', prompt)
        self.assertNotIn(path, prompt)
        self.assertNotIn('Astra', prompt)
        self.assertNotIn('assignment', prompt)
        self.assertIn(checksum, code)
        with self.assertRaisesRegex(ValueError, 'SHA-256'):
            loader_code(path, 'bad')


    def test_encoded_loader_opens_exact_native_packet_and_preserves_input_bytes(self):
        import base64
        import subprocess
        from serverless.cloud_benchmark.review_agent_packet import loader_code, launcher_message
        fake, vault, export, packet = self.export()
        path = export['packetPath']
        code = loader_code(path, export['packetSha256'])
        node_code, _ = json.JSONDecoder().raw_decode(code.split('{code: ', 1)[1])
        encoded = base64.b64encode(path.encode('utf-8')).decode('ascii')
        self.assertIn(encoded, node_code)
        self.assertNotIn('SOILIE', launcher_message(path, export['packetSha256']))
        # Run the exact allowlisted Node loader with only display stubs. A wrong
        # decoded path or modified message/PNG makes this local test fail.
        program = ("const seen = {}; const nodeRepl = {write(value) {seen.message = value;}, "
                   "async emitImage(value) {seen.image = value.bytes.toString('base64'); "
                   "seen.mime = value.mimeType;}};\n" + node_code +
                   "\nconsole.log(JSON.stringify(seen));")
        completed = subprocess.run(['node', '--input-type=module', '-'], input=program,
                                   text=True, encoding='utf-8', capture_output=True, check=True)
        observed = json.loads(completed.stdout)
        self.assertEqual(self.message, observed['message'])
        self.assertEqual(self.image, base64.b64decode(observed['image']))
        self.assertEqual('image/png', observed['mime'])

    def test_begin_returns_launcher_once_and_terminal_failure_never_recycles(self):
        from serverless.cloud_benchmark.review_agent_packet import (
            begin_dispatch, recover_dispatches, record_dispatch_failure)
        fake, vault, export, packet = self.export(subagent=True)
        self.assertEqual([], recover_dispatches(vault))
        first = begin_dispatch(vault, 'a', export['manifestSha256'], export['packetPath'], export['packetSha256'])
        self.assertTrue(first['launchAuthorized'])
        self.assertEqual('none', first['spawn']['fork_turns'])
        self.assertEqual('gpt-6.2-astra', first['spawn']['model'])
        self.assertEqual('max', first['spawn']['reasoning_effort'])
        again = begin_dispatch(vault, 'a', export['manifestSha256'], export['packetPath'], export['packetSha256'])
        self.assertFalse(again['launchAuthorized'])
        self.assertNotIn('spawn', again)
        self.assertEqual(first['reservation'], again['reservation'])
        result = record_dispatch_failure(vault, 'a', 'Synthetic interrupted dispatch', b'partial raw capture')
        self.assertEqual('terminal_unscored_failure', result['status'])
        self.assertFalse(result['terminal']['counted'])
        self.assertEqual(b'partial raw capture',
                         fake.values[BUCKET, vault.prefix + 'agent-dispatches/a/failure-response.bin'])
        self.assertEqual('terminal_unscored_failure',
                         begin_dispatch(vault, 'a', export['manifestSha256'], export['packetPath'], export['packetSha256'])['status'])
        self.assertEqual(1, len(recover_dispatches(vault)))

    def test_dispatch_crash_after_reservation_requires_reconciliation(self):
        from unittest.mock import patch
        from serverless.cloud_benchmark.review_agent_packet import begin_dispatch
        fake, vault, export, packet = self.export(subagent=True)
        original = vault.get
        def interrupted_read(key):
            if key.endswith('/reservation.json'):
                raise OSError('Synthetic crash after successful conditional write')
            return original(key)
        with patch.object(vault, 'get', side_effect=interrupted_read):
            with self.assertRaises(OSError):
                begin_dispatch(vault, 'a', export['manifestSha256'], export['packetPath'], export['packetSha256'])
        result = begin_dispatch(vault, 'a', export['manifestSha256'], export['packetPath'], export['packetSha256'])
        self.assertEqual('reconciliation_required', result['status'])
        self.assertNotIn('spawn', result)

    def test_work_package_cannot_begin_subagent_dispatch(self):
        from serverless.cloud_benchmark.review_agent_packet import begin_dispatch, recover_dispatches
        fake, vault, export, packet = self.export()
        with self.assertRaisesRegex(ValueError, 'isolated-subagent'):
            begin_dispatch(vault, 'a', export['manifestSha256'], export['packetPath'], export['packetSha256'])
        self.assertEqual([], recover_dispatches(vault))

    def test_competing_dispatch_reservation_returns_no_second_launcher(self):
        from unittest.mock import patch
        from botocore.exceptions import ClientError
        from serverless.cloud_benchmark.review_agent_packet import begin_dispatch
        fake, vault, export, packet = self.export(subagent=True)
        original = fake.put_object
        def competitor_wins(**kwargs):
            if kwargs['Key'].endswith('/reservation.json'):
                other = json.loads(kwargs['Body'])
                other['taskName'] = 'judge_' + 'b' * 32
                original(**{**kwargs, 'Body': json.dumps(other, sort_keys=True).encode()})
                raise ClientError({'Error': {'Code': 'PreconditionFailed'}}, 'PutObject')
            return original(**kwargs)
        with patch.object(fake, 'put_object', side_effect=competitor_wins):
            result = begin_dispatch(vault, 'a', export['manifestSha256'], export['packetPath'], export['packetSha256'])
        self.assertEqual('reconciliation_required', result['status'])
        self.assertEqual('judge_' + 'b' * 32, result['reservation']['taskName'])
        self.assertNotIn('spawn', result)


    def test_queue_preserves_frozen_order_excludes_all_progress_and_bounds_capacity(self):
        from serverless.cloud_benchmark.review_agent_packet import (
            plan_queue, begin_dispatch, record_dispatch_failure)
        order = ['case-c', 'case-a', 'case-b', 'case-f', 'case-e', 'case-d']
        fake, vault, manifest_sha, packet = self.freeze(subagent=True, assignment_ids=order)
        initial = plan_queue(vault, manifest_sha)
        self.assertEqual(order[:3], initial['selectedAssignmentIds'])
        self.assertEqual({'unopened': 6}, initial['counts'])
        self.assertFalse(initial['launchAuthorized'])
        # Two genuine synthetic reservations: failure is terminal/excluded;
        # unresolved reservation remains busy. No actual child is launched.
        for name in ('case-a', 'case-f'):
            packet_export = export_packet(vault, name, manifest_sha, self.root / 'broker')
            begin_dispatch(vault, name, manifest_sha, packet_export['packetPath'], packet_export['packetSha256'])
        record_dispatch_failure(vault, 'case-a', 'Synthetic unscored failure')
        for suffix, name in (('checkpoints/case-c.json', 'case-c'),
                             ('acquisitions/case-b/raw.json', 'case-b')):
            fake.values[BUCKET, vault.prefix + suffix] = json.dumps(
                {'owner': vault.owner, 'assignmentId': name, 'files': []}).encode()
        before = dict(fake.values)
        plan = plan_queue(vault, manifest_sha)
        self.assertEqual(['case-e'], plan['selectedAssignmentIds'])
        self.assertEqual(2, plan['busy'])
        self.assertEqual(1, plan['availableCapacity'])
        self.assertEqual(1, plan['counts']['terminal_unscored_failure'])
        self.assertEqual(1, plan['counts']['checkpointed_requires_validation'])
        self.assertEqual(1, plan['counts']['captured_pending_validation'])
        self.assertEqual(['case-e', 'case-d'], plan_queue(vault, manifest_sha, slots=5, limit=2)['selectedAssignmentIds'])
        self.assertEqual([], plan_queue(vault, manifest_sha, slots=2)['selectedAssignmentIds'])
        self.assertEqual([], plan_queue(vault, manifest_sha, limit=0)['selectedAssignmentIds'])
        self.assertEqual(before, fake.values)

    def test_queue_preparation_uses_independent_bounded_futures_without_retries(self):
        from unittest.mock import patch
        from serverless.cloud_benchmark.review_agent_packet import prepare_queue
        order = ['case-z', 'case-a', 'case-m', 'case-b']
        fake, vault, manifest_sha, packet = self.freeze(subagent=True, assignment_ids=order)
        import threading
        started_together = threading.Barrier(3)
        seen = []
        def prepare_one(vault, name, manifest_sha, scratch):
            seen.append(name)
            started_together.wait(timeout=5)
            if name == 'case-a':
                raise RuntimeError('Synthetic preparation error')
            return {'assignmentId': name, 'launchAuthorized': False}
        before = dict(fake.values)
        with patch('serverless.cloud_benchmark.review_agent_packet.export_packet', side_effect=prepare_one):
            plan = prepare_queue(vault, manifest_sha, slots=3, limit=3)
        self.assertEqual(order[:3], [item['assignmentId'] for item in plan['preparations']])
        self.assertCountEqual(order[:3], seen)
        self.assertEqual('preparation_failed_no_retry', plan['preparations'][1]['status'])
        self.assertFalse(plan['launchAuthorized'])
        self.assertEqual(before, fake.values)

    def test_queue_rejects_bad_bounds_and_manifest_before_mutations(self):
        from serverless.cloud_benchmark.review_agent_packet import plan_queue
        fake, vault, manifest_sha, packet = self.freeze(subagent=True)
        before = dict(fake.values)
        for kwargs in ({'slots': 0}, {'slots': 65}, {'slots': True}, {'limit': -1}, {'limit': 65}):
            with self.assertRaises(ValueError):
                plan_queue(vault, manifest_sha, **kwargs)
        with self.assertRaisesRegex(ValueError, 'manifest'):
            plan_queue(vault, '0' * 64)
        self.assertEqual(before, fake.values)


    def test_reused_queue_planner_refreshes_only_keys_and_owner(self):
        from unittest.mock import patch
        from serverless.cloud_benchmark.review_agent_packet import QueuePlanner
        fake, vault, manifest_sha, packet = self.freeze(subagent=True, assignment_ids=['case-c', 'case-a', 'case-b'])
        planner = QueuePlanner(vault, manifest_sha)
        # Payloads are intentionally unreadable: advisory queue classification
        # must exclude marker keys without GETting historic receipts or captures.
        fake.values[BUCKET, vault.prefix + 'acquisitions/case-c/raw.json'] = b'not fetched'
        fake.values[BUCKET, vault.prefix + 'agent-dispatches/case-a/reservation.json'] = b'not fetched'
        with patch.object(vault, 'get', wraps=vault.get) as remote_read:
            first = planner.plan()
            fake.values[BUCKET, vault.prefix + 'checkpoints/case-c.json'] = b'not fetched'
            second = planner.plan()
        self.assertEqual(['case-b'], first['selectedAssignmentIds'])
        self.assertEqual(['case-b'], second['selectedAssignmentIds'])
        self.assertEqual(2, first['busy'])
        self.assertEqual(1, second['busy'])
        self.assertEqual([vault.prefix + 'owner.json'] * 2, [call.args[0] for call in remote_read.call_args_list])


if __name__ == '__main__':
    unittest.main()

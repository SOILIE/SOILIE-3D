"""Offline retry transitions and recovery; no actual judges or network calls."""
import json
from pathlib import Path
import unittest
from unittest.mock import patch

from serverless.cloud_benchmark import review_attempts as retry
from serverless.cloud_benchmark.review_r2 import BUCKET, Vault, sha, ingest
from serverless.cloud_benchmark.review_agent_packet import launcher_message
from serverless.tests import test_review_agent_packet as packet_fixtures
from serverless.tests import test_review_provider as provider_fixtures
from serverless.tests.test_research_r2 import MemoryR2
from serverless.cloud_benchmark.staged_pilot import digest


class RetryTests(unittest.TestCase):
    setUp = provider_fixtures.ReviewProviderTests.setUp
    protocol = provider_fixtures.ReviewProviderTests.protocol
    capture = provider_fixtures.ReviewProviderTests.capture
    freeze = packet_fixtures.AgentPacketTests.freeze
    subagent_capture = provider_fixtures.ReviewProviderTests.subagent_capture

    def reserve(self, vault, manifest, assignment='a', attempt=1):
        packet = retry.export_attempt(vault, assignment, manifest, attempt, self.root / 'broker')
        begun = retry.begin_attempt(vault, assignment, manifest, attempt,
                                    packet['packetPath'], packet['packetSha256'])
        return packet, begun

    def test_unresolved_never_retries_terminal_retries_and_history_is_immutable(self):
        fake, vault, manifest, _ = self.freeze(subagent=True)
        packet, first = self.reserve(vault, manifest)
        self.assertTrue(first['launchAuthorized'])
        with self.assertRaisesRegex(ValueError, 'Unresolved'):
            retry.next_attempt(vault, 'a', manifest)
        before = dict(fake.values)
        duplicate = retry.begin_attempt(vault, 'a', manifest, 1, packet['packetPath'], packet['packetSha256'])
        self.assertFalse(duplicate['launchAuthorized'])
        self.assertEqual(before, fake.values)
        retry.fail_attempt(vault, 'a', 1, 'no_authorized_exact_packet_read', b'original unusable final')
        original = dict(fake.values)
        packet2, second = self.reserve(vault, manifest, attempt=2)
        self.assertTrue(second['launchAuthorized'])
        self.assertNotEqual(packet['packetPath'], packet2['packetPath'])
        self.assertEqual(Path(packet['packetPath']).read_bytes(), Path(packet2['packetPath']).read_bytes())
        self.assertIn('/attempts/a/2/agent-deliveries/', packet2['archiveKey'])
        self.assertNotEqual(first['reservation']['taskName'], second['reservation']['taskName'])
        retry.fail_attempt(vault, 'a', 2, 'invalid answer schema', b'{partial')
        self.assertEqual(3, retry.next_attempt(vault, 'a', manifest))
        for key, raw in original.items():
            self.assertEqual(raw, fake.values[key])
        with self.assertRaisesRegex(ValueError, 'Immutable'):
            retry.fail_attempt(vault, 'a', 2, 'changed failure', b'changed')
        retry.evict_attempt(vault, 'a', 2, packet2['packetPath'], packet2['archiveKey'], packet2['packetSha256'])
        self.assertFalse(Path(packet2['packetPath']).exists())
        for attempt in range(3, 7):
            self.reserve(vault, manifest, attempt=attempt)
            retry.fail_attempt(vault, 'a', attempt, 'still unusable', b'unchanged unusable text')
        self.assertEqual(7, retry.next_attempt(vault, 'a', manifest))

    def test_queue_prioritizes_failed_predecessors_and_counts_inflight_attempt_once(self):
        fake, vault, manifest, _ = self.freeze(subagent=True, assignment_ids=['new', 'failed', 'busy'])
        planner = retry.AttemptQueuePlanner(vault, manifest)
        for name in ('failed', 'busy'):
            self.reserve(vault, manifest, name)
        retry.fail_attempt(vault, 'failed', 1, 'unusable', b'bad')
        with patch.object(vault, 'get', wraps=vault.get) as reads:
            plan = planner.plan(slots=3)
        self.assertEqual([vault.prefix + 'owner.json'], [call.args[0] for call in reads.call_args_list])
        self.assertEqual([{'assignmentId': 'failed', 'attempt': 2}, {'assignmentId': 'new', 'attempt': 1}],
                         plan['selectedAttempts'])
        self.assertEqual(1, plan['busy'])
        self.reserve(vault, manifest, 'failed', 2)
        self.assertEqual(2, planner.plan()['busy'])
        self.assertEqual([{'assignmentId': 'new', 'attempt': 1}], planner.plan()['selectedAttempts'])

    def test_orphan_capture_blocks_and_a_checkpoint_prevents_every_future_attempt(self):
        fake, vault, manifest, _ = self.freeze(subagent=True)
        fake.values[BUCKET, vault.prefix + 'acquisitions/a/raw.json'] = b'unresolved'
        with self.assertRaisesRegex(ValueError, 'capture'):
            retry.next_attempt(vault, 'a', manifest)
        self.assertEqual(1, retry.plan_attempt_queue(vault, manifest)['busy'])
        fake.values[BUCKET, vault.prefix + 'checkpoints/a.json'] = b'canonical accepted marker'
        with self.assertRaisesRegex(ValueError, 'checkpoint'):
            retry.next_attempt(vault, 'a', manifest)
        with self.assertRaisesRegex(ValueError, 'checkpoint'):
            retry.fail_attempt(vault, 'a', 2, 'cannot invalidate accepted answer')
        self.assertEqual([], retry.plan_attempt_queue(vault, manifest)['selectedAttempts'])

    def test_original_checkpoint_recovery_still_detects_conflicting_acquisitions(self):
        fake, vault, manifest, _ = self.freeze(subagent=True)
        case_root = self.root / 'original-conflict'
        source = case_root / 'execution/a/raw-response.txt'
        source.parent.mkdir(parents=True)
        source.write_bytes(b'original acquired bytes')
        vault.capture(case_root, 'a', source)
        source.write_bytes(b'different checkpoint bytes')
        vault.checkpoint(case_root, 'a', b'original checkpoint response')
        with self.assertRaisesRegex(ValueError, 'Conflicting review checkpoints'):
            vault.restore(self.root / 'conflict-restore')
        with self.assertRaisesRegex(ValueError, 'Conflicting review checkpoints'):
            vault.open_assignment(self.root / 'conflict-open', 'a', manifest)

    def test_successful_retry_restores_normally_without_merging_failed_capture(self):
        protocol, _, _, packet_index, _, answer = self.subagent_capture()
        protocol.update(stage='full_counterbalanced', fullCampaignAuthorized=True)
        for name, value in (('protocol.json', protocol), ('protocol-sha256.json', {'sha256': digest(protocol)}),
                            ('diagram-audit.json', {'passed': True, 'protocolSha256': digest(protocol)}),
                            ('preflight.json', {'passed': True, 'protocolSha256': digest(protocol),
                                               'packetIndexSha256': digest({'a': packet_index})})):
            (self.root / name).write_bytes(json.dumps(value).encode())
        evidence = json.loads((self.root / 'execution/a/runtime-evidence.json').read_bytes())
        raw = (self.root / 'execution/a/raw-response.txt').read_bytes()
        for name in ('raw-response.txt', 'runtime-evidence.json', 'launcher-message.txt'):
            (self.root / 'execution/a' / name).unlink()
        fake = MemoryR2()
        vault = Vault(fake, digest(protocol), 'owner-123')
        vault.seal(self.root)
        manifest = sha(vault.get(vault.prefix + 'sealed.json'))
        self.reserve(vault, manifest)
        failed_root = self.root / 'failed-capture'
        failed_path = failed_root / 'execution/a/raw-response.txt'
        failed_path.parent.mkdir(parents=True)
        failed_path.write_bytes(b'first unusable capture bytes')
        vault.capture(failed_root, 'a', failed_path)
        retry.fail_attempt(vault, 'a', 1, 'invalid schema', failed_path.read_bytes())
        historical = dict(fake.values)
        packet, started = self.reserve(vault, manifest, attempt=2)
        task = started['reservation']['taskName']
        launch = launcher_message(packet['packetPath'], packet['packetSha256']).encode()
        evidence.update(taskId=task, agentPath='/root/' + task)
        evidence['spawn']['messageSha256'] = sha(launch)
        evidence['attachment']['packetSha256'] = packet['packetSha256']
        captures = self.root / 'extractor'
        captures.mkdir()
        for name, value in (('raw-response.txt', raw), ('runtime-evidence.json', json.dumps(evidence).encode()),
                            ('launcher-message.txt', launch)):
            (captures / name).write_bytes(value)
        accepted_root = self.root / 'accepted'
        result = retry.finalize_attempt(vault, accepted_root, 'a', manifest, captures,
                                        packet['packetPath'], packet['packetSha256'], 2)
        self.assertTrue(result['validatedCheckpoint'])
        accepted = json.loads((accepted_root / 'responses/a.json').read_bytes())
        self.assertEqual(2, accepted['receipt']['attempt'])
        for key, value in historical.items():
            self.assertEqual(value, fake.values[key])
        restored = self.root / 'canonical-restore'
        vault.restore(restored)
        self.assertEqual(raw, (restored / 'execution/a/raw-response.txt').read_bytes())
        from serverless.cloud_benchmark.full_review import results
        self.assertEqual(1, results(restored)['responses'])
        opened = self.root / 'canonical-open'
        self.assertEqual('checkpoint_restored_requires_validation', vault.open_assignment(opened, 'a', manifest)['status'])
        ingest(opened, 'a', answer, accepted['receipt'], vault=vault)
        self.assertTrue(vault.discard_assignment(opened, 'a', manifest)['remoteCheckpointPreserved'])
        with self.assertRaisesRegex(ValueError, 'checkpoint'):
            retry.next_attempt(vault, 'a', manifest)

    def test_watcher_counts_attempts_separately_from_saved_assignments(self):
        from serverless.tests.test_watch_review import fixture, ReadOnlyR2
        from serverless.cloud_benchmark.watch_review import read_snapshot, frame
        _, index = fixture()
        fake = ReadOnlyR2()
        vault = Vault(fake, 'a' * 64, 'owner-123')
        assignment = next(iter(index.rows))
        for suffix in (f'agent-dispatches/{assignment}/reservation.json',
                       f'agent-dispatches/{assignment}/terminal.json',
                       f'attempts/{assignment}/2/agent-dispatches/reservation.json',
                       f'attempts/{assignment}/2/acquisitions/' + 'a' * 64 + '.json'):
            fake.markers[vault.prefix + suffix] = None
        snapshot = read_snapshot(vault, index)
        self.assertEqual({assignment}, snapshot.pending)
        self.assertEqual({assignment}, snapshot.retrying)
        self.assertEqual(2, len(snapshot.attempt_reservations))
        self.assertEqual(1, len(snapshot.attempt_failures))
        self.assertEqual(0, snapshot.unexpected)
        self.assertEqual([], fake.gets)
        self.assertEqual(4, len(fake.listings))
        fake.markers[vault.prefix + f'checkpoints/{assignment}.json'] = None
        accepted = read_snapshot(vault, index)
        self.assertEqual({assignment}, accepted.checkpoints)
        self.assertFalse(accepted.pending)
        self.assertFalse(accepted.retrying)
        self.assertEqual(0, accepted.unexpected)
        self.assertIn('Attempts reserved 2 | unusable 1 | retrying 0', '\n'.join(frame(index, accepted, 110, 30)))


if __name__ == '__main__':
    unittest.main()

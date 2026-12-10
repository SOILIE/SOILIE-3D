import copy
from contextlib import contextmanager, nullcontext
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from serverless.cloud_benchmark import render_publication as publication
from serverless.cloud_benchmark import supplement_publication_renders as supplement
from serverless.cloud_benchmark import run_publication_renders as campaign
from serverless.cloud_benchmark import publication_render_progress as progress
from serverless.tests.test_render_publication import MemoryR2


def fixture():
    scenes = [{'id': sid, 'model': 'soilie' if sid in ('a', 'b', 'c') else 'layoutgpt',
               'roomType': 'bedroom'} for sid in ('a', 'b', 'c', 'x', 'y', 'z')]
    by_id = {row['id']: row for row in scenes}
    rooms = [{'sceneId': sid, 'sceneSha256': publication.scene_digest(by_id[sid]),
              'roomType': 'bedroom', 'platform': 'local', 'segment': 'local',
              'native': {'retained': sid}, 'timing': {'generationSeconds': 7},
              'public': {'roomId': sid, 'json': publication.PREFIX + 'soilie/plan/' + sid + '/scene.json'}}
             for sid in ('a', 'b', 'c')]
    pairs = [{'pairId': 'set-a:' + str(i), 'soilieScene': sid, 'baselineScene': bid,
              'baseline': 'layoutgpt', 'roomType': 'bedroom'}
             for i, (sid, bid) in enumerate((('a', 'x'), ('b', 'y'), ('a', 'z')))]
    original = publication.Selection({}, {row['sceneId']: row for row in rooms[:2]},
        {'a': [pairs[0], pairs[2]], 'b': [pairs[1]]}, 'old-selection')
    slots = [{'oldPairId': old['pairId'], 'soilieScene': sid, 'baselineScene': old['baselineScene'],
              'newPairId': 'set-a:' + publication.sha(publication.encoded([by_id[sid], by_id[old['baselineScene']]]))[:20]}
             for old, sid in zip(pairs, ('a', 'b', 'c'))]
    return original, rooms, slots, {'scenes': scenes}


class SupplementalPublicationTests(unittest.TestCase):
    def test_corrected_mapping_preserves_generation_and_reuses_original_geometry(self):
        old, rooms, slots, scenes = fixture()
        current = supplement.derive(old, rooms, slots, scenes)
        self.assertEqual(set(current.rooms) - set(old.rooms), {'c'})
        self.assertEqual(sum(map(len, current.pairs.values())), 3)
        for sid in old.rooms:
            self.assertEqual(current.rooms[sid]['native'], old.rooms[sid]['native'])
            self.assertEqual(current.rooms[sid]['timing'], old.rooms[sid]['timing'])
        plan = supplement.binding(old, current)
        self.assertFalse(plan['renderCompletionClaimed'])
        self.assertEqual({row['sceneId']: row['receiptSelectionSha256'] for row in plan['rooms']},
                         {'a': old.digest, 'b': old.digest, 'c': current.digest})

    def test_bad_pair_identity_geometry_and_membership_are_rejected(self):
        old, rooms, slots, scenes = fixture()
        broken = copy.deepcopy(slots)
        broken[0]['newPairId'] = 'unrelated'
        with self.assertRaisesRegex(ValueError, 'geometry'):
            supplement.derive(old, rooms, broken, scenes)
        altered = copy.deepcopy(rooms)
        altered[2]['sceneSha256'] = '0' * 64
        with self.assertRaisesRegex(ValueError, 'geometry'):
            supplement.derive(old, altered, slots, scenes)
        with self.assertRaisesRegex(ValueError, 'membership'):
            supplement.derive(old, rooms, slots[:-1], scenes)

    def test_plan_is_immutable_and_never_claims_completed_renders(self):
        old, rooms, slots, scenes = fixture()
        current = supplement.derive(old, rooms, slots, scenes)
        client = MemoryR2()
        supplement.publish_plan(client, old, current)
        before = copy.deepcopy(client.objects)
        supplement.publish_plan(client, old, current)
        self.assertEqual(client.objects, before)
        self.assertFalse(json.loads(client.objects[(publication.WORK, supplement.PREFIX + 'binding.json')])['renderCompletionClaimed'])
        self.assertFalse(any('verified-linkage' in key for _, key in client.objects))

    def test_missing_render_cannot_produce_final_coverage(self):
        old, rooms, slots, scenes = fixture()
        current = supplement.derive(old, rooms, slots, scenes)
        client = MemoryR2()
        with patch.object(publication, 'completed_receipt', return_value=None):
            with self.assertRaisesRegex(ValueError, 'incomplete'):
                supplement.publish_linkage(client, old, current)
        self.assertEqual(client.objects, {})

    def test_final_links_original_receipts_without_rewriting_them(self):
        old, rooms, slots, scenes = fixture()
        current = supplement.derive(old, rooms, slots, scenes)
        client = MemoryR2()
        calls = []
        def checked(_client, selection, sid, *, repair_catalog=False):
            self.assertTrue(repair_catalog)
            calls.append((sid, selection.digest))
            raw = publication.encoded({'sceneSha256': current.rooms[sid]['sceneSha256']})
            key = 'originals/' + sid + '/' + publication.sha(raw) + '.json'
            client.objects[(publication.WORK, key)] = raw
            return {'receiptKey': key, 'files': [{'key': sid + '.png', 'sha256': sid}]}
        with patch.object(publication, 'completed_receipt', side_effect=checked):
            result = supplement.publish_linkage(client, old, current)
        self.assertEqual(calls, [('a', old.digest), ('b', old.digest), ('c', current.digest)])
        self.assertEqual((result['verifiedRooms'], result['verifiedPairs']), (3, 3))
        self.assertEqual(len([key for _, key in client.objects if key.startswith('originals/')]), 3)

    def test_local_binding_preserves_the_canonical_remote_hash(self):
        old, rooms, slots, scenes = fixture()
        current = supplement.derive(old, rooms, slots, scenes)
        with tempfile.TemporaryDirectory(dir=campaign.ROOT / '.codex') as folder:
            state = Path(folder)
            supplement.save_binding(state, old, current)
            supplement.save_binding(state, old, current)
            self.assertEqual((state / 'binding.json').read_bytes(),
                             publication.encoded(supplement.binding(old, current)))
            self.assertEqual(list(state.glob('*.pending')), [])

    def test_republishing_plan_preserves_live_supervisor_status(self):
        old, rooms, slots, scenes = fixture()
        current = supplement.derive(old, rooms, slots, scenes)
        with tempfile.TemporaryDirectory(dir=campaign.ROOT / '.codex') as folder:
            state = Path(folder)
            before = b'{"phase":"waiting for original campaign","pid":123}'
            (state / 'supervisor.json').write_bytes(before)
            with patch('sys.argv', ['supplement', '--publish-plan', '--state', str(state)]), \
                    patch.object(supplement, 'r2_client'), patch.object(supplement, 'load', return_value=(old, current)), \
                    patch.object(supplement, 'publish_plan', return_value={}), \
                    patch.object(supplement, 'notice') as notice, patch('builtins.print'):
                self.assertEqual(supplement.main(), 0)
            notice.assert_not_called()
            self.assertEqual((state / 'supervisor.json').read_bytes(), before)

    def test_inventory_does_not_accept_foreign_selection_or_forged_receipt(self):
        old, *_ = fixture()
        client = MemoryR2()
        row = {'selectionSha256': old.digest, 'sceneId': 'a', 'sceneSha256': old.rooms['a']['sceneSha256']}
        raw = publication.encoded(row)
        key = publication.PREFIX + 'render-verification/a/' + publication.sha(raw) + '.json'
        client.objects[(publication.WORK, key)] = raw
        self.assertEqual(supplement.inventory(client, old), {'a': key})
        row['sceneSha256'] = 'wrong'
        client.objects[(publication.WORK, key)] = publication.encoded(row)
        with self.assertRaisesRegex(ValueError, 'identity'):
            supplement.inventory(client, old)

    def test_scoped_runner_cannot_touch_other_completed_or_pending_rooms(self):
        old, rooms, slots, scenes = fixture()
        current = supplement.derive(old, rooms, slots, scenes)
        with tempfile.TemporaryDirectory(dir=campaign.ROOT / '.codex') as folder:
            state = Path(folder)
            config = state / 'config.json'
            config.write_text(json.dumps({'runtimes': {'local': {}}}))
            (state / 'staging').mkdir()
            (state / 'staging' / 'a').mkdir()
            with patch.object(campaign.os, 'name', 'posix'), patch.object(campaign, 'controller_lock') as lock, \
                    patch.object(campaign, 'r2_client'), patch.object(campaign, 'previously_published', return_value=['a', 'b']), \
                    patch.object(publication, 'completed_receipt') as completed:
                lock.return_value.__enter__.return_value = 99
                with self.assertRaisesRegex(ValueError, 'pending'):
                    campaign.run(state, config, 1, selection_loader=lambda _: current, room_ids=['c'])
                completed.assert_not_called()

    def test_supervisor_waits_without_rendering_and_passes_original_lock_to_extra(self):
        old, rooms, slots, scenes = fixture()
        current = supplement.derive(old, rooms, slots, scenes)
        attempts = []
        @contextmanager
        def original_lock(_):
            attempts.append(1)
            if len(attempts) == 1:
                raise RuntimeError('A publication render controller or its worker is already running')
            yield 73
        with tempfile.TemporaryDirectory(dir=campaign.ROOT / '.codex') as folder:
            state = Path(folder)
            with patch.object(campaign.os, 'name', 'posix'), \
                    patch.object(supplement, 'supervisor_lock', return_value=nullcontext()), \
                    patch.object(campaign, 'controller_lock', side_effect=original_lock), \
                    patch.object(supplement, 'r2_client'), patch.object(supplement, 'load', return_value=(old, current)), \
                    patch.object(supplement, 'publish_plan', return_value={}), \
                    patch.object(supplement, 'save_binding'), patch.object(supplement, 'notice'), \
                    patch.object(supplement, 'inventory', side_effect=[{'a': 'ref'}, {'a': 'ref', 'b': 'ref'}]), \
                    patch.object(supplement.time, 'sleep') as sleep, \
                    patch.object(campaign, 'run', return_value=0) as run, \
                    patch.object(supplement, 'publish_linkage', return_value={}):
                self.assertEqual(supplement.supervise(state, state / 'config.json', 1), 0)
            self.assertEqual(len(attempts), 3)
            self.assertEqual(sleep.call_count, 2)
            self.assertEqual(run.call_count, 1)
            self.assertEqual(run.call_args.kwargs['room_ids'], [supplement.EXTRA])
            self.assertEqual(run.call_args.kwargs['inherited_locks'], (73,))


class CorrectedProgressTests(unittest.TestCase):
    def test_unique_room_union_recomputes_current_pairs_and_extra_staging(self):
        with tempfile.TemporaryDirectory(dir=campaign.ROOT / '.codex') as folder:
            root = Path(folder)
            original = root / 'original'
            original.mkdir()
            state = root / progress.STATE.name
            state.mkdir()
            rows = []
            for kind, distinct in (('bedroom', 165), ('living_room', 221)):
                for i in range(distinct):
                    sid = f'{kind}-{i}'
                    pairs = [f'set-a:{sid}'] if i < 120 else []
                    if i >= distinct - 120:
                        pairs.append(f'set-b:{sid}')
                    rows.append({'sceneId': progress.EXTRA if sid == 'bedroom-164' else sid,
                                 'group': 'local/' + kind, 'pairIds': pairs})
            doc = {'protocolSha256': progress.PROTOCOL, 'sealedManifestSha256': progress.SEALED,
                   'originalSelectionSha256': 'old', 'selectionSha256': 'new',
                   'additionalRoomIds': [progress.EXTRA], 'rooms': rows}
            raw = publication.encoded(doc)
            (state / 'binding.json').write_bytes(raw)
            (state / 'supervisor.json').write_text(json.dumps({'phase': 'rendering additional room',
                'bindingSha256': publication.sha(raw)}))
            (state / 'status.json').write_text(json.dumps({'selectionSha256': 'new',
                'completed': [progress.EXTRA], 'active': progress.EXTRA, 'phase': 'rendering',
                'failed': {}, 'updatedAt': 'fresh'}))
            status = {'selectionSha256': 'old', 'completed': ['bedroom-60', 'bedroom-60'], 'coveredPairs': 999,
                      'phase': 'complete', 'active': None}
            with patch.object(progress, 'ORIGINAL', original):
                result = progress.corrected_progress(original / 'status.json', status)
                self.assertEqual((result['rooms'], result['pairs'], result['coveredPairs']), (386, 480, 3))
                self.assertEqual(len(result['completed']), 2)
                self.assertEqual(result['pairConditions'], {
                    'LayoutGPT bedroom': {'done': 1, 'total': 120},
                    'LayoutGPT living room': {'done': 0, 'total': 120},
                    'Infinigen bedroom': {'done': 2, 'total': 120},
                    'Infinigen living room': {'done': 0, 'total': 120}})
                self.assertEqual(result['stagingRoot'], str(state / 'staging'))
                self.assertEqual(result['phase'], 'rendering')
                self.assertEqual(result['updatedAt'], 'fresh')
                self.assertIs(progress.corrected_progress(root / 'unrelated.json', status), status)
                (state / 'binding.json').write_bytes(raw + b' ')
                with self.assertRaisesRegex(ValueError, 'binding'):
                    progress.corrected_progress(original / 'status.json', status)


if __name__ == '__main__':
    unittest.main()

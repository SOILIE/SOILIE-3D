"""Synthetic read-only gallery checks; no network, local archives or judges."""
from concurrent.futures import ThreadPoolExecutor
import copy
import json
import unittest
from unittest.mock import patch

from serverless.cloud_benchmark.review_gallery_data import Gallery
from serverless.cloud_benchmark.review_r2 import BUCKET, sha
from serverless.cloud_benchmark.staged_pilot import digest, delivery_prompt
from serverless.cloud_benchmark.review_provider import compose_chatgpt_message
from serverless.cloud_benchmark.watch_review import PROFILES


def packed(value):
    return json.dumps(value, sort_keys=True).encode()


class ReadOnlyVault:
    owner = 'gallery-test-owner'

    def __init__(self, prefix, objects):
        self.prefix, self.objects, self.reads = prefix, objects, []

    def check_owner(self):
        if json.loads(self.get(self.prefix + 'owner.json')) != {'owner': self.owner}:
            raise ValueError('Owner differs')

    def get(self, key):
        self.reads.append(key)
        return self.objects[key]


class GalleryTests(unittest.TestCase):
    def setUp(self):
        self.artifacts, rows, packets = {}, [], {}
        reviewers = [{'reviewerId': profile, 'reviewPrompt': profile + '\nexact prompt',
                      'systemPrompt': 'exact rubric'} for profile in PROFILES]
        for room in ('z-room', 'a-room'):
            panel_shas = []
            for side in range(2):
                raw = b'\x89PNG\r\n\x1a\n' + (room + str(side)).encode()
                panel_shas.append(sha(raw))
                self.artifacts['panels/' + sha(raw) + '.png'] = raw
                self.artifacts[f'packets/{room}-{side}.png'] = raw + b'packet'
            for number, profile in enumerate(PROFILES):
                for side in range(2):
                    # Deliberately make presentation 1 mean opposite sides for
                    # alternating dimensions; side matching must use panels.
                    rows.append({'assignmentId': f'{room}-{profile}-{side}', 'pairId': room,
                                 'baseline': 'layoutgpt', 'roomType': 'bedroom',
                                 'profile': profile, 'presentation': (side ^ (number % 2)) + 1,
                                 'pairedWith': f'{room}-{profile}-{1-side}', 'reviewerId': profile})
                    path = f'packets/{room}-{side}.png'
                    packets[rows[-1]['assignmentId']] = {
                        'file': path, 'imageSha256': sha(self.artifacts[path]),
                        'leftPanel': 'panels/' + panel_shas[side] + '.png',
                        'rightPanel': 'panels/' + panel_shas[1-side] + '.png',
                        'leftPanelSha256': panel_shas[side], 'rightPanelSha256': panel_shas[1-side]}
        self.protocol = {'assignments': rows, 'reviewers': reviewers, 'outputSchema': {'exact': 'schema'},
                         'stage': 'full_counterbalanced', 'fullCampaignAuthorized': True,
                         'retainedRoomFunctionSha256': digest({})}
        protocol_sha = digest(self.protocol)
        self.prefix = 'reviews/' + protocol_sha + '/'
        self.watch = {'schemaVersion': 1, 'kind': 'soilie-review-watch-index',
                      'protocolSha256': protocol_sha, 'pairCount': 2, 'assignmentCount': 20,
                      'assignments': copy.deepcopy(rows)}
        self.packets = packets
        for name, value in [('protocol.json', self.protocol), ('protocol-sha256.json', {'sha256': protocol_sha}),
                            ('private/retained-room-function.json', {}), ('packets/index.json', packets),
                            ('diagram-audit.json', {'passed': True, 'protocolSha256': protocol_sha}),
                            ('preflight.json', {'passed': True, 'protocolSha256': protocol_sha,
                                                'packetIndexSha256': digest(packets)})]:
            self.artifacts[name] = packed(value)
        self.receipt = {'bucket': BUCKET, 'prefix': self.prefix, 'owner': ReadOnlyVault.owner,
                        'protocolSha256': protocol_sha, 'verifiedPairs': 2, 'assignments': 20}
        self.freeze()

    def freeze(self):
        objects = {self.prefix + 'artifacts/' + name: raw for name, raw in self.artifacts.items()}
        seal = packed({'owner': ReadOnlyVault.owner, 'files': [
            {'path': name, 'bytes': len(raw), 'sha256': sha(raw)} for name, raw in self.artifacts.items()]})
        objects[self.prefix + 'sealed.json'] = seal
        objects[self.prefix + 'owner.json'] = packed({'owner': ReadOnlyVault.owner})
        raw = packed(self.watch)
        objects[self.prefix + 'watch-index.json'] = raw
        self.receipt['sealedManifestSha256'] = sha(seal)
        self.receipt['watchIndex'] = {'key': self.prefix + 'watch-index.json', 'bytes': len(raw), 'sha256': sha(raw)}
        self.vault = ReadOnlyVault(self.prefix, objects)

    def test_metadata_stable_neutral_ids_and_lazy_exact_opposite_images(self):
        before = dict(self.vault.objects)
        gallery = Gallery(self.vault, self.receipt)
        self.assertEqual([sha(b'a-room'), sha(b'z-room')], [row['id'] for row in gallery.pairs])
        self.assertEqual({'id', 'baseline', 'roomType'}, set(gallery.pairs[0]))
        self.assertFalse(any(key.endswith('.png') or key.endswith('/protocol.json') for key in self.vault.reads))
        pair = gallery.pairs[0]['id']
        for side in (0, 1):
            self.assertEqual(self.artifacts[f'packets/a-room-{side}.png'], gallery.image(pair, side))
        self.assertEqual(before, self.vault.objects)

    def test_message_preserves_composer_and_matches_orientation_across_profiles(self):
        gallery = Gallery(self.vault, self.receipt)
        pair = gallery.pairs[0]['id']
        with patch('serverless.cloud_benchmark.review_gallery_data.validate_protocol_execution') as validate:
            for side in (0, 1):
                for profile in PROFILES:
                    row = next(row for row in self.protocol['assignments']
                               if row['assignmentId'] == f'a-room-{profile}-{side}')
                    reviewer = next(row for row in self.protocol['reviewers'] if row['reviewerId'] == profile)
                    expected = compose_chatgpt_message(self.protocol, reviewer, delivery_prompt(self.protocol, row))
                    self.assertEqual(expected, gallery.message(pair, side, profile))
            validate.assert_called_once_with(self.protocol)
        self.assertEqual(1, self.vault.reads.count(self.prefix + 'artifacts/protocol.json'))

    def test_concurrent_images_share_bounded_cache(self):
        gallery = Gallery(self.vault, self.receipt)
        pair = gallery.pairs[0]['id']
        with ThreadPoolExecutor(max_workers=8) as pool:
            values = list(pool.map(lambda _: gallery.image(pair, 0), range(20)))
        self.assertTrue(all(value == values[0] for value in values))
        key = self.prefix + 'artifacts/packets/a-room-0.png'
        self.assertEqual(1, self.vault.reads.count(key))
        gallery.CACHE_BYTES = len(values[0])
        gallery.image(pair, 1)
        self.assertLessEqual(gallery._cache_bytes, gallery.CACHE_BYTES)
        gallery.image(pair, 0)
        self.assertEqual(2, self.vault.reads.count(key))

    def test_side_labels_follow_sealed_assignment_and_reject_a_single_wrong_side(self):
        gallery = Gallery(self.vault, self.receipt)
        rows = {r['assignmentId']: copy.deepcopy(r) for r in self.protocol['assignments']}
        provenance = {}
        for pair, (assignments, _) in gallery._rooms.items():
            left_soilie = pair == sha(b'a-room')
            for (order, _), key in assignments.items():
                row = rows[key]
                names = ['soilie', 'layoutgpt'] if left_soilie != bool(order) else ['layoutgpt', 'soilie']
                for side, name in zip(('left', 'right'), names):
                    row[side + 'Condition'] = name
                    row[side + 'Source'] = pair + name
                    role = 'soilie' if name == 'soilie' else 'baseline'
                    provenance[row['pairId'] + ':' + role] = {'image': pair + name}
        gallery._protocol = ({'sceneProvenance': provenance}, rows, {})
        self.assertEqual(gallery.side_labels(), {sha(b'a-room'): ['soilie', 'layoutgpt'],
                                                  sha(b'z-room'): ['layoutgpt', 'soilie']})
        rows['a-room-access-1']['leftCondition'] = 'soilie'
        with self.assertRaisesRegex(ValueError, 'labels disagree'):
            gallery.side_labels()

    def test_bad_selectors_do_not_fetch(self):
        gallery = Gallery(self.vault, self.receipt)
        before = list(self.vault.reads)
        for order in (-1, 2, True, '0', None):
            with self.assertRaises(ValueError):
                gallery.image(gallery.pairs[0]['id'], order)
        with self.assertRaises(KeyError):
            gallery.image('../unknown', 0)
        with self.assertRaises(ValueError):
            gallery.message(gallery.pairs[0]['id'], 0, 'unknown')
        self.assertEqual(before, self.vault.reads)

    def test_corrupt_remote_inputs_fail_closed(self):
        for suffix in ('sealed.json', 'watch-index.json', 'artifacts/packets/index.json'):
            with self.subTest(suffix=suffix):
                self.freeze()
                self.vault.objects[self.prefix + suffix] += b' '
                with self.assertRaises(ValueError):
                    Gallery(self.vault, self.receipt)
        self.freeze()
        gallery = Gallery(self.vault, self.receipt)
        self.vault.objects[self.prefix + 'artifacts/packets/a-room-0.png'] += b'corrupt'
        with self.assertRaises(ValueError):
            gallery.image(gallery.pairs[0]['id'], 0)
        self.vault.objects[self.prefix + 'artifacts/protocol.json'] += b'corrupt'
        with self.assertRaises(ValueError):
            gallery.message(gallery.pairs[0]['id'], 0, 'access')

    def test_panel_binding_and_duplicate_orientation_fail_closed(self):
        for change in ('unsealed', 'same-orientation'):
            with self.subTest(change=change):
                packets = copy.deepcopy(self.packets)
                if change == 'unsealed':
                    packets['a-room-access-0']['leftPanel'] = '../unsealed.png'
                else:
                    packets['a-room-access-1'] = packets['a-room-access-0']
                self.artifacts['packets/index.json'] = packed(packets)
                self.freeze()
                with self.assertRaises(ValueError):
                    Gallery(self.vault, self.receipt)


if __name__ == '__main__':
    unittest.main()

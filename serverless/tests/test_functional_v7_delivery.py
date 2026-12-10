"""Synthetic construction and exact delivery checks; no judges or cloud calls."""
from collections import Counter
from copy import deepcopy
from itertools import combinations
import json
from pathlib import Path
import tempfile
import unittest

from serverless.cloud_benchmark.full_review import prepare
from serverless.cloud_benchmark.review_agent_packet import launcher_message, reconstruct
from serverless.cloud_benchmark.review_gallery_data import Gallery
from serverless.cloud_benchmark.review_provider import compose_review_message, select_review_config
from serverless.cloud_benchmark.review_r2 import BUCKET, Vault, sha
from serverless.cloud_benchmark.run_staged_pilot import command
from serverless.cloud_benchmark.staged_pilot import (SCHEMA, STRATA, SYSTEM, delivery_prompt, digest,
                                                   load_frozen, validate_answer, write_new)
from serverless.study import functional_rubric_v6 as v6, functional_rubric_v7 as v7, functional_rubric_v8 as v8
from serverless.study import structured_rubric as v2
from serverless.tests.test_research_r2 import MemoryR2
from serverless.tests.test_structured_pilot import scene


class FunctionalV7DeliveryTests(unittest.TestCase):
    def setUp(self):
        scratch = Path(__file__).parents[2] / '.codex/tests'
        scratch.mkdir(parents=True, exist_ok=True)
        self.temp = tempfile.TemporaryDirectory(dir=scratch)
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.source = self.root / 'source'
        first = {**scene(), 'units': 'm'}
        rooms = [first, deepcopy(first)]
        rooms[1]['id'] += '-other'
        for corner in rooms[1]['objects'][0]['corners']:
            corner[0] += .1
        write_new(self.source / 'preflight.json', {'passed': True})
        write_new(self.source / 'source-scenes.json', {'scenes': rooms})
        for name, baseline in (('set-a', 'layoutgpt'), ('set-b', 'infinigen_controlled')):
            cases = [{'id': kind, 'title': kind, 'balanceStratum': kind, 'comparisonCondition': baseline}
                     for kind in ('bedroom', 'living_room')]
            provenance = [{'caseId': c['id'], 'soilieScene': rooms[0]['id'], 'baselineScene': rooms[1]['id'],
                           'soilieDigest': digest(rooms[0]), 'baselineDigest': digest(rooms[1])} for c in cases]
            write_new(self.source / name / 'protocol.json', {'cases': cases, 'stimulusEvidence': provenance})

    def prepare(self, name, version=v7.VERSION, provider=None):
        root = self.root / name
        config = select_review_config(provider, 'GPT-6.2 Astra', 'max') if provider else None
        prepare(self.source, root, expected_counts=dict.fromkeys(STRATA, 1),
                rubric_version=version, review_config=config)
        return root, load_frozen(root)

    def assert_order(self, message, profile):
        # Compare actual text, not a hash that could hide an early role label.
        self.assertEqual(1, message.count(v7.OVERVIEW))
        overview = message.index(v7.OVERVIEW)
        assigned = message.index('Your assignment')
        self.assertLess(overview + len(v7.OVERVIEW), assigned)
        self.assertIn(v7.DIMENSION_GUIDE[profile][0], message[assigned:])
        prefix = message[:overview]
        for key, (label, _) in v7.DIMENSION_GUIDE.items():
            self.assertNotIn(label.lower(), prefix.lower())
            self.assertNotIn(key, prefix)

    def test_v7_changes_instructions_without_changing_frozen_room_artifacts(self):
        old_root, old = self.prepare('v6', v6.VERSION)
        root, current = self.prepare('v7')
        self.assertEqual(v7.VERSION, current['rubricVersion'])
        for field in ('sourceImages', 'sceneProvenance', 'annotationVersion', 'views', 'obliqueCamera',
                      'referenceCatalog', 'referenceCatalogSha256', 'fullPairIds', 'fullPairSetSha256',
                      'stimulusVersion', 'seed', 'expectedMainJudgements', 'aggregation', 'outputSchema'):
            self.assertEqual(old[field], current[field], field)
        for resource in current['sourceImages'].values():
            self.assertEqual((old_root / resource['file']).read_bytes(), (root / resource['file']).read_bytes())
        for before, after in zip(old['assignments'], current['assignments']):
            self.assertEqual({k: v for k, v in before.items() if k != 'deliveryPromptHash'},
                             {k: v for k, v in after.items() if k != 'deliveryPromptHash'})
            self.assertNotEqual(before['deliveryPromptHash'], after['deliveryPromptHash'])
        for reviewer in current['reviewers']:
            profile = reviewer['profile']
            self.assertEqual(v7.prompt(profile), reviewer['reviewPrompt'])
            self.assertEqual(digest(reviewer['reviewPrompt'].encode()), reviewer['promptHash'])
            self.assertEqual(digest(reviewer['systemPrompt'].encode()), reviewer['systemPromptHash'])
            self.assertEqual(v2.schema(SCHEMA), reviewer['responseSchema'])
            self.assertEqual(SYSTEM.replace('attached image only', 'attached image and supplied neutral case evidence only'),
                             reviewer['systemPrompt'])
        self.assertEqual(Counter({p: 2 for p in v7.PROFILES}), Counter(r['profile'] for r in current['reviewers']))

    def test_five_dimension_overview_and_current_metric_size_evidence(self):
        _, previous = self.prepare('previous-size-instructions')
        _, current = self.prepare('current-size-instructions', version=None)
        self.assertEqual(v8.VERSION, current['rubricVersion'])
        self.assertNotIn('referenceCatalogSha256', current)
        self.assertNotIn('referenceCatalog', current)
        for before, after in zip(previous['reviewers'], current['reviewers'], strict=True):
            profile = after['profile']
            self.assertEqual(v8.VERSION, after['rubricVersion'])
            self.assertEqual(before['reviewerId'], after['reviewerId'])
            prompt = after['reviewPrompt']
            self.assertEqual(v8.prompt(profile), prompt)
            self.assertTrue(prompt.startswith(v8.OVERVIEW))
            self.assertIn('2. Size —', v8.OVERVIEW)
            self.assertEqual(5, len(v8.DIMENSION_GUIDE))
            if profile == 'proportions':
                self.assertIn('Your assignment — Size\n', prompt)
                self.assertIn(
                    'Judge the severity of each size problem. If several unusual ratios trace back to one object, '
                    'count that underlying problem once.', prompt)
                for field in ('boxDimensionsM', 'boxVolumesM3', 'volumeRatios'):
                    self.assertIn(field, prompt)
            elif profile == 'relationships':
                self.assertIn('sitting at the foot of the bed', prompt)
                self.assertNotIn('serves the person near the bed head', prompt)
                self.assertIn(
                    'if a chair intended for a desk is too far away to work there, record that problem for the '
                    'chair–desk pair even if a second chair already serves the desk. The second chair is relevant '
                    'to whether the room supports working, a question for Room function.', prompt)
            elif profile == 'room_function':
                self.assertIn(
                    'A bed needs one complete accessible non-head edge, which can be the foot, though a side is preferable.',
                    prompt)
                self.assertIn(
                    'if one chair is too far from a desk but a second chair provides a usable working position there, '
                    'the room still supports desk work. If every working position is blocked, that activity is lost.',
                    prompt)
            elif profile == 'access':
                self.assertIn('its facing alone', prompt)
                self.assertNotIn('its heading alone', prompt)
        for before, after in zip(previous['assignments'], current['assignments'], strict=True):
            self.assertEqual(before['assignmentId'], after['assignmentId'])
            self.assertNotEqual(before['deliveryPromptHash'], after['deliveryPromptHash'])
            if after['profile'] in ('relationships', 'room_function'):
                self.assertEqual(before['evidence']['requiredObservations'],
                                 after['evidence']['requiredObservations'])
                for side in ('left', 'right'):
                    ids = [obj['id'] for obj in after['evidence'][side]['objects']]
                    observations = [row['objects'] for row in after['evidence']['requiredObservations']
                                    if row['side'] == side]
                    if after['profile'] == 'relationships':
                        self.assertCountEqual(observations, [list(pair) for pair in combinations(ids, 2)])
                    else:
                        self.assertCountEqual(observations, [[object_id] for object_id in ids])
            if after['profile'] == 'proportions':
                for side in ('left', 'right'):
                    evidence = after['evidence'][side]
                    self.assertEqual({'objects', 'boxVolumesM3', 'boxDimensionsM', 'volumeRatios'}, set(evidence))
                    checks = [obs['objects'] for obs in after['evidence']['requiredObservations'] if obs['side'] == side]
                    self.assertCountEqual(checks, [[obj['id']] for obj in evidence['objects']] +
                                          [pair['objects'] for pair in evidence['volumeRatios']])
                    for field in ('objects', 'volumeRatios'):
                        self.assertEqual(before['evidence'][side][field], evidence[field])
            else:
                self.assertEqual(before['evidence'], after['evidence'])
                self.assertEqual(before['evidenceSha256'], after['evidenceSha256'])

    def test_every_reviewer_delivery_gallery_and_neutral_packet_preserves_order(self):
        root, protocol = self.prepare('subagent', provider='codex-subagent')
        protocol_sha = digest(protocol)
        # Real source diagrams were constructed above. These tiny byte fixtures
        # stand in only for packet rasterization, which this test never invokes.
        panels = {}
        for url in protocol['sourceImages']:
            raw = b'\x89PNG\r\n\x1a\nsynthetic-' + url.encode()
            file = 'panels/' + sha(raw) + '.png'
            (root / file).parent.mkdir(parents=True, exist_ok=True)
            (root / file).write_bytes(raw)
            panels[url] = (file, sha(raw))
        packets = {}
        for row in protocol['assignments']:
            left, right = panels[row['leftSource']], panels[row['rightSource']]
            raw = b'\x89PNG\r\n\x1a\nsynthetic-pair-' + (left[1] + right[1]).encode()
            file = 'packets/' + sha(raw) + '.png'
            (root / file).parent.mkdir(parents=True, exist_ok=True)
            (root / file).write_bytes(raw)
            packets[row['assignmentId']] = {'file': file, 'imageSha256': sha(raw),
                'leftPanel': left[0], 'leftPanelSha256': left[1], 'rightPanel': right[0], 'rightPanelSha256': right[1]}
        write_new(root / 'packets/index.json', packets)
        write_new(root / 'preflight.json', {'passed': True, 'protocolSha256': protocol_sha,
                                          'packetIndexSha256': digest(packets)})
        write_new(root / 'diagram-audit.json', {'passed': True, 'protocolSha256': protocol_sha})
        fake = MemoryR2()
        vault = Vault(fake, protocol_sha, 'owner-123')
        vault.seal(root)
        manifest_sha = sha(vault.get(vault.prefix + 'sealed.json'))
        fields = ('assignmentId', 'pairId', 'profile', 'baseline', 'roomType', 'pairedWith', 'presentation', 'reviewerId')
        watch = {'schemaVersion': 1, 'kind': 'soilie-review-watch-index', 'protocolSha256': protocol_sha,
                 'pairCount': 4, 'assignmentCount': 40,
                 'assignments': [{k: row[k] for k in fields} for row in protocol['assignments']]}
        raw = json.dumps(watch).encode()
        vault.put(vault.prefix + 'watch-index.json', raw)
        gallery = Gallery(vault, {'bucket': BUCKET, 'owner': vault.owner, 'prefix': vault.prefix,
            'protocolSha256': protocol_sha, 'sealedManifestSha256': manifest_sha,
            'verifiedPairs': 4, 'assignments': 40,
            'watchIndex': {'key': vault.prefix + 'watch-index.json', 'bytes': len(raw), 'sha256': sha(raw)}})
        original_objects = dict(fake.values)
        for row in protocol['assignments']:
            reviewer = next(r for r in protocol['reviewers'] if r['reviewerId'] == row['reviewerId'])
            prompt = delivery_prompt(protocol, row)
            message = compose_review_message(protocol, reviewer, prompt)
            self.assert_order(message, row['profile'])
            self.assertEqual(digest(prompt.encode()), row['deliveryPromptHash'])
            self.assertEqual(message, gallery.reviewer_message(row['reviewerId'], sha(row['pairId'].encode())))
            delivered = reconstruct(vault, row['assignmentId'], manifest_sha)
            self.assertEqual(message, delivered.message)
            neutral = json.loads(delivered.neutral_bytes())
            self.assertEqual({'message', 'imagePngBase64', 'messageSha256', 'imageSha256'}, set(neutral))
            self.assert_order(neutral['message'], row['profile'])
            for field in ('reviewerId', 'profile', 'assignmentId', 'baseline'):
                self.assertNotIn(field, neutral)
        self.assertEqual(original_objects, fake.values)
        wrapper = launcher_message(str(root / '.codex/opaque/packet.json'), '0' * 64)
        for profile, (label, _) in v7.DIMENSION_GUIDE.items():
            self.assertNotIn(profile, wrapper)
            self.assertNotIn(label, wrapper)

    def test_cli_system_and_schema_are_role_neutral_and_v7_answers_are_validated(self):
        _, protocol = self.prepare('cli')
        self.assertEqual(v2.schema(SCHEMA), protocol['outputSchema'])
        for row in protocol['assignments']:
            reviewer = next(r for r in protocol['reviewers'] if r['reviewerId'] == row['reviewerId'])
            args = command('synthetic-codex', self.root / 'opaque', reviewer)
            self.assertNotIn(row['profile'], ' '.join(args))
            self.assert_order(reviewer['systemPrompt'] + '\n\n' + delivery_prompt(protocol, row), row['profile'])
            answer = {'judgement': 'tie', 'errorChoice': 'neither', 'confidence': 3, 'note': 'Synthetic only.',
                'observations': [{'side': side, 'objects': list(ids), 'severity': 'none', 'evidence': 'Synthetic only.'}
                                 for side, ids in v2.checklist_keys(row['evidence'], row['profile'])]}
            validate_answer(answer, v7.VERSION, row['evidence'], row['profile'])
            answer['observations'].pop()
            with self.assertRaisesRegex(ValueError, 'coverage'):
                validate_answer(answer, v7.VERSION, row['evidence'], row['profile'])

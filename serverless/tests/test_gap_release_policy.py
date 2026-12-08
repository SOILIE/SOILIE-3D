"""A valid evidence digest does not make historical gap policies current."""
from copy import deepcopy
from pathlib import Path
import unittest
from unittest.mock import patch

from serverless.benchmark.box_support import METHOD
from serverless.benchmark.support_policy import POLICY, support_contacts
from serverless.cloud_benchmark.gap_release_policy import (
    validate_gap_evidence, validate_gap_rows,
)
from serverless.cloud_benchmark.publish_counterbalanced import validate
from serverless.cloud_benchmark.finalize_counterbalanced_publication import finalize
from serverless.cloud_benchmark.staged_pilot import digest


class GapReleasePolicyTests(unittest.TestCase):
    def row(self):
        return {'sceneId': 'saved-room', 'metrics': {
            'supportGapCm': 2, 'floorSupportGapCm': 2, 'objectSupportGapCm': None,
            'supportCategoryCounts': {'floor': 1}, 'supportGapPolicy': POLICY,
            'belowFloorCm': 3}}

    def test_stale_policy_requires_saved_source_reaggregation(self):
        for policy in (None, 'downward-gap-targets-v2'):
            row = self.row()
            row['metrics']['supportGapPolicy'] = policy
            with self.assertRaisesRegex(ValueError, 'saved-room.*saved per-object'):
                validate_gap_rows([row])
        row = self.row()
        original = deepcopy(row)
        validate_gap_rows([row])
        self.assertEqual(original, row)

    def test_unavailable_gaps_and_omitted_optional_boxes_remain_valid(self):
        row = {'sceneId': 'pixels', 'metrics': {'supportGapCm': None, 'belowFloorCm': 5}}
        validate_gap_evidence([row], {'rooms': []})
        validate_gap_evidence([row], {'rooms': [{'objects': []}]})
        validate_gap_evidence([self.row()], {'rooms': []})

    def test_zero_gap_and_category_only_rows_still_require_policy(self):
        for metrics in ({'supportGapCm': 0}, {'supportCategoryCounts': {'floor': 1}}):
            with self.assertRaises(ValueError):
                validate_gap_rows([{'sceneId': 'room', 'metrics': metrics}])

    def test_support_evidence_needs_policy_and_no_mounted_targets(self):
        supports = {'rooms': [{'objects': [{'id': 'p', 'label': 'picture', 'gapM': 1}]}]}
        with self.assertRaisesRegex(ValueError, 'Stale support evidence'):
            validate_gap_evidence([self.row()], supports)
        supports['supportGapPolicy'] = POLICY
        with self.assertRaisesRegex(ValueError, 'Mounted target'):
            validate_gap_evidence([self.row()], supports)

    def test_optional_box_policy_checks_summary_and_every_saved_room(self):
        boxes = {'method': METHOD, 'rooms': [{'method': METHOD}]}
        validate_gap_evidence([self.row()], {'rooms': []}, boxes, {'method': METHOD})
        for target in ('summary', 'document', 'room'):
            payload = deepcopy(boxes)
            summary = {'method': METHOD}
            if target == 'summary': summary['method'] = 'old'
            elif target == 'document': payload['method'] = 'old'
            else: payload['rooms'][0]['method'] = 'old'
            with self.assertRaisesRegex(ValueError, 'Stale box gap policy'):
                validate_gap_evidence([self.row()], {'rooms': []}, payload, summary)

    def test_collector_contact_exports_match_target_eligibility(self):
        scene = {'objects': [
            {'id': 'picture', 'label': 'picture', 'support': {'gapM': 1}},
            {'id': 'tv', 'label': 'television', 'supportMount': 'wall', 'support': {'gapM': 1}},
            {'id': 'chair', 'label': 'chair', 'support': {'gapM': 0}},
            {'id': 'shelf', 'label': 'shelf', 'support': {'gapM': .5}}]}
        self.assertEqual(['chair', 'shelf'], [obj['id'] for obj in support_contacts(scene)])

    def test_release_rejects_stale_rows_even_with_valid_evidence_digest(self):
        document = {'models': {}}
        document['evidenceDigest'] = digest(document)
        row = self.row()
        row['metrics'].pop('supportGapPolicy')
        data = {'comparison.json': document, 'room-measurements.json': {'rows': [row]},
                'support-measurements.json': {'rooms': []}}
        with patch('serverless.cloud_benchmark.publish_counterbalanced.read',
                   side_effect=lambda path: deepcopy(data[path.name])):
            with self.assertRaisesRegex(ValueError, 'reaggregate from saved per-object'):
                validate(Path('unused'))

    def test_floor_only_finalizer_rejects_stale_retained_gap_scores(self):
        row = self.row()
        row['metrics'].pop('supportGapPolicy')
        data = {'comparison.json': {}, 'room-measurements.json': {'rows': [row]},
                'support-measurements.json': {'rooms': []}}
        with patch('serverless.cloud_benchmark.finalize_counterbalanced_publication.read',
                   side_effect=lambda path: deepcopy(data[path.name])), \
             patch('serverless.cloud_benchmark.finalize_counterbalanced_publication.write_json') as write:
            with self.assertRaisesRegex(ValueError, 'reaggregate from saved per-object'):
                finalize('unused', 'unused', 'unused')
            write.assert_not_called()

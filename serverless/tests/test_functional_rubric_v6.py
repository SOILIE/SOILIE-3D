"""Uniform-front instructions and structured validation, without collecting judgments."""
import unittest
from unittest.mock import patch

from serverless.cloud_benchmark.staged_pilot import validate_answer
from serverless.study import functional_rubric_v3 as v3, functional_rubric_v5 as v5, functional_rubric_v6 as v6


class UniformFrontRubricTests(unittest.TestCase):
    def test_all_dimensions_use_uniform_modeled_fronts_and_evidence(self):
        self.assertEqual(v3.PROFILES, v6.PROFILES)
        self.assertNotEqual(v5.STIMULUS_VERSION, v6.STIMULUS_VERSION)
        for profile in v6.PROFILES:
            text = v6.prompt(profile) + v6.EVIDENCE_INSTRUCTION
            for fragment in ('center toward its modeled front', 'arrowhead points toward the foot', 'supplied evidence',
                             'Plan View', 'Oblique View 1', 'Oblique View 2'):
                self.assertIn(fragment, text)
            for obsolete in ('placement heading', 'placement_heading', 'drawer', 'bird'):
                self.assertNotIn(obsolete, text.lower())
            self.assertNotIn('including nightstands', text.lower())
        self.assertIn('nightstands need front access', v6.prompt('access'))
        self.assertIn('nightstand serves the head area', v6.prompt('orientation'))
        self.assertIn('relevant bed head-to-foot direction and its bedside role', v6.prompt('orientation'))
        self.assertIn('nightstand serves someone near the bed head', v6.prompt('relationships'))
        for profile in ('access', 'relationships', 'proportions', 'room_function'):
            self.assertEqual(v3.DIMENSIONS[profile], v6.DIMENSIONS[profile])
        with patch.object(v6, 'CHECKLIST', v6.CHECKLIST + ' Inspect birdseye.'):
            with self.assertRaisesRegex(ValueError, 'camera policy'):
                v6.prompt('orientation')

    def test_v6_requires_complete_structured_observations(self):
        evidence = {side: {'objects': [{'id': '1'}]} for side in ('left', 'right')}
        answer = {'judgement': 'tie', 'errorChoice': 'neither', 'confidence': 3,
                  'note': 'Synthetic validation only.',
                  'observations': [{'side': side, 'objects': ['1'], 'severity': 'none',
                                    'evidence': 'Marked front is usable.'} for side in ('left', 'right')]}
        validate_answer(answer, v6.VERSION, evidence, 'orientation')
        answer['observations'].pop()
        with self.assertRaisesRegex(ValueError, 'coverage'):
            validate_answer(answer, v6.VERSION, evidence, 'orientation')


if __name__ == '__main__':
    unittest.main()

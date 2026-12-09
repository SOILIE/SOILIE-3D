"""Archived preflight reads the packet's direction policy, not today's default."""
from contextlib import redirect_stdout
import io
import hashlib
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from serverless.benchmark.review_annotations import PRESENTATION_VERSION, PREVIOUS_PRESENTATION_VERSION
from serverless.benchmark.stimuli import diagram, digest
from serverless.cloud_benchmark.review_preflight import preflight
from serverless.cloud_benchmark.reviews import PLAN
from serverless.tests.test_nightstand_review import scenes


class ReviewPreflightVersionTests(unittest.TestCase):
    def test_archived_unversioned_and_explicit_direction_policies(self):
        scene = next(scenes())
        scratch = Path(__file__).parents[2] / '.codex/tests'
        scratch.mkdir(parents=True, exist_ok=True)
        for version in (None, PREVIOUS_PRESENTATION_VERSION, PRESENTATION_VERSION):
            with self.subTest(version=version), tempfile.TemporaryDirectory(dir=scratch) as temp:
                root, recorded = Path(temp) / 'review', Path(temp) / 'recorded'
                root.mkdir()
                (recorded / 'stimuli').mkdir(parents=True)
                (root / 'site').mkdir()
                (root / 'source-scenes.json').write_text(json.dumps({'scenes': [scene]}))
                raw = diagram(scene, numbered=True, annotation_version=version).encode()
                filename = hashlib.sha256(raw).hexdigest()[:24] + '.svg'
                (root / 'site' / filename).write_bytes(raw)
                (recorded / 'stimuli' / filename).write_bytes(raw)
                for name, responses in (('set-a', 'ai-pilot-responses.json'),
                                        ('set-b', 'ai-pilot-infinigen-responses.json')):
                    (root / name).mkdir()
                    case = {'id': 'pair', 'relationImage': '/' + filename, 'comparisonImage': '/' + filename,
                            'profileImages': {}}
                    evidence = {'caseId': 'pair', 'soilieScene': scene['id'], 'baselineScene': scene['id'],
                                'soilieDigest': digest(scene), 'baselineDigest': digest(scene)}
                    protocol = {'cases': [case], 'reviewerPlan': PLAN, 'stimulusEvidence': [evidence]}
                    if version == PREVIOUS_PRESENTATION_VERSION:
                        protocol['frontPolicy'] = {'version': version}
                    elif version is not None:
                        protocol['annotationVersion'] = version
                    (root / name / 'protocol.json').write_text(json.dumps(protocol))
                    old = {'stimuli': [{'caseId': 'pair', 'soilieImage': filename, 'baselineImage': filename}]}
                    (recorded / responses).write_text(json.dumps(old))
                # This fixture covers image/policy audit; session balance is
                # independently tested by the campaign construction suite.
                with patch('serverless.cloud_benchmark.review_preflight.SQLiteStudyStore') as store:
                    store.return_value.sessions.return_value = []
                    with redirect_stdout(io.StringIO()):
                        result = preflight(root, recorded)
                self.assertTrue(result['passed'])
                self.assertEqual(0 if version is None else 4, result['markedObjectReferences'])


if __name__ == '__main__':
    unittest.main()

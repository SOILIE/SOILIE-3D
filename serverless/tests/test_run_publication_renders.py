import json
from pathlib import Path
import tempfile
from types import SimpleNamespace
import unittest

from serverless.cloud_benchmark import run_publication_renders as campaign


class PublicationRenderCampaignTests(unittest.TestCase):
    def setUp(self):
        private = campaign.ROOT / '.codex'
        private.mkdir(exist_ok=True)
        self.tmp = tempfile.TemporaryDirectory(dir=private)
        self.addCleanup(self.tmp.cleanup)
        self.state = Path(self.tmp.name)

    def test_correction_uses_the_corrected_renderer_stages(self):
        native = {'request': {'seed': 4}, 'selection': ['chair']}
        stages = {'beforeSeparation': 1, 'afterSeparation': 2, 'final': 3, 'beforePairOrientation': 0}
        correction = {'result': {'archivedStages': {'final': 'superseded'},
                                 'corrected': {'stages': stages}, 'rendererSha256': 'sha'}}
        spec = campaign.case_spec({'correction': {'blobSha256':'source'}}, native, correction)
        self.assertEqual(spec['expectedStages'], {'beforeSeparation': 1, 'afterSeparation': 2, 'final': 3})
        self.assertEqual(spec['correction']['rendererSha256'], 'sha')
        self.assertNotIn('expectedStages', campaign.case_spec({}, native, None))

    def test_shared_room_counts_both_pairs_only_after_verified_upload(self):
        selection = SimpleNamespace(digest='seal', pairs={'a': [1, 2], 'b': [3]},
                                    rooms={key: {'platform': 'local','roomType':'bedroom','segment':'local'}
                                           for key in ('a', 'b')})
        campaign.status(self.state, selection, {'a'}, {}, 'rendering', 'b')
        info = json.loads((self.state / 'status.json').read_bytes())
        self.assertEqual(info['coveredPairs'], 2)
        self.assertEqual(info['groups']['local/bedroom'], {'done': 1, 'total': 2})
        self.assertCountEqual(campaign.interleaved_rooms(selection), ['b', 'a'])

    def test_cleanup_requires_exact_owner_and_only_removes_the_marked_case(self):
        room = self.state / 'staging' / 'a'
        room.mkdir(parents=True)
        unrelated = self.state / 'keep'
        unrelated.write_text('other project input')
        campaign.write(room / 'owner.json', {'sceneId':'a', 'selection':'correct'})
        with self.assertRaises(ValueError):
            campaign.remove_staging(room, self.state, 'a', 'wrong')
        self.assertTrue(room.is_dir())
        campaign.remove_staging(room, self.state, 'a', 'correct')
        self.assertFalse(room.exists())
        self.assertTrue(unrelated.is_file())

    def test_interrupted_creation_only_discards_an_empty_case_directory(self):
        case = self.state / 'staging' / 'a'
        case.mkdir(parents=True)
        campaign.remove_staging(case, self.state, 'a', 'seal')
        self.assertFalse(case.exists())
        case.mkdir()
        (case / 'unknown').touch()
        with self.assertRaises(ValueError):
            campaign.remove_staging(case, self.state, 'a', 'seal')
        self.assertTrue((case / 'unknown').is_file())

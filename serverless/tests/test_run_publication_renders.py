import json
from pathlib import Path
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch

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

    def test_display_contention_retries_and_keeps_rendering_if_lock_persists(self):
        selection = SimpleNamespace(digest='seal', pairs={'a': [1]},
                                    rooms={'a': {'platform': 'local', 'roomType': 'bedroom'}})
        with patch.object(campaign, 'write', side_effect=[PermissionError(), None]) as write, \
                patch.object(campaign.time, 'sleep'):
            campaign.status(self.state, selection, set(), {}, 'rendering', 'a')
        self.assertEqual(write.call_count, 2)
        with patch.object(campaign, 'write', side_effect=PermissionError()) as write, \
                patch.object(campaign.time, 'sleep'), patch('builtins.print') as warning:
            campaign.status(self.state, selection, set(), {}, 'rendering', 'a')
        self.assertEqual(write.call_count, 5)
        self.assertEqual(warning.call_count, 1)

    def test_only_display_permission_errors_are_tolerated(self):
        selection = SimpleNamespace(digest='seal', pairs={}, rooms={})
        with patch.object(campaign, 'write', side_effect=OSError('disk full')):
            with self.assertRaises(OSError):
                campaign.status(self.state, selection, set(), {}, 'rendering')
        with patch.object(Path, 'replace', side_effect=PermissionError()):
            with self.assertRaises(PermissionError):
                campaign.write(self.state / 'owner.json', {'sceneId': 'a'})

    def test_restart_retains_newly_verified_rooms_without_changing_skip_inputs(self):
        selection = SimpleNamespace(digest='seal', pairs={sid: [sid] for sid in ('a', 'b', 'c')},
                                    rooms={sid: {'platform': 'local', 'roomType': 'bedroom'}
                                           for sid in ('a', 'b', 'c')})
        campaign.write(self.state / 'confirmed-receipts.json',
                       {'selectionSha256': 'seal', 'rooms': {'a': {}}})
        campaign.write(self.state / 'status.json', {'selectionSha256': 'seal', 'completed': ['b']})
        campaign.retain_archived_progress(self.state, selection)
        first = campaign.read(self.state / 'archived-progress.json')
        self.assertTrue(first['displayOnly'])
        self.assertEqual(set(first['rooms']), {'a', 'b'})
        campaign.write(self.state / 'status.json', {'selectionSha256': 'seal', 'completed': ['c']})
        campaign.retain_archived_progress(self.state, selection)
        self.assertEqual(set(campaign.read(self.state / 'archived-progress.json')['rooms']), {'a', 'b', 'c'})
        self.assertEqual(campaign.read(self.state / 'status.json')['completed'], ['c'])

    def test_restart_ignores_another_selections_display_history(self):
        selection = SimpleNamespace(digest='new', pairs={}, rooms={})
        campaign.write(self.state / 'status.json', {'selectionSha256': 'old', 'completed': ['old-room']})
        campaign.retain_archived_progress(self.state, selection)
        self.assertFalse((self.state / 'archived-progress.json').exists())

    def test_malformed_display_snapshots_warn_once_and_keep_valid_history(self):
        selection = SimpleNamespace(digest='seal', pairs={'a': [1]},
                                    rooms={'a': {'platform': 'local', 'roomType': 'bedroom'}})
        campaign.write(self.state / 'confirmed-receipts.json',
                       {'selectionSha256': 'seal', 'rooms': {'a': {}}})
        for invalid in ([], {'selectionSha256': 'seal', 'completed': 1},
                        {'selectionSha256': 'seal', 'completed': ['unrecognized']},
                        {'selectionSha256': 'seal', 'completed': [{'invalid': 'id'}]}):
            with self.subTest(invalid=invalid):
                campaign.write(self.state / 'status.json', invalid)
                (self.state / 'archived-progress.json').write_text('{')
                with patch('builtins.print') as warning:
                    campaign.retain_archived_progress(self.state, selection)
                self.assertEqual(warning.call_count, 1)
                self.assertEqual(set(campaign.read(self.state / 'archived-progress.json')['rooms']), {'a'})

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

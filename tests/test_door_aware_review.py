import unittest
import tempfile
from pathlib import Path
import json
from copy import deepcopy
from serverless.tests.test_nightstand_review import scenes
from serverless.benchmark.door_aware_review import build_pair,prepare_campaign,record_for_scene
from serverless.benchmark.stimuli import diagram
from serverless.benchmark.review_annotations import DARK_PRESENTATION_VERSION

class DoorAwareReviewTests(unittest.TestCase):
    def test_primary_is_unchanged_and_supplement_is_counterbalanced(self):
        layout,model,baseline=list(scenes())
        model['units']=baseline['units']='m'
        model['room']['entrances']=[{'threshold':[[2.5,0],[3.4,0]]}]
        baseline['provenance']={'blendSha256':'fixture-blend','stateSha256':'fixture-state','roomId':'fixture-room'}
        native={'status':'verified-native','sceneId':baseline['id'],'roomId':'fixture-room','blendSha256':'fixture-blend','stateSha256':'fixture-state','matched':[{'nativeCenterM':[1,0,1.3]}],'unmatchedNative':[]}
        original=deepcopy(model)
        before=diagram(model,numbered=True,clear_fronts=True,annotation_version=DARK_PRESENTATION_VERSION)
        pair=build_pair('fixture',model,baseline,native)
        self.assertNotIn('data-native-entrance',before)
        self.assertEqual(before,diagram(model,numbered=True,clear_fronts=True,annotation_version=DARK_PRESENTATION_VERSION))
        self.assertEqual(model,original)
        for image in pair['images'].values():self.assertIn(b'data-native-entrance="1"',image['svg'])
        for i in (0,2):
            a,b=pair['assignments'][i:i+2]
            self.assertEqual(a['leftImageSha256'],b['rightImageSha256'])
            self.assertEqual(a['rightImageSha256'],b['leftImageSha256'])
            self.assertEqual(a['evidence']['left'],b['evidence']['right'])
            self.assertEqual(a['evidence']['right'],b['evidence']['left'])
        with self.assertRaises(ValueError):build_pair('bad',model,baseline,dict(native,blendSha256='wrong'))
        with self.assertRaises(ValueError):build_pair('bad',model,baseline,dict(native,matched=[]))
        with self.assertRaises(ValueError):build_pair('bad',model,layout,native)
        with self.assertRaises(ValueError):diagram(layout,entrance_centers=[[0,0]])
        blend_record={'status':'exact-native-blend','blendSha256':'fixture-blend','entrances':[{'nativeCenterM':[1,0,1.3]}]}
        bound=record_for_scene(baseline,[{baseline['id']:blend_record}])
        self.assertEqual(len(build_pair('blend',model,baseline,bound)['assignments']),4)
        with self.assertRaises(ValueError):build_pair('unbound',model,baseline,blend_record)
        with tempfile.TemporaryDirectory() as tmp:
            out=Path(tmp)/'supplement'; pairs=[{'pairId':'p1','soilieScene':model['id'],'baselineScene':baseline['id']}]; lookup={model['id']:model,baseline['id']:baseline}
            with self.assertRaises(ValueError):prepare_campaign(pairs,lookup,[{}],out,1)
            self.assertFalse(out.exists())
            manifest=prepare_campaign(pairs,lookup,[{baseline['id']:native}],out,1)
            self.assertEqual(len(manifest['assignments']),4)
            self.assertEqual(len(manifest['images']),2)
            self.assertTrue(all('orientation' not in a and 'pairId' not in a for a in manifest['assignments']))
            self.assertEqual(len(json.loads((out/'private-sources.json').read_bytes())['pairs']['p1']['assignmentSides']),4)

if __name__=='__main__':unittest.main()

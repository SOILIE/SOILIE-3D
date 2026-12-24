import json,hashlib,tempfile,unittest
from pathlib import Path
from unittest.mock import patch
from serverless.tests.test_nightstand_review import scenes
from serverless.benchmark.geometry import box_corners
from serverless.benchmark.stimuli import diagram,digest
from serverless.benchmark.review_annotations import DARK_PRESENTATION_VERSION
from serverless.benchmark.window_access_review import prepare_campaign,soilie_windows,native_infinigen_windows,prompt
from serverless.study import functional_rubric_v9 as v9


def pair(i, has_window=True):
    _,s,b=list(scenes()); s.update(id=f's{i}',units='m',stage='final',schemaVersion=2,roomType='bedroom');b.update(id=f'b{i}',units='m',roomType='bedroom');s['room']['entrances']=[{'threshold':[[2,0],[2.9,0]]}]
    for item in s['objects']:item['kind']='furniture'
    s['objects'].append({'kind':'architecture','label':'curtain','id':'curtain','corners':box_corners([1,0,1], [.9,.1,1])})
    if has_window:s['objects'].append({'kind':'architecture','label':'window','id':'window','corners':box_corners([1,0,1.5],[1,.1,1.2])})
    b['provenance']={'blendSha256':'blend','stateSha256':'state','roomId':'room'}
    return {'pairId':f'p{i}','soilieScene':s['id'],'baselineScene':b['id'],'roomType':'bedroom'},s,b


def record(b,status):
    return {'status':status,'sceneId':b['id'],'sceneSha256':digest(b),'blendSha256':'blend','stateSha256':'state','roomId':'room','windows':[{'nativeId':'w1','centerM':[2,0,1.7]}] if status=='verified-present' else [],'unresolved':[]}


class WindowAccessTests(unittest.TestCase):
    def test_only_both_verified_windows_and_counterbalanced(self):
        rows=[pair(0),pair(1,False),pair(2),pair(3)];pairs=[x[0] for x in rows];lookup={sc['id']:sc for x in rows for sc in x[1:]};records={'b0':record(lookup['b0'],'verified-present'),'b2':record(lookup['b2'],'verified-absent')}
        s=lookup['s0'];original=diagram(s,numbered=True,clear_fronts=True,annotation_version=DARK_PRESENTATION_VERSION)
        self.assertNotIn('data-native-window=',original)
        with tempfile.TemporaryDirectory() as folder:
            out=Path(folder)/'window';manifest=prepare_campaign(pairs,lookup,records,out,4)
            self.assertEqual(manifest['eligiblePairs'],1);self.assertEqual(manifest['expectedJudgments'],2)
            self.assertEqual(manifest['eligibilityCountsByRoomType']['bedroom'], {'both-present':1,'soilie-verified-windowless':1,'infinigen-verified-windowless':1,'infinigen-window-evidence-unverified':1})
            a,b=manifest['assignments']; self.assertEqual(a['evidence']['left'],b['evidence']['right']);self.assertEqual(a['leftImageSha256'],b['rightImageSha256'])
            for entry in manifest['images'].values():self.assertIn(b'data-native-window="1"',(out/entry['file']).read_bytes())
            self.assertTrue(prompt().startswith(v9.OVERVIEW));self.assertEqual(len(v9.DIMENSION_GUIDE),6)
        self.assertEqual(original,diagram(s,numbered=True,clear_fronts=True,annotation_version=DARK_PRESENTATION_VERSION));self.assertEqual(soilie_windows(lookup['s1'])['status'],'verified-absent')

    def test_exact_native_membership_and_transform(self):
        _,_,b=pair(0);blob=b'synthetic blend bytes only for unit-test reader';state=json.dumps({'objs':{'room':{'tags':['Semantics(room)']},'win':{'tags':['Semantics(cutter)','Semantics(window)'],'obj':'window','relations':[{'target_name':'room','relation':{'relation_type':'CutFrom'}}]},'other':{'tags':['Semantics(cutter)','Semantics(window)'],'obj':'other','relations':[{'target_name':'other-room','relation':{'relation_type':'CutFrom'}}]}}}).encode();b['provenance'].update(blendSha256=hashlib.sha256(blob).hexdigest(),stateSha256=hashlib.sha256(state).hexdigest())
        matrix=[[1,0,0,2],[0,1,0,0],[0,0,1,1.8],[0,0,0,1]]
        with patch('serverless.benchmark.window_access_review.BlendObjects') as reader:
            reader.return_value.objects.return_value={'window':{'matrix':matrix}}
            r=native_infinigen_windows(b,state,blob);self.assertEqual(r['status'],'verified-present');self.assertEqual(r['windows'],[{'nativeId':'win','centerM':[2,0,1.8]}])
            reader.return_value.objects.return_value={};self.assertEqual(native_infinigen_windows(b,state,blob)['status'],'unverified')
            with self.assertRaises(ValueError):native_infinigen_windows(b,state,b'wrong')

    def test_invalid_record_refuses_before_creating_packet(self):
        p,s,b=pair(0);r=record(b,'verified-present');r['sceneSha256']='wrong'
        with tempfile.TemporaryDirectory() as d:
            out=Path(d)/'window'
            with self.assertRaises(ValueError):prepare_campaign([p],{s['id']:s,b['id']:b},{b['id']:r},out,1)
            self.assertFalse(out.exists())

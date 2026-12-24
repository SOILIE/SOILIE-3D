import copy
import unittest
from scipy.stats import ttest_ind
from serverless.benchmark.door_access_analysis import matched_scores, analyze, _pair_score
from serverless.benchmark.door_aware_review import VERSION as DOOR_VERSION
from serverless.benchmark.stimuli import digest as door_digest
from serverless.cloud_benchmark.staged_pilot import digest as main_digest
from serverless.study.functional_rubric_v9 import VERSION as MAIN_VERSION


def fixture():
    proto={'rubricVersion':MAIN_VERSION,'sceneProvenance':{}}; rows=[]; answers={}; assignments=[]
    sources={'version':DOOR_VERSION,'pairs':{}}
    preferences=[(['model_a','model_a'],['left','tie']),(['tie','model_b'],['right','left']),(['model_a','tie'],['tie','left']),
                 (['model_b','model_b'],['right','tie']),(['model_a','tie'],['left','right']),(['tie','tie'],['tie','tie'])]
    for i,(g,d) in enumerate(preferences):
        key=f'p{i}';type_='bedroom' if i<3 else 'living_room'; private={'roomType':type_,'assignmentIds':[],'assignmentSides':{}}
        for role,model in [('soilie','soilie'),('baseline','infinigen_controlled')]:
            obj={'sceneId':f'{model}-{i}','sceneSha256':f'hash-{model}-{i}'};proto['sceneProvenance'][key+':'+role]=obj.copy();private[model]=obj.copy()
        rows.append({'pairId':key,'profile':'access','baseline':'infinigen_controlled','roomType':type_,'preferences':g})
        for j,(left,right) in enumerate([('soilie','infinigen_controlled'),('infinigen_controlled','soilie')]):
            identifier=f'{key}:{j}';private['assignmentIds'].append(identifier);private['assignmentSides'][identifier]={'profile':'door_access','left':left,'right':right};assignments.append({'assignmentId':identifier,'profile':'door_access'});answers[identifier]={'winner':d[j],'leftExplanation':'fixture left','rightExplanation':'fixture right','uncertainty':[]}
        sources['pairs'][key]=private
    # The unrelated LayoutGPT comparison cannot enter the joined analysis.
    rows.append({'pairId':'layout-only','profile':'access','baseline':'layoutgpt','roomType':'bedroom','preferences':['tie','tie']})
    results={'rubricVersion':MAIN_VERSION,'complete':True,'protocolSha256':main_digest(proto),'pairs':rows}
    manifest={'version':DOOR_VERSION,'privateSourceSha256':door_digest(sources),'profiles':['door_access'],'expectedPairs':6,'expectedJudgments':12,'assignments':assignments}
    return proto,results,manifest,sources,answers


class DoorAccessAnalysisTests(unittest.TestCase):
    def test_join_side_corrects_and_analyzes_same_room_pairs(self):
        data=fixture();rows=matched_scores(*data,expected_per_room=3)
        self.assertEqual(len(rows),6);self.assertEqual(rows[0]['generalScore'],1);self.assertEqual(rows[0]['doorScore'],.5)
        self.assertEqual(rows[1]['doorScore'],-1);self.assertEqual(rows[2]['doorPreferences'],['tie','model_b'])
        a=analyze(rows,bootstrap_replicates=60);b=analyze(rows,bootstrap_replicates=60)
        self.assertEqual(a,b);self.assertEqual(a['pairs'],6);self.assertEqual(a['mixedANOVA']['dimensionByRoomType']['df2'],4)
        x=[r['doorScore']-r['generalScore'] for r in rows[:3]];y=[r['doorScore']-r['generalScore'] for r in rows[3:]]
        self.assertAlmostEqual(a['mixedANOVA']['dimensionByRoomType']['F'],ttest_ind(x,y,equal_var=True).statistic**2)
        self.assertEqual(_pair_score(['model_a','model_b']),0)

    def test_missing_door_or_different_geometry_refuses(self):
        a,b,c,d,e=fixture();missing=dict(e);missing.pop('p0:1')
        with self.assertRaises(ValueError):matched_scores(a,b,c,d,missing,expected_per_room=3)
        altered=copy.deepcopy(d);altered['pairs']['p0']['soilie']['sceneSha256']='different';c=dict(c,privateSourceSha256=door_digest(altered))
        with self.assertRaisesRegex(ValueError,'identity or geometry'):matched_scores(a,b,c,altered,e,expected_per_room=3)

    def test_constant_scores_report_undefined_correlation_not_zero(self):
        rows=matched_scores(*fixture(),expected_per_room=3)
        for x in rows:x['generalScore']=x['doorScore']=0
        out=analyze(rows,bootstrap_replicates=10)
        self.assertIsNone(out['spearman']['rho']);self.assertIsNone(out['mixedANOVA']['accessDimension']['F'])

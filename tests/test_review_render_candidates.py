from unittest import TestCase
from serverless.benchmark.review_render_candidates import eligible,signature,density,POLICY
from serverless.benchmark.geometry import box_corners,Box,room_geometry,furniture
from serverless.benchmark.stimuli import semantic_signature as existing_signature

class RenderCandidateTests(TestCase):
    def test_same_native_geometry_density_and_duplicate_aware_matching(self):
        objs=[{'id':str(i),'label':name,'corners':box_corners([i,0,1],[1,1,1],yaw=i*30)} for i,name in enumerate(('bed','chair','chair','nightstand'))]
        scene={'objects':objs,'room':{'polygon':[[0,0],[4,0],[4,4],[0,4]]}}
        aliases={}
        self.assertEqual(signature(objs,aliases),existing_signature(scene))
        actual=density(scene)
        self.assertAlmostEqual(actual,sum(Box(item).footprint.area for item in furniture(scene))/room_geometry(scene['room']).area)
        target={'id':'native1','model':'infinigen_controlled','inventory':{'bed':1,'chair':2,'nightstand':1},'density':actual}
        criteria={'policy':POLICY,'roomType':'bedroom','aliases':aliases,'targets':[target]}
        self.assertTrue(eligible(scene,criteria)['eligible'])
        target['density']=actual+.251
        self.assertFalse(eligible(scene,criteria)['eligible'])
        target['density']=actual
        target['inventory']={'bed':1,'chair':1,'nightstand':1,'desk':1}
        self.assertEqual(eligible(scene,criteria)['matches'][0]['substitutions'],1)
        target['inventory']={'bed':1,'desk':2,'nightstand':1}
        self.assertTrue(eligible(scene,criteria)['eligible'])
        target['inventory']={'bed':1,'desk':3}
        self.assertFalse(eligible(scene,criteria)['eligible'])
        target['inventory']={'chair':3,'nightstand':1}
        self.assertFalse(eligible(scene,criteria)['eligible'])

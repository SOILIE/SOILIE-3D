import unittest
from serverless.benchmark.entrance_evidence import match_native_cutters, native_threshold_candidates

class NativeDoorEvidenceTests(unittest.TestCase):
    def test_tag_transform_and_original_geometry_must_agree(self):
        scene={"model":"infinigen_controlled","units":"m","provenance":{"roomId":"bedroom_0-0"},
               "room":{"polygon":[[0,.11],[1,.11],[1,0],[1.9,0],[1.9,.11],[4,.11],[4,3],[0,3]]}}
        self.assertEqual(len(native_threshold_candidates(scene)),1)
        state={"door.001":{"obj":"door.001","tags":["Semantics(cutter)","Semantics(door)"],
                "relations":[{"relation":{"relation_type":"CutFrom"},"target_name":"bedroom_0-0"}]},
               "door.other":{"obj":"door.other","tags":["Semantics(cutter)","Semantics(door)"],
                "relations":[{"relation":{"relation_type":"CutFrom"},"target_name":"bathroom_0-0"}]}}
        blend={"door.001":{"matrix":[[1,0,0,1.45],[0,1,0,0],[0,0,1,1.3],[0,0,0,1]]}}
        res=match_native_cutters(scene,state,blend)
        self.assertEqual(len(res["matched"]),1)
        self.assertEqual(res["matched"][0]["nativeId"],"door.001")
        self.assertAlmostEqual(res["matched"][0]["widthM"],.9)
        self.assertEqual(res["unmatchedNative"],[])
        blend["door.001"]["matrix"][0][3]=2.45
        res=match_native_cutters(scene,state,blend)
        self.assertEqual(res["matched"],[])
        self.assertEqual(len(res["unmatchedNative"]),1)
        self.assertEqual(len(res["unmatchedGeometry"]),1)

if __name__=="__main__":unittest.main()

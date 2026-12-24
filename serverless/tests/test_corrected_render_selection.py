import copy
import hashlib
import json
import unittest
from unittest.mock import patch

from serverless.cloud_benchmark.authoritative import allocation,PLATFORMS
from serverless.cloud_benchmark.corrected_outcomes import reconcile_publication
from serverless.cloud_benchmark.corrected_render_selection import prepare,require_full,verify_protocol_pairs


class CorrectedRenderSelectionTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        tasks=allocation(8,"authoritative",PLATFORMS)
        outcomes=[]
        rows=[]
        for i,t in enumerate(tasks):
            o={"requestId":t["id"],"platform":t["platform"],"request":t["request"],
               "scope":"primary","planSha256":"a"*64,"sourceSha256":"b"*64,
               "outcome":"complete","sceneId":t["id"],"generationSeconds":1}
            if i==0:
                o["outcome"]="native-placement-timeout"
                del o["sceneId"],o["generationSeconds"]
            else:
                rows.append({"scene":{"id":t["id"],"model":"soilie","roomType":t["request"]["roomType"]},
                             "metrics":{"furnitureDensity":.2}})
            outcomes.append(o)
        for b in ("layoutgpt","infinigen_controlled"):
            for room in ("bedroom","living_room"):
                for i in range(120):
                    rows.append({"scene":{"id":f"{b}-{room}-{i}","model":b,"roomType":room},
                                 "metrics":{"furnitureDensity":.2}})
        cls.rows=rows
        cls.raw=json.dumps({"rows":rows}).encode()
        cls.cohort={"complete":True,"outcomeLedger":reconcile_publication(outcomes),"soilieScenes":9999,
                    "measurementsSha256":hashlib.sha256(cls.raw).hexdigest(),"baselineEvidenceSha256":"f"*64}

    def match(self, rows, *,limit,minimum_semantic_similarity,maximum_density_difference,baselines):
        self.assertEqual(120,limit)
        self.assertEqual(1/3,minimum_semantic_similarity)
        self.assertEqual(.25,maximum_density_difference)
        self.assertEqual(1,len(baselines))
        # This mocked matcher checks only the actual full successful scope;
        # the production matcher is independently tested in test_benchmark_stimuli.
        a=[r["scene"] for r in rows if r["scene"]["model"]=="soilie"]
        b=[r["scene"] for r in rows if r["scene"]["model"]==baselines[0]]
        self.assertIn(len(a),(4999,5000))
        self.assertEqual(120,len(b))
        return [(baselines[0],(x["roomType"],3,1,.0),x,y) for x,y in zip(a,b)]

    def test_exact_full_ledger_and_selection_independent_of_render_availability(self):
        with patch("serverless.cloud_benchmark.corrected_render_selection.select_pairs",side_effect=self.match):
            selection, chosen=prepare(self.cohort,self.raw)
        self.assertEqual(480,len(selection["pairs"]))
        self.assertEqual(9999,selection["successfulLayoutCount"])
        self.assertEqual(10000,selection["originalAttemptCount"])
        self.assertEqual(4,len(chosen))
        require_full(selection)
        self.assertNotIn("local-bedroom-0000",{p["requestId"] for p in selection["pairs"]})
        packets=[{"stimulusEvidence":[{"caseId":p["pairId"],**{k:p[k] for k in
                   ("soilieScene","baselineScene","soilieDigest","baselineDigest")}} for p in selection["pairs"]]}]
        self.assertTrue(verify_protocol_pairs(packets,selection))
        packets[0]["stimulusEvidence"][0]["soilieDigest"]="incorrect"
        with self.assertRaises(ValueError):
            verify_protocol_pairs(packets,selection)

    def test_shortage_remains_explicit_and_never_opens_reviews(self):
        with patch("serverless.cloud_benchmark.corrected_render_selection.select_pairs",
                   side_effect=lambda rows,**kw:self.match(rows,**kw)[:-1]):
            selection,_=prepare(self.cohort,self.raw)
        self.assertEqual(476,len(selection["pairs"]))
        self.assertEqual(4,sum(selection["missingPairs"].values()))
        with self.assertRaises(ValueError):
            require_full(selection)
        altered=copy.deepcopy(self.cohort)
        altered["soilieScenes"]=10000
        with self.assertRaises(ValueError):
            prepare(altered,self.raw)


if __name__=="__main__":
    unittest.main()

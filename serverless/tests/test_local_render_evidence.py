import copy
import json
import unittest
from unittest.mock import patch

from serverless.benchmark.render_checkpoint import canonical_hash,layout_evidence
from serverless.benchmark.review_render_candidates import POLICY,eligible
from serverless.cloud_benchmark import local_render_evidence as render
from serverless.cloud_benchmark.local_candidate_plan import freeze
from serverless.cloud_benchmark.authoritative import allocation,digest,PLATFORMS
from serverless.tests.test_local_r2_evidence import LocalR2Tests


class CandidateTests(unittest.TestCase):
    def test_exact_shared_plan_source_identity(self):
        mixed = allocation(8,"authoritative",PLATFORMS)
        local = next(t for t in mixed if t["id"]=="local-bedroom-0000")
        cloud = next(t for t in mixed if t["id"]=="lambda-bedroom-0000")
        criteria = {"policy":POLICY,"aliases":{},"roomType":"bedroom",
                    "targets":[{"id":"baseline-one","model":"layoutgpt","inventory":{"bed":1,"chair":2},"density":.3}]}
        candidate = {"expectedInventory":["bed","chair","chair"],"criteria":criteria}
        original = {"policy":POLICY,"baselineSha256":"b"*64,"mixedAllocationSha256":digest(mixed),
                    "candidates":{local["id"]:candidate,cloud["id"]:candidate}}
        snap = {"sourceCommit":"commit","version":"1","files":{"a":"b"},"provenanceSha256":"a"*64}
        cloud_plan = {"phase":"authoritative","mixedAllocationSha256":digest(mixed),
                      "configuration":{"runtimeSnapshot":snap},"renderPlanSha256":digest(original),
                      "renderCandidates":{cloud["id"]:candidate}}
        cloud_plan["planSha256"]=digest(cloud_plan)
        with patch("serverless.cloud_benchmark.r2_observer_recovery.PLAN",cloud_plan["planSha256"]):
            self.assertEqual({local["id"]:candidate},freeze(cloud_plan,original,mixed,snap)["renderCandidates"])
            altered=copy.deepcopy(original)
            altered["candidates"][local["id"]]["criteria"]["targets"][0]["density"]=.8
            with self.assertRaises(ValueError):
                freeze(cloud_plan,altered,mixed,snap)
            with self.assertRaises(ValueError):
                freeze(cloud_plan,original,mixed,dict(snap,version="2"))


class CheckpointTests(LocalR2Tests):
    def candidate_fixture(self):
        req={"mode":"room_type","roomType":"bedroom","objectCount":3,"seed":123,"allowDuplicates":True}
        scene={"units":"m","room":{"polygon":[[0,0],[0,5],[5,5],[5,0]]},
               "objects":[{"label":label,"kind":"furniture","corners":[[x,y,z] for x in (0,1) for y in (0,1) for z in (0,1)]}
                          for label in ("bed","chair","chair")]}
        criteria={"policy":POLICY,"aliases":{},"roomType":"bedroom","targets":[
            {"id":"baseline","model":"layoutgpt","inventory":{"bed":1,"chair":2},"density":.12}]}
        self.plan["renderCandidates"]={self.attempt["requestId"]:
            {"expectedInventory":["bed","chair","chair"],"criteria":criteria}}
        self.attempt.update(request=req,directory="attempts/local-bedroom-0000/0001")
        decision=eligible(scene,criteria)
        self.assertTrue(decision["eligible"])
        row={"status":"complete","mode":"checkpoint","stages":{"final":scene},
             "selection":["bed","chair","chair"],"reviewRenderDecision":decision}
        work=self.path.parent/"work-00000"
        work.mkdir()
        for name in render.REQUIRED:
            (work/name).write_bytes(b"fixture")
        for name,value in {"capture.json":{"stages":{"final":scene}},
                           "placed-scene.json":{"schemaVersion":1,"placementSha256":canonical_hash(layout_evidence(scene))},
                           "request.json":req,"selection.json":{"objects":row["selection"]}}.items():
            (work/name).write_text(json.dumps(value),encoding="utf-8")
        return row,work

    def test_candidate_verified_before_cleanup_and_recovery(self):
        row,work=self.candidate_fixture()
        receipt=render.archive_candidate(self.root,self.plan,self.attempt,row,self.storage)
        self.assertFalse(work.exists())
        self.assertEqual(receipt,self.attempt["renderCheckpoint"])
        self.assertEqual(receipt,render.archive_candidate(self.root,self.plan,self.attempt,row,self.storage))
        self.assertEqual(1,self.storage.puts)
        self.storage.objects[receipt["key"]]=b"corrupted"
        with self.assertRaises(ValueError):
            render.verify_remote(self.storage,self.plan,self.attempt,row,receipt)

    def test_different_geometry_does_not_archive_or_cleanup(self):
        row,work=self.candidate_fixture()
        (work/"placed-scene.json").write_text(json.dumps({"schemaVersion":1,"placementSha256":"a"*64}))
        with self.assertRaisesRegex(ValueError,"original placement"):
            render.archive_candidate(self.root,self.plan,self.attempt,row,self.storage)
        self.assertTrue((work/"placed-scene.blend").exists())
        self.assertEqual(0,self.storage.puts)


if __name__=="__main__":
    unittest.main()

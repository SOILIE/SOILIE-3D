import copy
import io
import json
from pathlib import Path
import tempfile
import unittest

from serverless.benchmark.publish_comparison import attach_front_directions
from serverless.benchmark.render_checkpoint import canonical_hash, layout_evidence
from serverless.benchmark.stimuli import digest
from serverless.cloud_benchmark import corrected_render_release as release
from serverless.tests.test_render_bundle import bundle


class Precondition(Exception):
    response={"Error":{"Code":"PreconditionFailed"}}


class Storage:
    def __init__(self):
        self.objects={}
        self.writes=0
    def put_object(self, *, Bucket, Key, Body, IfNoneMatch, ContentType, CacheControl):
        assert Bucket==release.R2_BUCKET and IfNoneMatch=="*" and CacheControl=="private,no-store"
        if Key in self.objects:
            raise Precondition()
        self.objects[Key]=Body.read() if hasattr(Body,"read") else Body
        self.writes+=1
    def get_object(self, *, Bucket, Key):
        assert Bucket==release.R2_BUCKET
        return {"Body":io.BytesIO(self.objects[Key])}


class CorrectedRenderReleaseTests(unittest.TestCase):
    def setUp(self):
        temporary=tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.path=Path(temporary.name)
        self.scene=bundle(self.path)
        self.scene.update(id="soilie-bedroom-123",model="soilie",roomType="bedroom",units="m")
        source={"sceneId":self.scene["id"],"sceneSha256":digest(attach_front_directions(copy.deepcopy(self.scene))),
                "requestId":"local-bedroom-0001","request":{"roomType":"bedroom","seed":123},"platform":"local",
                "planSha256":"a"*64,"sourceSha256":"b"*64}
        pair={"soilieScene":source["sceneId"],"soilieDigest":source["sceneSha256"],
              "platform":source["platform"],"requestId":source["requestId"],"roomType":"bedroom"}
        self.selection={"completePairQuotas":True,"pairs":[dict(pair,pairId=str(i)) for i in range(480)],
                        "selectedOriginals":[source]}
        self.selection["selectionSha256"]=digest(self.selection)
        self.source={**source,"nativePlacementSha256":canonical_hash(layout_evidence(self.scene)),
                     "renderSource":"verified-native-checkpoint","checkpoint":{"sha256":"c"*64},
                     "runtimeSnapshot":{"version":"1"}}
        self.plan=release.freeze(self.selection,[self.source])
        self.cont={"kind":self.source["renderSource"],"placementSha256":self.source["nativePlacementSha256"],
                   "checkpointSha256":"c"*64}
        self.storage=Storage()

    def archive(self):
        return release.archive(self.storage,self.plan,self.scene["id"],self.path,self.scene,self.scene,
                               continuation=self.cont)

    def test_exact_selected_private_files_readback_idempotent(self):
        receipt=self.archive()
        self.assertEqual(len(receipt["files"]),17)
        self.assertEqual(self.storage.writes,18)
        self.assertEqual(receipt,self.archive())
        self.assertEqual(self.storage.writes,18)
        result=release.complete_set(self.storage,self.plan)
        self.assertEqual(1,result["selectedRooms"])
        self.assertEqual(480,result["coveredPairs"])
        self.storage.objects[receipt["files"][0]["key"]]=b"wrong"
        with self.assertRaisesRegex(ValueError,"readback differs"):
            release.complete_set(self.storage,self.plan)

    def test_wrong_geometry_checkpoint_or_missing_file_refused_before_write(self):
        proof=copy.deepcopy(self.scene)
        proof["room"]["floorZ"]=1
        with self.assertRaisesRegex(ValueError,"geometry differs"):
            release.archive(self.storage,self.plan,self.scene["id"],self.path,self.scene,proof,continuation=self.cont)
        bad=dict(self.cont,checkpointSha256="d"*64)
        with self.assertRaisesRegex(ValueError,"another checkpoint"):
            release.archive(self.storage,self.plan,self.scene["id"],self.path,self.scene,self.scene,continuation=bad)
        (self.path/"chair-chair-window.gif").unlink()
        with self.assertRaises(ValueError):
            self.archive()
        self.assertEqual(0,self.storage.writes)

    def test_missing_source_and_exact_replay_receipt(self):
        with self.assertRaisesRegex(ValueError,"cover selected"):
            release.freeze(self.selection,[])
        source=dict(self.source,renderSource="exact-replay-required",checkpoint=None)
        plan=release.freeze(self.selection,[source])
        cont={"kind":"exact-replay-required","placementSha256":source["nativePlacementSha256"]}
        with self.assertRaisesRegex(ValueError,"artifact identity missing"):
            release.validated_files(plan,self.scene["id"],self.path,self.scene,self.scene,continuation=cont)
        cont["replayArtifactSha256"]="d"*64
        self.assertEqual(17,len(release.validated_files(plan,self.scene["id"],self.path,self.scene,self.scene,
                                                     continuation=cont)["files"]))


if __name__=="__main__":
    unittest.main()

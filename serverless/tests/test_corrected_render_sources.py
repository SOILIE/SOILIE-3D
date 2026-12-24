import copy
import hashlib
import io
import json
import unittest
from unittest.mock import patch
import zipfile

from serverless.benchmark.stimuli import digest
from serverless.benchmark.render_checkpoint import canonical_hash, layout_evidence
from serverless.cloud_benchmark.corrected_render_sources import (
    bind_original, read_selected, selected_sources, verify_replayed_placement)
from serverless.cloud_benchmark.r2_direct_campaign import verify_archive


class RenderSourceTests(unittest.TestCase):
    def setUp(self):
        self.request = {"roomType":"bedroom","seed":123}
        self.scene = {"id":"soilie-bedroom-123","roomType":"bedroom","model":"soilie",
                      "units":"m","room":{"polygon":[[0,0],[2,0],[2,2]]},
                      "objects":[{"id":"bed","label":"bed","position":[0,0,0]}]}
        self.task = {"id":"local-bedroom-0000","request":self.request,"platform":"local"}
        self.plan = {"planSha256":"a"*64,"configuration":{"runtimeSnapshot":{"version":"1"}}}
        self.receipt = {"requestId":self.task["id"],"request":self.request,
                        "planSha256":"a"*64,"status":"complete","sha256":"b"*64}
        self.row = {"id":self.scene["id"],"status":"complete","stages":{"final":self.scene},
                    "generationSeconds":1,"selection":["bed"]}
        self.selected = {"sceneId":self.scene["id"],"sceneSha256":digest(self.scene),
                         "requestId":self.task["id"],"request":self.request,"platform":"local",
                         "planSha256":"a"*64,"sourceSha256":"b"*64}

    def test_exact_binding_and_replay(self):
        with patch("serverless.cloud_benchmark.corrected_outcomes.validate_artifact",return_value=self.row):
            source=bind_original(self.selected,self.task,self.plan,self.receipt,self.row,None)
            self.assertEqual("exact-replay-required",source["renderSource"])
            saved=bind_original(self.selected,self.task,self.plan,self.receipt,self.row,{"key":"verified"})
            self.assertEqual("verified-native-checkpoint",saved["renderSource"])
            with self.assertRaisesRegex(ValueError,"receipt differs"):
                bind_original(dict(self.selected,sourceSha256="c"*64),self.task,self.plan,self.receipt,self.row,None)
            with self.assertRaisesRegex(ValueError,"geometry differs"):
                bind_original(dict(self.selected,sceneSha256="c"*64),self.task,self.plan,self.receipt,self.row,None)
        with patch("serverless.cloud_benchmark.authoritative.validate_artifact",side_effect=lambda row,*_:row):
            self.assertTrue(verify_replayed_placement(source,self.task,self.plan,self.row))
            different=copy.deepcopy(self.row)
            different["stages"]["final"]["objects"][0]["position"][0]=1
            with self.assertRaisesRegex(ValueError,"geometry differs"):
                verify_replayed_placement(source,self.task,self.plan,different)
            with self.assertRaisesRegex(ValueError,"exact original request"):
                verify_replayed_placement(source,dict(self.task,id="other"),self.plan,self.row)

    def test_manifest_membership_and_identity(self):
        pair={"soilieScene":self.scene["id"],"soilieDigest":digest(self.scene),
              "platform":"local","requestId":self.task["id"],"roomType":"bedroom"}
        manifest={"completePairQuotas":True,"pairs":[dict(pair,pairId=str(i)) for i in range(480)],
                  "selectedOriginals":[self.selected]}
        manifest["selectionSha256"]=digest(manifest)
        self.assertEqual([self.selected],selected_sources(manifest))
        manifest["pairs"][0]["requestId"]="different"
        with self.assertRaisesRegex(ValueError,"digest differs"):
            selected_sources(manifest)
        manifest["selectionSha256"]=digest({k:v for k,v in manifest.items() if k!="selectionSha256"})
        with self.assertRaisesRegex(ValueError,"pair original identity"):
            selected_sources(manifest)

    def test_only_selected_cloud_success_read_and_bound(self):
        task=dict(self.task,id="lambda-bedroom-0000",platform="lambda")
        row=dict(self.row,awsRequestId="native-one",functionVersion="8")
        raw=json.dumps(row).encode()
        source=dict(self.selected,platform="lambda",requestId=task["id"],
                    sourceSha256=hashlib.sha256(raw).hexdigest())
        intent={"requestId":task["id"],"request":self.request,"attemptId":"native",
                "resultKey":"original.json"}
        receipt={**self.receipt,"attemptId":"native","resultKey":"original.json",
                 "awsRequestId":"native-one","sha256":source["sourceSha256"]}
        plan={**self.plan,"requests":[task],"renderCandidates":{}}
        with (patch("serverless.cloud_benchmark.corrected_render_sources.selected_sources",return_value=[source]),
              patch("serverless.cloud_benchmark.r2_direct_campaign.load_plan",return_value=plan),
              patch("serverless.cloud_benchmark.r2_observer_recovery.read_ledger",return_value=({},{})),
              patch("serverless.cloud_benchmark.r2_observer_recovery.retained_geometry_rows",return_value={}),
              patch("serverless.cloud_benchmark.r2_observer_recovery.accepted_rows",return_value={task["id"]:(intent,receipt)}),
              patch("serverless.cloud_benchmark.r2_observer_recovery.timed_out_rows",return_value={}),
              patch("serverless.cloud_benchmark.r2_direct_campaign.get_bytes",return_value=raw) as get,
              patch("serverless.cloud_benchmark.corrected_outcomes.validate_artifact",return_value=row)):
            result=list(read_selected({},local_root=None,storage=None))
            self.assertEqual("exact-replay-required",result[0]["renderSource"])
            get.assert_called_once_with(None,"original.json")

    def test_only_selected_local_success_uses_verified_archive(self):
        plan={**self.plan,"requests":[self.task]}
        with (patch("serverless.cloud_benchmark.corrected_render_sources.selected_sources",return_value=[self.selected]),
              patch("serverless.cloud_benchmark.authoritative.load_plan",return_value=plan),
              patch("serverless.cloud_benchmark.local_r2_evidence.selected",return_value=True),
              patch("serverless.cloud_benchmark.authoritative.attempt_rows",return_value=[self.receipt]),
              patch("serverless.cloud_benchmark.authoritative.verify_attempt_evidence",return_value=self.row) as get,
              patch("serverless.cloud_benchmark.corrected_outcomes.validate_artifact",return_value=self.row)):
            result=list(read_selected({},local_root="root",storage="private-storage"))
            self.assertEqual("exact-replay-required",result[0]["renderSource"])
            get.assert_called_once_with("root",self.receipt,plan,client="private-storage")

    def test_cloud_archive_binds_original_not_just_internal_consistency(self):
        files={name:b"fixture" for name in ("placed-scene.blend","placed-scene.json","request.json",
                 "selection.json","input.json","capture.json","worker.json","process.log")}
        for name,value in {"placed-scene.json":{"schemaVersion":1,"placementSha256":canonical_hash(layout_evidence(self.scene))},
                           "request.json":self.request,"selection.json":{"objects":["bed"]},
                           "capture.json":{"stages":{"final":self.scene}}}.items():
            files[name]=json.dumps(value).encode()
        manifest=[{"file":k,"sha256":hashlib.sha256(v).hexdigest(),"bytes":len(v)} for k,v in files.items()]
        buf=io.BytesIO()
        with zipfile.ZipFile(buf,"w") as z:
            for k,v in files.items(): z.writestr(k,v)
            z.writestr("bundle-manifest.json",json.dumps(manifest))
        raw=buf.getvalue()
        archive={"key":"exact.zip","bytes":len(raw),"sha256":hashlib.sha256(raw).hexdigest(),"files":manifest}
        with patch("serverless.cloud_benchmark.r2_direct_campaign.get_bytes",return_value=raw):
            verify_archive(None,archive,"exact.zip",original=self.row,request=self.request)
            altered=copy.deepcopy(self.row)
            altered["stages"]["final"]["objects"][0]["position"][0]=1
            with self.assertRaisesRegex(ValueError,"selected original"):
                verify_archive(None,archive,"exact.zip",original=altered,request=self.request)
            with self.assertRaisesRegex(ValueError,"selected original"):
                verify_archive(None,archive,"exact.zip",original=self.row,request={"seed":456})


if __name__ == "__main__":
    unittest.main()

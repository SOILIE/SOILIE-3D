import base64
import copy
import hashlib
import io
import json
import unittest

from serverless.benchmark.stimuli import digest
from serverless.cloud_benchmark import corrected_visual_receipts as receipts
from serverless.cloud_benchmark.r2_direct_contract import PREFIX, R2_BUCKET, R2_HOST
from serverless.tests import test_corrected_visual_shards as fixture
from serverless.tests.test_corrected_render_release import Storage


class SelectedReceiptTests(unittest.TestCase):
    def setUp(self):
        native = fixture.SelectedShardsTests()
        native.setUp()
        self.addCleanup(native.doCleanups)
        self.plan = copy.deepcopy(native.plan)
        self.sid = native.sid
        source = self.plan["sources"][0]
        source["checkpoint"]["key"] = f"{PREFIX}/attempts/{'a'*64}/{self.sid}/{'b'*32}.zip"
        self.plan.pop("renderPlanSha256")
        self.plan["renderPlanSha256"] = digest(self.plan)
        self.intent = receipts.make_intent(self.plan,self.sid,14,[0,1,2,3])
        self.storage = Storage()
        self.meta = {"Code":{"ResolvedImageUri":receipts.IMAGE_URI},
                     "Configuration":{"FunctionArn":receipts.FUNCTION_ARN,
                                      "Version":"8","Timeout":900,"MemorySize":3008,
                                      "EphemeralStorage":{"Size":1024},"Architectures":["x86_64"]}}
        self.aws = "01234567-1234-1234-1234-123456789abc"
        self.raw = b"synthetic native shard fixture, not real visuals"
        self.body = {"key":self.intent["key"],"sha256":hashlib.sha256(self.raw).hexdigest(),
                     "bytes":len(self.raw),"frames":[0,1,2,3],"awsRequestId":self.aws}

    def result(self, body=None, *, aws=None, version="8", error=False):
        id = aws or self.aws
        log = f"START RequestId: {id} Version: 8\nEND RequestId: {id}\nREPORT RequestId: {id} Billed Duration: 1234 ms\n"
        return {"StatusCode":200,"ExecutedVersion":version,"FunctionError":error,
                "LogResult":base64.b64encode(log.encode()).decode(),
                "Payload":io.BytesIO(json.dumps(self.body if body is None else body).encode())}

    def prepare(self):
        receipts.record_new_intent(self.storage,self.plan,self.intent)
        self.storage.objects[self.intent["key"]] = self.raw

    def test_exact_scoped_event_and_deterministic_intent(self):
        def url(key,signed):
            return f"https://{R2_HOST}/{R2_BUCKET}/{key}?X-Amz-Algorithm=AWS4-HMAC-SHA256&X-Amz-Signature=fixture&X-Amz-SignedHeaders={signed}&X-Amz-Expires=1200"
        event=receipts.event_for(self.plan,self.intent,
                                 checkpoint_url=url(self.intent["checkpoint"]["key"],"host"),
                                 upload_url=url(self.intent["key"],"content-type;host;if-none-match"))
        self.assertEqual([0,1,2,3],event["visualShard"]["frames"])
        self.assertEqual(self.intent,receipts.make_intent(self.plan,self.sid,14,[0,1,2,3]))
        with self.assertRaises(ValueError):
            receipts.make_intent(self.plan,self.sid,14,[1,2,3,4])
        with self.assertRaises(ValueError):
            receipts.event_for(self.plan,self.intent,checkpoint_url=url(self.intent["checkpoint"]["key"],"host"),
                               upload_url=url(self.intent["checkpoint"]["key"],"content-type;host;if-none-match"))

    def test_bind_exact_provider_readback_and_never_replay_intent(self):
        self.prepare()
        with self.assertRaisesRegex(ValueError,"reconcile, never replay"):
            receipts.record_new_intent(self.storage,self.plan,self.intent)
        r=receipts.settle_response(self.storage,self.plan,self.intent,self.result(),metadata=self.meta)
        self.assertEqual("8",r["executedVersion"])
        self.assertEqual(1.234,r["billedSeconds"])
        self.assertEqual(self.aws,r["awsRequestId"])
        self.assertEqual(r,receipts.settle_response(self.storage,self.plan,self.intent,self.result(),metadata=self.meta))

    def test_unverified_response_not_archived(self):
        self.prepare()
        wrong = copy.deepcopy(self.meta)
        wrong["Code"]["ResolvedImageUri"] = "wrong"
        for response, meta in ((self.result(version="7"),self.meta),
                               (self.result(error=True),self.meta),
                               (self.result(),wrong),
                               (self.result(dict(self.body,frames=[1])),self.meta),
                               (self.result(dict(self.body,sha256="f"*64)),self.meta),
                               (self.result(aws="01234567-1234-1234-1234-123456789abd"),self.meta)):
            with self.assertRaises(ValueError):
                receipts.settle_response(self.storage,self.plan,self.intent,response,metadata=meta)
        self.assertNotIn(receipts.ledger_key(self.intent,"receipt"),self.storage.objects)

    def test_missing_or_changed_intent_blocks_settlement(self):
        self.storage.objects[self.intent["key"]] = self.raw
        with self.assertRaises(KeyError):
            receipts.settle_response(self.storage,self.plan,self.intent,self.result(),metadata=self.meta)
        receipts.record_new_intent(self.storage,self.plan,self.intent)
        self.storage.objects[receipts.ledger_key(self.intent,"intent")] = b"different"
        with self.assertRaises(ValueError):
            receipts.settle_response(self.storage,self.plan,self.intent,self.result(),metadata=self.meta)


if __name__ == "__main__":
    unittest.main()

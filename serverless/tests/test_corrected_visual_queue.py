import copy
from contextlib import contextmanager
import io
import json
import unittest

from serverless.benchmark.stimuli import digest
from serverless.cloud_benchmark import corrected_visual_queue as queue
from serverless.cloud_benchmark import corrected_visual_receipts as receipts
from serverless.tests import test_corrected_visual_receipts as fixture


class Missing(Exception):
    response={"Error":{"Code":"NoSuchKey"}}


class SelectedQueueTests(unittest.TestCase):
    def setUp(self):
        f=fixture.SelectedReceiptTests()
        f.setUp()
        self.addCleanup(f.doCleanups)
        self.plan=f.plan
        self.sid=f.sid
        self.storage=f.storage
        # Test fixture's original checkpoint is a tiny synthetic archive and
        # can be retrieved from its original directory without production I/O.
        original=fixture.fixture.SelectedShardsTests()
        original.setUp()
        self.addCleanup(original.doCleanups)
        self.cp=original.cp
        source=self.plan["sources"][0]
        # Same fixture geometry and canonical request; bind actual bytes.
        source["checkpoint"]["sha256"],source["checkpoint"]["bytes"]=queue.digest_file(self.cp)
        self.plan.pop("renderPlanSha256")
        self.plan["renderPlanSha256"]=digest(self.plan)
        @contextmanager
        def reader(s):
            self.assertEqual(self.sid,s["sceneId"])
            yield self.cp
        self.reader=reader
        self.q=queue.freeze_queue(self.plan,self.reader)
        self.get=self.storage.get_object
        def get_object(**kwargs):
            try:return self.get(**kwargs)
            except KeyError:raise Missing() from None
        self.storage.get_object=get_object
        self.rate={"schemaVersion":1,"currency":"USD","region":receipts.REGION,"architecture":"x86_64",
                   "sourceUrl":"https://example.invalid/fixture","retrievedAt":"2026-12-24T00:00:00Z",
                   "computeGBSecondUSD":0.000016667,"requestUSD":0.0000002,"ephemeralGBSecondUSD":0.0000000309}

    def test_frozen_checkpoint_shots_and_no_substitution(self):
        self.assertEqual(4,len(self.q["intents"]))
        self.assertEqual([[0,1,2,3],[4,5,6,7],[8,9,10,11],[12,13]],[r["frames"] for r in self.q["intents"]])
        self.assertEqual(self.q["intents"],queue.verify_queue(self.plan,self.q))
        bad=copy.deepcopy(self.q);bad["intents"].pop()
        bad.pop("queueSha256");bad["queueSha256"]=digest(bad)
        with self.assertRaisesRegex(ValueError,"partition"):
            queue.verify_queue(self.plan,bad)
        self.cp.write_bytes(b"wrong")
        with self.assertRaisesRegex(ValueError,"archive differs"):
            queue.freeze_queue(self.plan,self.reader)

    def test_uncertain_paid_intent_refuses_new_batch(self):
        state=queue.reconcile_queue(self.storage,self.plan,self.q)
        self.assertEqual(4,len(state["pending"]))
        self.assertEqual(4,len(queue.admission(state,rate_card=self.rate,verified_original_spend_usd=7.42)["batch"]))
        i=self.q["intents"][0]
        receipts.record_new_intent(self.storage,self.plan,i)
        state=queue.reconcile_queue(self.storage,self.plan,self.q)
        self.assertEqual([i],state["uncertain"])
        with self.assertRaisesRegex(ValueError,"never dispatch"):
            queue.admission(state,rate_card=self.rate,verified_original_spend_usd=7.42)

    def test_settled_receipt_readback_and_no_duplicate_dispatch(self):
        i=self.q["intents"][0]
        receipts.record_new_intent(self.storage,self.plan,i)
        raw=b"synthetic fixture"
        self.storage.objects[i["key"]]=raw
        import hashlib,base64
        aws="01234567-1234-1234-1234-123456789abc"
        body={"key":i["key"],"sha256":hashlib.sha256(raw).hexdigest(),"bytes":len(raw),"frames":i["frames"],"awsRequestId":aws}
        log=f"START RequestId: {aws}\nEND RequestId: {aws}\nREPORT RequestId: {aws} Billed Duration: 1000 ms\n"
        metadata={"Code":{"ResolvedImageUri":receipts.IMAGE_URI},"Configuration":{"FunctionArn":receipts.FUNCTION_ARN,"Version":"8","Timeout":900,"MemorySize":3008,"EphemeralStorage":{"Size":1024},"Architectures":["x86_64"]}}
        response={"StatusCode":200,"ExecutedVersion":"8","LogResult":base64.b64encode(log.encode()).decode(),"Payload":io.BytesIO(json.dumps(body).encode())}
        r=receipts.settle_response(self.storage,self.plan,i,response,metadata=metadata)
        state=queue.reconcile_queue(self.storage,self.plan,self.q)
        self.assertEqual([r],state["settled"])
        self.assertEqual(3,len(state["pending"]))
        self.storage.objects[i["key"]]=b"corrupt"
        with self.assertRaises(ValueError):
            queue.reconcile_queue(self.storage,self.plan,self.q)

    def test_budget_bound_no_increase_or_selection_change(self):
        s=queue.reconcile_queue(self.storage,self.plan,self.q)
        quote=queue.admission(s,rate_card=self.rate,verified_original_spend_usd=23.99,max_batch=1)
        self.assertEqual([],quote["batch"]);self.assertTrue(quote["budgetExhausted"])
        self.assertEqual(4,len(s["pending"]))
        for kwargs in ({"budget_usd":25.01},{"verified_original_spend_usd":-1},{"max_batch":7}):
            inputs={"verified_original_spend_usd":7.42,**kwargs}
            with self.assertRaises(ValueError):
                queue.admission(s,rate_card=self.rate,**inputs)


if __name__=="__main__":
    unittest.main()

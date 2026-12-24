import hashlib
import json
import unittest
from unittest.mock import patch

from serverless.cloud_benchmark import r2_observer_recovery as recovery


class RetainedGeometryTests(unittest.TestCase):
    def setUp(self):
        self.rid = "lambda-living_room-0705"
        self.reason = "Mesh-facing solver repeated a geometric state: [('coffee_table', 'dining_table')]"
        self.key = "fixture/ledger/0705"
        self.intent = {"planSha256": recovery.PLAN, "requestId": self.rid, "resultKey": "fixture/result"}
        self.row = {"status": "failed", "errorCode": "GENERATION_FAILED",
                    "errorTrace": "Traceback\nRuntimeError: " + self.reason,
                    "functionVersion": "8", "awsRequestId": "fixture-invocation"}
        self.raw = json.dumps(self.row).encode()
        self.receipt = {"status": "failed", "modelFailure": self.reason,
                        "sha256": hashlib.sha256(self.raw).hexdigest(),
                        "resultKey": "fixture/result", "awsRequestId": "fixture-invocation",
                        "billedSeconds": 89.356}
        self.plan = {"requests": [{"id": self.rid}]}

    def verify(self):
        with patch.object(recovery.c, "get_bytes", return_value=self.raw), patch.object(
                recovery.c.auth, "validate_artifact", return_value=self.row):
            return recovery.retained_geometry_rows(None, self.plan,
                {self.key: self.intent}, {self.key: self.receipt})

    def test_known_geometry_is_retained_not_scored(self):
        self.assertTrue(recovery.is_native_geometry_refusal(self.receipt))
        self.assertEqual(set(self.verify()), {self.rid})

    def test_unknown_failure_is_not_retained(self):
        self.receipt["modelFailure"] = "unexpected infrastructure error"
        self.assertFalse(recovery.is_native_geometry_refusal(self.receipt))
        self.assertEqual(self.verify(), {})

    def test_digest_mismatch_refused(self):
        self.receipt["sha256"] = "0" * 64
        with self.assertRaisesRegex(ValueError, "digest differs"):
            self.verify()

    def test_inconsistent_failure_trace_refused(self):
        self.row["errorTrace"] = "RuntimeError: unrelated"
        with self.assertRaisesRegex(ValueError, "does not reconcile"):
            self.verify()


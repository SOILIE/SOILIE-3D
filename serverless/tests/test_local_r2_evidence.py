import hashlib
import io
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from serverless.cloud_benchmark import local_r2_evidence as archive
from serverless.cloud_benchmark.evidence_store import archive_attempt, load_artifact, recover_artifact_identity
from serverless.cloud_benchmark.authoritative import local_archive_client, verify_attempt_evidence


class Precondition(Exception):
    response = {"Error": {"Code": "PreconditionFailed"}}


class Storage:
    def __init__(self):
        self.objects = {}
        self.puts = 0

    def put_object(self, **request):
        assert request["Bucket"] == archive.R2_BUCKET
        assert request["IfNoneMatch"] == "*"
        key = request["Key"]
        self.puts += 1
        if key in self.objects:
            raise Precondition()
        self.objects[key] = request["Body"].read() if hasattr(request["Body"], "read") else request["Body"]

    def get_object(self, *, Bucket, Key):
        assert Bucket == archive.R2_BUCKET
        return {"Body": io.BytesIO(self.objects[Key])}


class LocalR2Tests(unittest.TestCase):
    def setUp(self):
        self.tmp = TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.plan = {"configuration": {"privateR2Local": dict(archive.CONFIG)},
                     "mixedAllocationSha256": "b"*64, "planSha256": "a"*64,
                     "platforms": ["local"], "phase": "authoritative", "renderCandidates": {}}
        self.raw = b'{ "status": "complete", "original": true }'
        self.attempt = {"planSha256": self.plan["planSha256"], "requestId": "local-bedroom-0000",
                        "attempt": 1, "status": "complete", "sha256": hashlib.sha256(self.raw).hexdigest(),
                        "artifact": "attempts/local-bedroom-0000/0001/attempt-00000.json"}
        self.path = self.root/self.attempt["artifact"]
        self.path.parent.mkdir(parents=True)
        self.path.write_bytes(self.raw)
        self.storage = Storage()

    def test_personal_binding_and_legacy_dispatch_refusal(self):
        self.assertEqual('soilie3d-research-checkpoints', archive.bucket_for(self.plan))
        args = SimpleNamespace(r2_credential_file=Path('personal.json'))
        with patch('serverless.cloud_benchmark.local_candidate_plan.validate_local'), patch(
                'serverless.cloud_benchmark.research_storage.personal_archive_client',
                return_value=self.storage) as personal:
            self.assertIs(self.storage, local_archive_client(args, self.plan))
            personal.assert_called_once_with(args.r2_credential_file)
            self.plan['configuration']['privateR2Local'] = dict(archive.LEGACY_CONFIG)
            with self.assertRaisesRegex(ValueError, 'Legacy HMS'):
                local_archive_client(args, self.plan)
            self.assertEqual(1, personal.call_count)

    def test_original_private_roundtrip_and_crash_recovery(self):
        key = archive.key_for(self.plan, self.attempt)
        receipt = archive_attempt(self.root, self.attempt, self.plan, client=self.storage)
        self.assertEqual([], receipt["publicArtifacts"])
        self.assertEqual(self.raw, self.storage.objects[key])
        self.assertFalse(self.path.exists())
        self.assertEqual(json.loads(self.raw), verify_attempt_evidence(
            self.root, self.attempt, self.plan, client=self.storage))
        recovered = {key: value for key, value in self.attempt.items()
                     if key not in ("artifact", "sha256", "remoteEvidence")}
        self.assertTrue(recover_artifact_identity(self.root, recovered, self.plan, self.path))
        self.assertEqual(self.attempt["sha256"], recovered["sha256"])
        self.assertEqual(receipt, archive_attempt(self.root, recovered, self.plan, client=self.storage))
        self.assertEqual(1, self.storage.puts)
        self.assertEqual(self.attempt["remoteEvidence"], recovered["remoteEvidence"])

    def test_matching_immutable_precondition_and_mismatch_preserves_local(self):
        key = archive.key_for(self.plan, self.attempt)
        self.storage.objects[key] = b"wrong bytes"
        with self.assertRaisesRegex(ValueError, "differs"):
            archive_attempt(self.root, self.attempt, self.plan, client=self.storage)
        self.assertEqual(self.raw, self.path.read_bytes())
        self.assertFalse(self.path.with_name(self.path.name + ".remote.json").exists())
        self.storage.objects[key] = self.raw
        archive_attempt(self.root, self.attempt, self.plan, client=self.storage)
        self.assertFalse(self.path.exists())
        self.storage.objects[key] = b"x"*len(self.raw)
        with self.assertRaisesRegex(ValueError, "checksum"):
            load_artifact(self.root, self.attempt, self.plan, client=self.storage)

    def test_wrong_scope_path_or_missing_storage_stops_before_eviction(self):
        invalid = dict(self.attempt, requestId="lambda-bedroom-0000")
        with self.assertRaises(ValueError):
            archive.key_for(self.plan, invalid)
        with self.assertRaises(ValueError):
            archive_attempt(self.root, dict(self.attempt, artifact="../wrong.json"), self.plan,
                            client=self.storage)
        with self.assertRaises(ValueError):
            archive_attempt(self.root, self.attempt, self.plan)
        self.assertTrue(self.path.exists())
        self.assertEqual(0, self.storage.puts)
        with self.assertRaisesRegex(ValueError, "private R2"):
            local_archive_client(SimpleNamespace(), self.plan)
        with self.assertRaisesRegex(ValueError, "receipt"):
            verify_attempt_evidence(self.root, self.attempt, self.plan, client=self.storage)


if __name__ == "__main__":
    unittest.main()

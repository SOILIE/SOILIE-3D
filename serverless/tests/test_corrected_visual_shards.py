import copy
import hashlib
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
import zipfile

from serverless.benchmark.publish_comparison import attach_front_directions
from serverless.benchmark.render_checkpoint import canonical_hash, layout_evidence
from serverless.benchmark.stimuli import digest
from serverless.cloud_benchmark.corrected_render_release import freeze
from serverless.cloud_benchmark import corrected_visual_shards as shard
from serverless.tests.test_render_bundle import bundle


class SelectedShardsTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        output = self.root / "fixture"
        output.mkdir()
        scene = bundle(output)
        scene.update(id="soilie-bedroom-123", model="soilie", roomType="bedroom", units="m")
        self.sid = scene["id"]
        self.runtime = self.root / "runtime"
        (self.runtime / "modules").mkdir(parents=True)
        files = {}
        for name in ("prepare_data", "working_combos", "png2gif"):
            p = self.runtime / "modules" / f"{name}.py"
            p.write_text("# frozen module")
            files[f"modules/{name}.py"] = shard.digest_file(p)[0]
        self.snapshot = {"version": "1", "files": files}
        req = {"roomType": "bedroom", "seed": 123, "objectCount": 3}
        native = canonical_hash(layout_evidence(scene))
        self.cpdir = self.root / "cp"
        self.cpdir.mkdir()
        evidence = {"placed-scene.json": {"inputs": {"a": {}, "b": {}, "c": {}}, "placementSha256": native},
                    "capture.json": {"stages": {"final": scene}}, "request.json": req}
        self.cp = self.root / "checkpoint.zip"
        with zipfile.ZipFile(self.cp, "w") as z:
            for name, value in evidence.items():
                raw = json.dumps(value).encode()
                (self.cpdir / name).write_bytes(raw)
                z.writestr(name, raw)
        cp_hash, cp_size = shard.digest_file(self.cp)
        original = {"sceneId": self.sid, "sceneSha256": digest(attach_front_directions(copy.deepcopy(scene))),
                    "requestId": "lambda-bedroom-0001", "request": req, "platform": "lambda",
                    "planSha256": "a" * 64, "sourceSha256": "b" * 64}
        pair = {"soilieScene": self.sid, "soilieDigest": original["sceneSha256"], "platform": "lambda",
                "requestId": original["requestId"], "roomType": "bedroom"}
        selection = {"completePairQuotas": True, "pairs": [dict(pair, pairId=str(i)) for i in range(480)],
                     "selectedOriginals": [original]}
        selection["selectionSha256"] = digest(selection)
        checkpoint = {"key": "original.zip", "sha256": cp_hash, "bytes": cp_size}
        source = dict(original, nativePlacementSha256=native, renderSource="verified-native-checkpoint",
                      checkpoint=checkpoint, runtimeSnapshot=self.snapshot)
        self.plan = freeze(selection, [source])
        self.shards = []
        for i, frames in enumerate(shard.shot_batches(14)):
            prefix = "chair-chair-window"
            fn = {"01_birds_eye_view.png" if idx == 0 else "02_birds_eye_view.png" if idx == 13
                  else f"{prefix}_{idx:04d}.png" for idx in frames}
            files = {n: (output / n).read_bytes() for n in fn}
            result = {"status": "success", "filename": prefix, "totalShots": 14,
                      "renderedFrameIndices": frames}
            files.update({"render-result.json": json.dumps(result).encode(),
                          "00_blender_inputs.json": b"{}", "render-shard.log": b"log"})
            aws = f"00000000-0000-0000-0000-{i:012x}"
            manifest = {"schemaVersion": 1, "checkpointSha256": cp_hash, "placementSha256": native,
                        "frames": frames, "totalShots": 14, "awsRequestId": aws,
                        "files": [{"file": n, "sha256": hashlib.sha256(raw).hexdigest(), "bytes": len(raw)}
                                  for n, raw in files.items()]}
            path = self.root / f"shard-{i}.zip"
            with zipfile.ZipFile(path, "w") as z:
                for n, raw in files.items():
                    z.writestr(n, raw)
                z.writestr("visual-shard-manifest.json", json.dumps(manifest))
            sha, size = shard.digest_file(path)
            receipt = {"renderPlanSha256": self.plan["renderPlanSha256"], "requestId": original["requestId"],
                       "function": shard.FUNCTION, "imageDigest": shard.IMAGE_DIGEST, "executedVersion": "8",
                       "runtimeSnapshot": self.snapshot, "checkpointSha256": cp_hash, "sha256": sha,
                       "bytes": size, "frames": frames, "awsRequestId": aws,
                       "key": f"{shard.PREFIX}/attempts/{self.plan['renderPlanSha256']}/{self.sid}/{i:032x}.zip"}
            self.shards.append((path, receipt))

    def verify(self, rows=None):
        return shard.verify_batch(self.plan, self.sid, self.cp, self.cpdir,
                                  self.shards if rows is None else rows, runtime_snapshot=self.snapshot)

    def test_exact_original_batch_uses_existing_assembler(self):
        self.assertEqual(self.verify(), [x[0] for x in self.shards])
        with patch.object(shard, "combine", return_value="assembled") as combine:
            self.assertEqual(shard.assemble(self.plan, self.sid, self.cp, self.cpdir, self.shards,
                                           runtime_snapshot=self.snapshot, runtime=self.runtime, work="work"), "assembled")
            combine.assert_called_once()
        (self.runtime / "modules" / "png2gif.py").write_text("changed")
        with self.assertRaisesRegex(ValueError, "animation runtime differs"):
            shard.verify_assembly_runtime(self.runtime, self.snapshot)

    def test_incomplete_duplicate_or_wrong_provider_refused(self):
        for rows in (self.shards[:-1], self.shards + self.shards[:1]):
            with self.assertRaises(ValueError):
                self.verify(rows)
        for key, bad in (("executedVersion", "7"), ("awsRequestId", "00000000-0000-0000-0000-000000000099"),
                         ("sha256", "f" * 64), ("checkpointSha256", "f" * 64)):
            rows = copy.deepcopy(self.shards)
            rows[0][1][key] = bad
            with self.assertRaises(ValueError):
                self.verify(rows)

    def test_checkpoint_extract_and_runtime_must_match(self):
        with self.assertRaisesRegex(ValueError, "runtime differs"):
            shard.verify_batch(self.plan, self.sid, self.cp, self.cpdir, self.shards,
                               runtime_snapshot={"version": "wrong"})
        (self.cpdir / "request.json").write_text("{}")
        with self.assertRaisesRegex(ValueError, "Extracted checkpoint"):
            self.verify()


if __name__ == "__main__":
    unittest.main()

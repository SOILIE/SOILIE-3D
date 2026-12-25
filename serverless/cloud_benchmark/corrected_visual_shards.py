"""Validate exact selected-room Lambda shard receipts before native assembly.

Caller supplies provider-verified receipts and one verified original checkpoint,
in disposable cloud scratch. This module never dispatches or transfers data.
"""
import hashlib
import json
from pathlib import Path
import re
import sys
import zipfile

from serverless.benchmark.join_visual_shards import combine
from serverless.benchmark.render_checkpoint import canonical_hash, layout_evidence
from serverless.cloud_benchmark.corrected_render_release import verify_plan
from serverless.cloud_benchmark.r2_direct_contract import PREFIX
from serverless.cloud_benchmark.visual_shard import MAX_SHARD_FRAMES, digest_file

FUNCTION = "soilie3d-benchmark-temporary:8"
IMAGE_DIGEST = "sha256:d84cfa5fc8c170d7befb4270df81a8109c7fa524c3f2ac206eae33195ec165b9"
MAX_SHARD_BYTES = 200 * 1024 * 1024
HEX = re.compile(r"[0-9a-f]{64}")
AWS_ID = re.compile(r"[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}")


def shot_batches(total):
    if type(total) is not int or total < 6 or total > 130 or (total - 2) % 4:
        raise ValueError("Invalid native shot count")
    return [list(range(i, min(i + MAX_SHARD_FRAMES, total)))
            for i in range(0, total, MAX_SHARD_FRAMES)]


def verify_batch(plan, scene_id, checkpoint_path, checkpoint_dir, shards, *, runtime_snapshot):
    """Bind original archive bytes, native state, exact per-shard provider receipts and PNGs."""
    source = verify_plan(plan)[scene_id]
    if source["platform"] != "lambda" or source["renderSource"] != "verified-native-checkpoint":
        raise ValueError("Require original verified Lambda checkpoint; replay/local continuation is separate")
    cp = source["checkpoint"]
    checkpoint_path = Path(checkpoint_path)
    checkpoint_dir = Path(checkpoint_dir)
    if runtime_snapshot != source["runtimeSnapshot"] or digest_file(checkpoint_path) != (cp["sha256"], cp["bytes"]):
        raise ValueError("Original checkpoint/runtime differs")
    with zipfile.ZipFile(checkpoint_path) as z:
        if len(z.namelist()) != len(set(z.namelist())):
            raise ValueError("Duplicate checkpoint members")
        for name in ("placed-scene.json", "capture.json", "request.json"):
            if z.read(name) != (checkpoint_dir / name).read_bytes():
                raise ValueError("Extracted checkpoint evidence differs")
    state = json.loads((checkpoint_dir / "placed-scene.json").read_bytes())
    capture = json.loads((checkpoint_dir / "capture.json").read_bytes())
    if (json.loads((checkpoint_dir / "request.json").read_bytes()) != source["request"]
            or state["placementSha256"] != source["nativePlacementSha256"]
            or canonical_hash(layout_evidence(capture["stages"]["final"])) != state["placementSha256"]):
        raise ValueError("Checkpoint request/native placement differs")
    total = 4 * len(state["inputs"]) + 2
    expected = {tuple(x) for x in shot_batches(total)}
    seen, keys, aws_ids, paths = set(), set(), set(), []
    base, inputs = None, None
    for path, r in shards:
        path = Path(path)
        identity = { "renderPlanSha256": plan["renderPlanSha256"], "requestId": source["requestId"],
                     "function": FUNCTION, "imageDigest": IMAGE_DIGEST, "executedVersion": "8",
                     "runtimeSnapshot": runtime_snapshot, "checkpointSha256": cp["sha256"] }
        if any(r.get(k) != v for k, v in identity.items()):
            raise ValueError("Shard provider identity differs")
        frames = r["frames"]
        if (not isinstance(frames,list) or any(type(i) is not int for i in frames)
                or tuple(frames) not in expected or tuple(frames) in seen):
            raise ValueError("Shard frames overlap or differ from frozen batch")
        keyroot = f"{PREFIX}/attempts/{plan['renderPlanSha256']}/{scene_id}/"
        if (not re.fullmatch(re.escape(keyroot) + r"[0-9a-f]{32}\.zip", r["key"])
                or r["key"] == cp["key"] or r["key"] in keys
                or not AWS_ID.fullmatch(r["awsRequestId"]) or r["awsRequestId"] in aws_ids
                or not HEX.fullmatch(r["sha256"]) or type(r["bytes"]) is not int
                or not 0 < r["bytes"] <= MAX_SHARD_BYTES
                or digest_file(path) != (r["sha256"], r["bytes"])):
            raise ValueError("Shard archive/provider receipt differs")
        with zipfile.ZipFile(path) as z:
            names = z.namelist()
            if len(names) != len(set(names)) or sum(x.file_size for x in z.infolist()) > MAX_SHARD_BYTES:
                raise ValueError("Invalid shard archive members")
            m = json.loads(z.read("visual-shard-manifest.json"))
            if (m.get("schemaVersion") != 1 or m["checkpointSha256"] != cp["sha256"]
                    or m["placementSha256"] != source["nativePlacementSha256"]
                    or m["frames"] != frames or m["totalShots"] != total
                    or m["awsRequestId"] != r["awsRequestId"]):
                raise ValueError("Shard native manifest differs")
            result = json.loads(z.read("render-result.json"))
            if (result.get("status") != "success" or result.pop("renderedFrameIndices") != frames
                    or result["totalShots"] != total or "path" in result):
                raise ValueError("Native render result differs")
            prefix = result["filename"]
            if not re.fullmatch(r"[A-Za-z0-9_.-]+", prefix) or prefix in (".", ".."):
                raise ValueError("Invalid shard render name")
            png = {"01_birds_eye_view.png" if i == 0 else "02_birds_eye_view.png" if i == total-1
                   else f"{prefix}_{i:04d}.png" for i in frames}
            components = png | {"render-result.json", "render-shard.log", "00_blender_inputs.json"}
            if set(names) != components | {"visual-shard-manifest.json"} or len(m["files"]) != len(components) or {x["file"] for x in m["files"]} != components:
                raise ValueError("Shard component membership differs")
            for row in m["files"]:
                h, size = hashlib.sha256(), 0
                with z.open(row["file"]) as stream:
                    for block in iter(lambda: stream.read(1024 * 1024), b""):
                        h.update(block)
                        size += len(block)
                if (h.hexdigest(), size) != (row["sha256"], row["bytes"]):
                    raise ValueError("Shard component digest differs")
            raw_inputs = z.read("00_blender_inputs.json")
            if base is None:
                base, inputs = result, raw_inputs
            if result != base or raw_inputs != inputs:
                raise ValueError("Native result/inputs disagree between shards")
        seen.add(tuple(frames))
        keys.add(r["key"])
        aws_ids.add(r["awsRequestId"])
        paths.append(path)
    if seen != expected:
        raise ValueError("Native shard batch incomplete")
    return paths


def verify_assembly_runtime(runtime, snapshot):
    """The GIF builder and its original imports must come from the frozen model."""
    runtime = Path(runtime).resolve()
    files = snapshot.get("files", {})
    for module in ("prepare_data", "working_combos", "png2gif"):
        relative = f"modules/{module}.py"
        path = runtime / relative
        if (not path.is_file() or not path.resolve().is_relative_to(runtime)
                or digest_file(path)[0] != files.get(relative)):
            raise ValueError("Original animation runtime differs")
        loaded = sys.modules.get(f"modules.{module}")
        if loaded is not None and Path(loaded.__file__).resolve() != path.resolve():
            raise ValueError("Different animation module already loaded")


def assemble(plan, scene_id, checkpoint_path, checkpoint_dir, shards, *, runtime_snapshot, runtime, work):
    """Only validated genuine native shots enter the existing GIF/CSV assembler."""
    paths = verify_batch(plan, scene_id, checkpoint_path, checkpoint_dir, shards,
                         runtime_snapshot=runtime_snapshot)
    verify_assembly_runtime(runtime, runtime_snapshot)
    return combine(paths, checkpoint_dir, runtime, work)

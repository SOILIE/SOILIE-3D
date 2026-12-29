"""Private immutable original local-half evidence in the existing research R2 bucket.

The controller supplies the already authorized storage client. No worker receives
credentials, no object is public, and no local scene is evicted before exact
readback plus the durable recovery sidecar.
"""
import hashlib
import json
from pathlib import Path
import re

from serverless.cloud_benchmark.checkpoint import write_json
from serverless.cloud_benchmark.r2_direct_contract import PREFIX, R2_BUCKET as HMS_R2_BUCKET
from serverless.cloud_benchmark.research_storage import ENDPOINT


R2_BUCKET = "soilie3d-research-checkpoints"
LEGACY_CONFIG = {"provider": "cloudflare-r2", "bucket": HMS_R2_BUCKET,
                 "prefix": PREFIX + "/local-primary/", "policy": "immutable-local-original-v1"}
CONFIG = {**LEGACY_CONFIG, "bucket": R2_BUCKET, "endpoint": ENDPOINT}


def selected(plan):
    value = plan["configuration"].get("privateR2Local")
    if value is None:
        return False
    if (value not in (CONFIG, LEGACY_CONFIG) or not plan.get("mixedAllocationSha256")
            or plan.get("platforms") != ["local"] or plan.get("phase") != "authoritative"
            or plan["configuration"].get("outputArchive") is not None):
        raise ValueError("Invalid private mixed-local R2 archive configuration")
    return True


def bucket_for(plan):
    if not selected(plan):
        raise ValueError("Private local archive was not frozen")
    return plan["configuration"]["privateR2Local"]["bucket"]


def key_for(plan, attempt):
    if not selected(plan):
        raise ValueError("Private local archive was not frozen")
    identity, sha = attempt["requestId"], attempt["sha256"]
    if (not re.fullmatch(r"local-(bedroom|living_room)-[0-9]{4}", identity)
            or not re.fullmatch(r"[a-f0-9]{64}", sha)
            or not re.fullmatch(r"[a-f0-9]{64}", plan["planSha256"])
            or attempt["planSha256"] != plan["planSha256"]
            or type(attempt["attempt"]) is not int or attempt["attempt"] != 1):
        raise ValueError("Invalid original local receipt identity")
    return plan["configuration"]["privateR2Local"]["prefix"] + plan["planSha256"] + "/" + identity + "/" + sha + ".json"


def artifact_path(root, attempt):
    root = Path(root).resolve()
    path = (root / attempt["artifact"]).resolve()
    expected = (root / "attempts" / attempt["requestId"] / "0001" / "attempt-00000.json").resolve()
    if not path.is_relative_to(root) or path != expected:
        raise ValueError("Original local scene path differs from frozen attempt")
    return path


def verified_receipt(path, plan, attempt):
    receipt = json.loads(path.with_name(path.name + ".remote.json").read_bytes())
    item = receipt["privateArtifact"]
    if (receipt.get("schemaVersion") != 1 or receipt.get("publicArtifacts") != []
            or item["bucket"] != bucket_for(plan) or item["key"] != key_for(plan, attempt)
            or item["sha256"] != attempt["sha256"]
            or type(item["bytes"]) is not int or item["bytes"] < 1):
        raise ValueError("Remote local receipt differs from frozen original")
    return receipt


def readback(storage, key, plan):
    if storage is None:
        raise ValueError("Existing private research R2 storage client required")
    response = storage.get_object(Bucket=bucket_for(plan), Key=key)
    body = response["Body"]
    try:
        return body.read()
    finally:
        body.close()


def load(root, attempt, plan, storage):
    path = artifact_path(root, attempt)
    key = key_for(plan, attempt)
    if path.exists() and not attempt.get("remoteEvidence"):
        raw = path.read_bytes()
    else:
        receipt = verified_receipt(path, plan, attempt)["privateArtifact"]
        if attempt.get("remoteEvidence") and attempt["remoteEvidence"] != {"artifact": receipt}:
            raise ValueError("Ledger does not match the original archival receipt")
        raw = readback(storage, key, plan)
        if len(raw) != receipt["bytes"]:
            raise ValueError("Archived local scene size changed")
    if hashlib.sha256(raw).hexdigest() != attempt["sha256"]:
        raise ValueError("Archived local scene checksum changed")
    return json.loads(raw)


def recover(root, attempt, plan, path):
    root, path = Path(root).resolve(), Path(path).resolve()
    sidecar = path.with_name(path.name + ".remote.json")
    if not sidecar.exists():
        return False
    item = json.loads(sidecar.read_bytes())["privateArtifact"]
    candidate = {**attempt, "artifact": path.relative_to(root).as_posix(), "sha256": item["sha256"]}
    if artifact_path(root, candidate) != path:
        raise ValueError("Recovered local scene differs from original path")
    verified_receipt(path, plan, candidate)
    attempt.update(artifact=candidate["artifact"], sha256=candidate["sha256"])
    return True


def archive(root, attempt, plan, storage):
    path = artifact_path(root, attempt)
    key = key_for(plan, attempt)
    if not path.exists():
        receipt = verified_receipt(path, plan, attempt)
        load(root, attempt, plan, storage)
    else:
        raw = path.read_bytes()
        if hashlib.sha256(raw).hexdigest() != attempt["sha256"]:
            raise ValueError("Original local scene changed before upload")
        if storage is None:
            raise ValueError("Existing private research R2 storage client required")
        try:
            storage.put_object(Bucket=bucket_for(plan), Key=key, Body=raw, ContentType="application/json",
                               IfNoneMatch="*")
        except Exception as exc:
            code = getattr(exc, "response", {}).get("Error", {}).get("Code")
            if code not in ("412", "PreconditionFailed"):
                raise
        if readback(storage, key, plan) != raw:
            raise ValueError("Immutable R2 local scene differs from original")
        receipt = {"schemaVersion": 1, "privateArtifact": {
            "bucket": bucket_for(plan), "key": key, "sha256": attempt["sha256"], "bytes": len(raw)},
            "publicArtifacts": []}
        write_json(path.with_name(path.name + ".remote.json"), receipt)
        if path.read_bytes() != raw:
            raise ValueError("Local scene changed before eviction")
        path.unlink()
    attempt["remoteEvidence"] = {"artifact": receipt["privateArtifact"]}
    return receipt

"""Selected visual-shard intent and receipt custody.

The controller must use the existing official Lambda and private R2 client.
This module prepares bounded events and settles genuine provider responses;
it does not invoke Lambda, retry uncertain jobs, or download to local disk.
"""
import base64
import hashlib
import json
import re

from serverless.cloud_benchmark.corrected_render_release import verify_plan, put_exact, verify_remote
from serverless.cloud_benchmark.corrected_visual_shards import (
    FUNCTION, IMAGE_DIGEST, AWS_ID, HEX, MAX_SHARD_BYTES, shot_batches,
)
from serverless.cloud_benchmark.r2_direct_contract import PREFIX, R2_BUCKET, validate_upload
from serverless.cloud_benchmark.visual_shard import validate_download

ACCOUNT = "584920243246"
REGION = "ca-central-1"
BASE = FUNCTION.split(":")[0]
FUNCTION_ARN = f"arn:aws:lambda:{REGION}:{ACCOUNT}:function:{FUNCTION}"
IMAGE_URI = f"{ACCOUNT}.dkr.ecr.{REGION}.amazonaws.com/{BASE}@{IMAGE_DIGEST}"


def raw_json(value):
    return json.dumps(value, sort_keys=True, separators=(",", ":"), allow_nan=False).encode()


def make_intent(plan, scene_id, total_shots, frames):
    source = verify_plan(plan)[scene_id]
    if source["platform"] != "lambda" or source["renderSource"] != "verified-native-checkpoint":
        raise ValueError("Original native Lambda checkpoint required")
    if frames not in shot_batches(total_shots) or any(type(x) is not int for x in frames):
        raise ValueError("Unplanned native shard")
    req = {k: source["request"][k] for k in ("roomType", "seed", "objectCount")}
    if (scene_id != f"soilie-{req['roomType']}-{req['seed']}"
            or source["requestId"].split("-")[0] != "lambda"):
        raise ValueError("Original source identity differs")
    cp = source["checkpoint"]
    if (not re.fullmatch(rf"{PREFIX}/attempts/[0-9a-f]{{64}}/{re.escape(scene_id)}/[0-9a-f]{{32}}\.zip", cp["key"])
            or not HEX.fullmatch(cp["sha256"]) or type(cp["bytes"]) is not int
            or not 0 < cp["bytes"] <= 600 * 1024 * 1024):
        raise ValueError("Original checkpoint identity differs")
    intent = {"renderPlanSha256":plan["renderPlanSha256"], "requestId":source["requestId"],
              "request":req, "sceneId":scene_id, "function":FUNCTION, "imageDigest":IMAGE_DIGEST,
              "runtimeSnapshot":source["runtimeSnapshot"], "checkpointSha256":cp["sha256"],
              "checkpoint":{"key":cp["key"],"sha256":cp["sha256"],"bytes":cp["bytes"]},
              "placementSha256":source["nativePlacementSha256"], "totalShots":total_shots, "frames":frames[:]}
    # One deterministic key per selected plan/scene/frame partition. Reusing an
    # existing intent is reconciliation, never authority to start another paid job.
    attempt = hashlib.sha256(raw_json(intent)).hexdigest()[:32]
    intent["key"] = f"{PREFIX}/attempts/{plan['renderPlanSha256']}/{scene_id}/{attempt}.zip"
    if intent["key"] == cp["key"]:
        raise ValueError("Shard would overwrite original checkpoint")
    return intent


def ledger_key(intent, name):
    return f"{PREFIX}/selected-visual-ledger/{intent['renderPlanSha256']}/{intent['requestId']}/{intent['frames'][0]:04d}/{name}.json"


def verify_intent(plan, intent):
    if intent != make_intent(plan, intent["sceneId"], intent["totalShots"], intent["frames"]):
        raise ValueError("Selected shard intent differs")


def event_for(plan, intent, *, checkpoint_url, upload_url):
    verify_intent(plan, intent)
    req = intent["request"]
    download = {**intent["checkpoint"], "url": checkpoint_url}
    upload = {"key":intent["key"],"url":upload_url}
    validate_download(download, req)
    validate_upload(upload, req, kind="render")
    return {**req, "visualShard":{"checkpoint":download,"frames":intent["frames"][:],"upload":upload}}


def verify_function_metadata(metadata):
    cfg = metadata["Configuration"]
    if (metadata["Code"].get("ResolvedImageUri") != IMAGE_URI
            or cfg.get("FunctionArn") != FUNCTION_ARN
            or cfg.get("Version") != "8" or cfg.get("Timeout") != 900
            or cfg.get("MemorySize") != 3008
            or cfg.get("EphemeralStorage",{}).get("Size") != 1024
            or cfg.get("Architectures") != ["x86_64"]):
        raise ValueError("Original observer function identity differs")


def read_exact(storage, key, value):
    raw = raw_json(value)
    verify_remote(storage, {"key":key,"sha256":hashlib.sha256(raw).hexdigest(),"bytes":len(raw)})


def record_new_intent(storage, plan, intent):
    """Create, never replace, one private immutable intent; existing means stop."""
    verify_intent(plan, intent)
    key = ledger_key(intent,"intent")
    try:
        storage.put_object(Bucket=R2_BUCKET,Key=key,Body=raw_json(intent),IfNoneMatch="*",
                           ContentType="application/json",CacheControl="private,no-store")
    except Exception as exc:
        if getattr(exc,"response",{}).get("Error",{}).get("Code") in (
                "409","412","PreconditionFailed","ConditionalRequestConflict"):
            raise ValueError("Existing selected shard intent; reconcile, never replay") from None
        raise
    read_exact(storage,key,intent)


def settle_response(storage, plan, intent, response, *, metadata):
    """Bind actual response/log IDs and archive digest to previously saved intent."""
    verify_intent(plan,intent)
    verify_function_metadata(metadata)
    read_exact(storage,ledger_key(intent,"intent"),intent)
    if response.get("StatusCode") != 200 or response.get("ExecutedVersion") != "8" or response.get("FunctionError"):
        raise ValueError("Unsuccessful or uncertain observer response; reconcile")
    log = base64.b64decode(response["LogResult"],validate=True).decode("utf-8")
    ids = {}
    for kind in ("START","END","REPORT"):
        values = re.findall(rf"^{kind} RequestId:\s*([0-9a-f-]{{36}})\b",log,re.M)
        if len(values) != 1 or not AWS_ID.fullmatch(values[0]):
            raise ValueError("Incomplete or ambiguous provider log receipt")
        ids[kind] = values[0]
    if len(set(ids.values())) != 1:
        raise ValueError("Observer invocation IDs differ")
    billed = re.findall(r"^REPORT RequestId:.*?Billed Duration:\s*(\d+) ms",log,re.M)
    if len(billed) != 1 or not 0 < int(billed[0]) <= 915000:
        raise ValueError("Missing or out-of-range observer billing evidence")
    raw = response["Payload"].read(65537)
    if len(raw) > 65536:
        raise ValueError("Unexpected observer response size")
    body = json.loads(raw)
    if (set(body) != {"key","sha256","bytes","frames","awsRequestId"}
            or body["key"] != intent["key"] or body["awsRequestId"] != ids["REPORT"]
            or body["frames"] != intent["frames"] or any(type(x) is not int for x in body["frames"])
            or not HEX.fullmatch(body["sha256"]) or type(body["bytes"]) is not int
            or not 0 < body["bytes"] <= MAX_SHARD_BYTES):
        raise ValueError("Observer shard response differs")
    # Stream direct, without making a large local copy or trusting reported bytes.
    verify_remote(storage,body)
    fields = ("renderPlanSha256","requestId","function","imageDigest","runtimeSnapshot","checkpointSha256")
    receipt = {**{k:intent[k] for k in fields}, **body, "executedVersion":"8",
               "billedSeconds":int(billed[0])/1000}
    key = ledger_key(intent,"receipt")
    put_exact(storage,key,raw_json(receipt),content_type="application/json")
    read_exact(storage,key,receipt)
    return receipt

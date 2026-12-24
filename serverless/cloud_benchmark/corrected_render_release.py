"""Private corrected selected-room visual archive, separate from public release.

Only already rendered and verified original selected geometry is accepted.
No placement or render is launched here. Each component goes directly to
the existing private R2 bucket, with immutable byte readback; no aggregate
local ZIP, public index, or 10,000-success/385-room legacy constant.
"""
from copy import deepcopy
import hashlib
import json
from pathlib import Path
import re

from serverless.benchmark.publish_comparison import attach_front_directions
from serverless.benchmark.render_bundle import validate_render_bundle
from serverless.benchmark.render_checkpoint import canonical_hash, layout_evidence
from serverless.benchmark.stimuli import digest
from serverless.cloud_benchmark.corrected_render_sources import selected_sources
from serverless.cloud_benchmark.local_render_evidence import stream_digest
from serverless.cloud_benchmark.r2_direct_contract import PREFIX, R2_BUCKET

POLICY = "corrected-private-render-bundles-v1"
HEX = re.compile("[0-9a-f]{64}")
REQUEST = re.compile("(?:local|lambda)-(?:bedroom|living_room)-[0-9]{4}")
TYPES = {".png":"image/png",".gif":"image/gif",".csv":"text/csv",".json":"application/json"}


def freeze(selection, sources):
    """Freeze exactly the source set already read by corrected_render_sources."""
    selected = {s["sceneId"]:s for s in selected_sources(selection)}
    rows = list(sources)
    by_id = {s["sceneId"]:s for s in rows}
    if len(rows)!=len(by_id) or set(by_id)!=set(selected):
        raise ValueError("Render sources do not cover selected original rooms exactly")
    for sid, source in by_id.items():
        if (any(source.get(k)!=v for k,v in selected[sid].items())
                or not HEX.fullmatch(source["nativePlacementSha256"])
                or not REQUEST.fullmatch(source["requestId"])
                or source["renderSource"] not in ("verified-native-checkpoint","exact-replay-required")
                or bool(source["checkpoint"])!=(source["renderSource"]=="verified-native-checkpoint")):
            raise ValueError("Render source differs from selected original")
    doc={"policy":POLICY,"selectionSha256":selection["selectionSha256"],
         "pairs":selection["pairs"],"sources":[by_id[k] for k in sorted(by_id)]}
    doc["renderPlanSha256"]=digest(doc)
    return doc


def verify_plan(plan):
    body={k:v for k,v in plan.items() if k!="renderPlanSha256"}
    if plan["policy"]!=POLICY or digest(body)!=plan["renderPlanSha256"]:
        raise ValueError("Private render plan digest differs")
    selected={s["sceneId"]:s for s in plan["sources"]}
    if (len(selected)!=len(plan["sources"]) or len({s["requestId"] for s in selected.values()})!=len(selected)
            or set(selected)!={r["soilieScene"] for r in plan["pairs"]}
            or len(plan["pairs"])!=480 or len({r["pairId"] for r in plan["pairs"]})!=480):
        raise ValueError("Private render plan pair membership differs")
    return selected


def render_key(plan, source, name):
    if (not HEX.fullmatch(plan["renderPlanSha256"]) or not REQUEST.fullmatch(source["requestId"])
            or not re.fullmatch(r"[A-Za-z0-9_.-]+", name) or name in (".","..")):
        raise ValueError("Invalid private render object identity")
    return f"{PREFIX}/selected-visuals/{plan['renderPlanSha256']}/{source['requestId']}/{name}"


def verify_continuation(source, continuation):
    if (continuation.get("kind")!=source["renderSource"]
            or continuation.get("placementSha256")!=source["nativePlacementSha256"]):
        raise ValueError("Native continuation provenance differs")
    if source["checkpoint"]:
        if continuation.get("checkpointSha256")!=source["checkpoint"]["sha256"]:
            raise ValueError("Native continuation used another checkpoint")
    elif not isinstance(continuation.get("replayArtifactSha256"),str) or not HEX.fullmatch(continuation["replayArtifactSha256"]):
        raise ValueError("Exact replay artifact identity missing")


def validated_files(plan, scene_id, directory, original_final, rendered_final, *, continuation):
    source=verify_plan(plan)[scene_id]
    # Original final stage comes from the original verified receipt; the
    # renderer's independently restored native snapshot must match it.
    expected=source["nativePlacementSha256"]
    if (digest(attach_front_directions(deepcopy(original_final)))!=source["sceneSha256"]
            or canonical_hash(layout_evidence(original_final))!=expected
            or canonical_hash(layout_evidence(rendered_final))!=expected):
        raise ValueError("Rendered geometry differs from frozen original")
    verify_continuation(source,continuation)
    directory=Path(directory)
    if directory.is_symlink() or not directory.is_dir():
        raise ValueError("Invalid scoped render output directory")
    files=sorted(directory.iterdir())
    if any(p.is_symlink() or not p.is_file() or p.suffix not in TYPES for p in files):
        raise ValueError("Unexpected or nonordinary render component")
    validation=validate_render_bundle(directory,original_final,geometry_proof=rendered_final)
    rows=[]
    for path in files:
        with path.open("rb") as stream:
            sha,size=stream_digest(stream)
        rows.append({"name":path.name,"key":render_key(plan,source,path.name),
                     "sha256":sha,"bytes":size,"contentType":TYPES[path.suffix]})
    return {"schemaVersion":1,"policy":POLICY,"renderPlanSha256":plan["renderPlanSha256"],
            "sceneId":scene_id,"requestId":source["requestId"],"sourceSha256":source["sourceSha256"],
            "sceneSha256":source["sceneSha256"],"nativePlacementSha256":expected,
            "continuation":continuation,"validation":json.loads(json.dumps(validation)), "files":rows}


def verify_remote(storage, row):
    response=storage.get_object(Bucket=R2_BUCKET,Key=row["key"])
    stream=response["Body"]
    try:
        if stream_digest(stream)!=(row["sha256"],row["bytes"]):
            raise ValueError("Private visual render readback differs")
    finally:
        stream.close()


def put_exact(storage, key, body, *, content_type):
    try:
        storage.put_object(Bucket=R2_BUCKET,Key=key,Body=body,IfNoneMatch="*",
                           ContentType=content_type,CacheControl="private,no-store")
    except Exception as exc:
        if getattr(exc,"response",{}).get("Error",{}).get("Code") not in (
                "409","412","PreconditionFailed","ConditionalRequestConflict"):
            raise


def archive(storage, plan, scene_id, directory, original_final, rendered_final, *, continuation):
    """Private per-file archive, with receipt published only after all readbacks."""
    receipt=validated_files(plan,scene_id,directory,original_final,rendered_final,continuation=continuation)
    for row in receipt["files"]:
        with (Path(directory)/row["name"]).open("rb") as stream:
            if stream_digest(stream)!=(row["sha256"],row["bytes"]):
                raise ValueError("Visual render file changed after validation")
            stream.seek(0)
            put_exact(storage,row["key"],stream,content_type=row["contentType"])
        verify_remote(storage,row)
    source=verify_plan(plan)[scene_id]
    raw=json.dumps(receipt,sort_keys=True,separators=(",",":"),allow_nan=False).encode()
    key=render_key(plan,source,"receipt.json")
    put_exact(storage,key,raw,content_type="application/json")
    verify_remote(storage,{"key":key,"sha256":hashlib.sha256(raw).hexdigest(),"bytes":len(raw)})
    return receipt


def complete_set(storage, plan):
    """Read every exact selected receipt and verify its private files before review."""
    sources=verify_plan(plan)
    receipts=[]
    for sid, source in sources.items():
        key=render_key(plan,source,"receipt.json")
        response=storage.get_object(Bucket=R2_BUCKET,Key=key)
        with response["Body"] as stream:
            receipt=json.load(stream)
        expected={"schemaVersion":1,"policy":POLICY,"renderPlanSha256":plan["renderPlanSha256"],"sceneId":sid,
                  **{k:source[k] for k in ("requestId","sourceSha256","sceneSha256","nativePlacementSha256")}}
        if any(receipt.get(k)!=v for k,v in expected.items()):
            raise ValueError("Private selected render receipt differs")
        verify_continuation(source,receipt["continuation"])
        validator=receipt["validation"]
        stem, count=validator["stem"],validator["sourceFrames"]
        if type(count) is not int or not 0<count<=128 or count!=4*len(validator["objectIds"]) or validator["geometry"]!="proof":
            raise ValueError("Private render qualification is incomplete")
        names={f"{stem}_{i:04d}.png" for i in range(1,count+1)} | {
            "00_blender_inputs.json","01_birds_eye_view.png","02_birds_eye_view.png",f"{stem}.csv",f"{stem}.gif"}
        if len(receipt["files"])!=len(names) or {r["name"] for r in receipt["files"]}!=names:
            raise ValueError("Private selected render file membership differs")
        for row in receipt["files"]:
            if (row["key"]!=render_key(plan,source,row["name"]) or not HEX.fullmatch(row["sha256"])
                    or type(row["bytes"]) is not int or row["bytes"]<=0
                    or row["contentType"]!=TYPES.get(Path(row["name"]).suffix)):
                raise ValueError("Private file receipt identity differs")
            verify_remote(storage,row)
        receipts.append(receipt)
    return {"renderPlanSha256":plan["renderPlanSha256"],"selectedRooms":len(sources),
            "coveredPairs":len(plan["pairs"]),"receiptSha256":digest(receipts),"receipts":receipts}

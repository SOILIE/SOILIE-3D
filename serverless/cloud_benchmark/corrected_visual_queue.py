"""Plan bounded selected-room native visual work from the frozen evidence.

No native render, paid invocation, provider credentials or network discovery.
The caller must use the complete, quality-blind mixed-bank selection. All
actual checkpoint/shard bytes belong in cloud ephemeral scratch or private R2.
"""
import json
import math
from pathlib import Path
import zipfile

from serverless.benchmark.render_checkpoint import canonical_hash, layout_evidence
from serverless.benchmark.stimuli import digest
from serverless.cloud_benchmark.authoritative import validate_rates, invocation_cost
from serverless.cloud_benchmark.corrected_render_release import verify_plan, verify_remote
from serverless.cloud_benchmark.corrected_visual_shards import (
    FUNCTION, IMAGE_DIGEST, AWS_ID, HEX, MAX_SHARD_BYTES, shot_batches, digest_file,
)
from serverless.cloud_benchmark.corrected_visual_receipts import (
    REGION, make_intent, verify_intent, ledger_key, read_exact,
)
from serverless.cloud_benchmark.r2_direct_contract import R2_BUCKET

POLICY = "selected-native-visual-queue-v1"
MAX_CONCURRENCY = 6
CAMPAIGN_CAP_USD = 25
INFRASTRUCTURE_RESERVE_USD = 1
MAX_BILLED_SECONDS = 915


def exact_shot_count(source, checkpoint_path):
    """Read the verified original ZIP, not measured furniture-count estimates."""
    cp = source["checkpoint"]
    path = Path(checkpoint_path)
    if digest_file(path) != (cp["sha256"], cp["bytes"]):
        raise ValueError("Original checkpoint archive differs")
    with zipfile.ZipFile(path) as z:
        if len(set(z.namelist())) != len(z.namelist()):
            raise ValueError("Duplicate checkpoint member")
        for name in ("placed-scene.json","capture.json","request.json"):
            if z.getinfo(name).file_size > 16 * 1024 * 1024:
                raise ValueError("Unexpected checkpoint metadata size")
        state = json.loads(z.read("placed-scene.json"))
        capture = json.loads(z.read("capture.json"))
        if (json.loads(z.read("request.json")) != source["request"]
                or state["placementSha256"] != source["nativePlacementSha256"]
                or canonical_hash(layout_evidence(capture["stages"]["final"])) != state["placementSha256"]
                or not isinstance(state["inputs"],dict)):
            raise ValueError("Original checkpoint native evidence differs")
    total = 4 * len(state["inputs"]) + 2
    shot_batches(total)
    return total


def freeze_queue(plan, checkpoint_reader):
    """Record exact batches; other selected rooms stay explicitly unresolved.

    checkpoint_reader(source) is a context manager yielding one verified original
    Lambda ZIP in disposable cloud scratch; release it before the next room.
    Synthetic tests may use tiny local fixtures.
    No room is substituted based on visual assets or availability.
    """
    selected = verify_plan(plan)
    eligible = {sid for sid,s in selected.items() if s["platform"] == "lambda"
                and s["renderSource"] == "verified-native-checkpoint"}
    if not callable(checkpoint_reader):
        raise ValueError("Scoped checkpoint reader required")
    rows,unresolved = [],[]
    for sid,source in sorted(selected.items()):
        if sid not in eligible:
            unresolved.append({"sceneId":sid,"requestId":source["requestId"],
                               "platform":source["platform"],"renderSource":source["renderSource"]})
            continue
        with checkpoint_reader(source) as checkpoint:
            total = exact_shot_count(source, checkpoint)
        rows.extend(make_intent(plan,sid,total,frames) for frames in shot_batches(total))
    doc={"policy":POLICY,"renderPlanSha256":plan["renderPlanSha256"],"intents":rows,"unresolved":unresolved}
    doc["queueSha256"]=digest(doc)
    return doc


def verify_queue(plan, queue):
    selected=verify_plan(plan)
    if (queue["policy"]!=POLICY or queue["renderPlanSha256"]!=plan["renderPlanSha256"]
            or digest({k:v for k,v in queue.items() if k!="queueSha256"})!=queue["queueSha256"]):
        raise ValueError("Frozen shard queue differs")
    by_scene={}
    keys=set()
    for intent in queue["intents"]:
        verify_intent(plan,intent)
        if intent["key"] in keys:
            raise ValueError("Duplicate shard intent")
        keys.add(intent["key"])
        by_scene.setdefault(intent["sceneId"],[]).append(intent)
    eligible={sid for sid,s in selected.items() if s["platform"]=="lambda" and s["renderSource"]=="verified-native-checkpoint"}
    unresolved=[{"sceneId":sid,"requestId":s["requestId"],"platform":s["platform"],"renderSource":s["renderSource"]}
                for sid,s in sorted(selected.items()) if sid not in eligible]
    if set(by_scene)!=eligible or queue["unresolved"]!=unresolved:
        raise ValueError("Selected queue membership differs")
    for rows in by_scene.values():
        totals={row["totalShots"] for row in rows}
        if len(totals)!=1 or [row["frames"] for row in rows]!=shot_batches(next(iter(totals))):
            raise ValueError("Incomplete or overlapping native partition")
    return queue["intents"]


def optional_record(storage,key):
    try:
        body=storage.get_object(Bucket=R2_BUCKET,Key=key)["Body"]
    except Exception as exc:
        if getattr(exc,"response",{}).get("Error",{}).get("Code") in ("NoSuchKey","404","NotFound"):
            return None
        raise
    with body:
        raw=body.read(256*1024+1)
    if len(raw)>256*1024:
        raise ValueError("Unexpected selected ledger record size")
    value=json.loads(raw)
    if not isinstance(value,dict):
        raise ValueError("Unexpected selected ledger record")
    return value


def reconcile_queue(storage,plan,queue):
    """Only exact settled receipts can be resumed; never resubmit an intent."""
    pending,settled,uncertain=[],[],[]
    ids=set()
    for intent in verify_queue(plan,queue):
        ik,rk=ledger_key(intent,"intent"),ledger_key(intent,"receipt")
        i,r=optional_record(storage,ik),optional_record(storage,rk)
        if i is None:
            if r is not None:raise ValueError("Receipt without selected intent")
            pending.append(intent)
            continue
        if i!=intent:raise ValueError("Stored selected intent differs")
        read_exact(storage,ik,intent)
        if r is None:
            uncertain.append(intent)
            continue
        fields=("renderPlanSha256","requestId","function","imageDigest","runtimeSnapshot","checkpointSha256","key","frames")
        if (any(r.get(k)!=intent[k] for k in fields) or r.get("function")!=FUNCTION
                or r.get("imageDigest")!=IMAGE_DIGEST or r.get("executedVersion")!="8"
                or not AWS_ID.fullmatch(r["awsRequestId"]) or r["awsRequestId"] in ids
                or not HEX.fullmatch(r["sha256"]) or type(r["bytes"]) is not int
                or not 0<r["bytes"]<=MAX_SHARD_BYTES or type(r["billedSeconds"]) not in (int,float)
                or not math.isfinite(r["billedSeconds"]) or not 0<r["billedSeconds"]<=MAX_BILLED_SECONDS):
            raise ValueError("Settled visual shard receipt differs")
        ids.add(r["awsRequestId"])
        read_exact(storage,rk,r)
        verify_remote(storage,r)
        settled.append(r)
    return {"pending":pending,"settled":settled,"uncertain":uncertain}


def admission(state,*,rate_card,verified_original_spend_usd,budget_usd=CAMPAIGN_CAP_USD,max_batch=MAX_CONCURRENCY):
    """Quote one bounded batch; no authorization to invoke is granted here."""
    rates=validate_rates(rate_card,REGION)
    if (type(verified_original_spend_usd) not in (int,float) or not math.isfinite(verified_original_spend_usd)
            or verified_original_spend_usd<0 or type(budget_usd) not in (int,float)
            or not math.isfinite(budget_usd) or not INFRASTRUCTURE_RESERVE_USD<budget_usd<=CAMPAIGN_CAP_USD
            or type(max_batch) is not int or not 1<=max_batch<=MAX_CONCURRENCY):
        raise ValueError("Invalid existing campaign budget")
    if state["uncertain"]:
        raise ValueError("Unsettled paid intent; reconcile, never dispatch again")
    spent=verified_original_spend_usd+sum(invocation_cost(r["billedSeconds"],rates,3008,1024) for r in state["settled"])
    reserve=invocation_cost(MAX_BILLED_SECONDS,rates,3008,1024)
    available=budget_usd-INFRASTRUCTURE_RESERVE_USD-spent
    batch=state["pending"][:max_batch]
    # Whole selected batch remains frozen. A bounded round may be funded, but
    # the total worst-case estimate is visible; exhaustion cannot change selection.
    if batch and available+1e-9 < reserve*len(batch):
        batch=batch[:max(0,math.floor((available+1e-9)/reserve))]
    return {"batch":batch,"existingSpendUSD":spent,"reservedPerShardUSD":reserve,
            "remainingWorstCaseUSD":reserve*len(state["pending"]),"remainingBudgetUSD":max(0,available),
            "budgetExhausted":bool(state["pending"] and not batch)}

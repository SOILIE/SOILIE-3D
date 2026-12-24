"""Read only the selected originals after quality-blind corrected matching.

An absent unplanned checkpoint is a replay requirement, never permission to
substitute a room. A corrupt or missing planned checkpoint is an evidence
error rather than a replay shortcut. This module does not dispatch renders.
"""
from copy import deepcopy
import hashlib
import json

from serverless.benchmark.publish_comparison import attach_front_directions
from serverless.benchmark.render_checkpoint import canonical_hash, layout_evidence
from serverless.benchmark.stimuli import digest
from serverless.cloud_benchmark import authoritative as auth, local_r2_evidence
from serverless.cloud_benchmark.corrected_outcomes import validated_artifact_outcome
from serverless.cloud_benchmark.corrected_render_selection import require_full


def selected_sources(manifest):
    require_full(manifest)
    body = {k:v for k,v in manifest.items() if k != "selectionSha256"}
    if digest(body) != manifest.get("selectionSha256"):
        raise ValueError("Corrected selection digest differs")
    selected = {row["sceneId"]: row for row in manifest["selectedOriginals"]}
    if (len(selected) != len(manifest["selectedOriginals"])
            or set(selected) != {pair["soilieScene"] for pair in manifest["pairs"]}
            or len({row["requestId"] for row in selected.values()}) != len(selected)):
        raise ValueError("Selected original membership differs")
    for pair in manifest["pairs"]:
        row = selected[pair["soilieScene"]]
        if (pair["soilieDigest"] != row["sceneSha256"] or pair["platform"] != row["platform"]
                or pair["requestId"] != row["requestId"] or pair["roomType"] != row["request"]["roomType"]):
            raise ValueError("Selected pair original identity differs")
    return list(selected.values())


def bind_original(selected, task, plan, receipt, row, checkpoint):
    """Bind a previously verified original to the immutable matching manifest."""
    outcome = validated_artifact_outcome(task, plan, receipt, row)
    keys = ("sceneId", "requestId", "request", "platform", "planSha256", "sourceSha256")
    if outcome["outcome"] != "complete" or any(outcome[k] != selected[k] for k in keys):
        raise ValueError("Selected original receipt differs")
    final = row["stages"]["final"]
    if digest(attach_front_directions(deepcopy(final))) != selected["sceneSha256"]:
        raise ValueError("Selected original measured geometry differs")
    return {**selected, "nativePlacementSha256": canonical_hash(layout_evidence(final)),
            "renderSource": "verified-native-checkpoint" if checkpoint else "exact-replay-required",
            "checkpoint": checkpoint, "runtimeSnapshot": plan["configuration"]["runtimeSnapshot"]}


def verify_replayed_placement(source, task, plan, row):
    """A render-only replay must preserve exact original geometry and request."""
    if (source["requestId"] != task["id"] or source["request"] != task["request"]
            or source["planSha256"] != plan["planSha256"]
            or source["runtimeSnapshot"] != plan["configuration"]["runtimeSnapshot"]):
        raise ValueError("Replay is not using the exact original request/runtime")
    row = auth.validate_artifact(row, task, plan)
    if row["status"] != "complete":
        raise ValueError("Native replay did not complete")
    final = row["stages"]["final"]
    if (canonical_hash(layout_evidence(final)) != source["nativePlacementSha256"]
            or digest(attach_front_directions(deepcopy(final))) != source["sceneSha256"]):
        raise ValueError("Native replay geometry differs from the selected original")
    return True


def read_selected(manifest, *, local_root, storage):
    """Yield private render-source metadata; no local materialization or writes."""
    from serverless.cloud_benchmark import r2_observer_recovery as recovery
    from serverless.cloud_benchmark import r2_direct_campaign as cloud
    from serverless.benchmark.review_render_candidates import eligible, decisions_equivalent
    selected = selected_sources(manifest)
    if any(s["platform"] not in ("lambda", "local") for s in selected):
        raise ValueError("Unknown original platform")
    if any(s["platform"] == "local" for s in selected):
        lp = auth.load_plan(local_root, verify_runtime=False)
        if not local_r2_evidence.selected(lp):
            raise ValueError("Require frozen mixed local archive")
        lt = {t["id"]:t for t in lp["requests"]}
        lr = auth.attempt_rows(local_root, lp, "local")
        receipts = {r["requestId"]:r for r in lr}
        if len(receipts) != len(lr) or set(receipts) != set(lt):
            raise ValueError("Local original ledger is incomplete or duplicated")
    if any(s["platform"] == "lambda" for s in selected):
        cp = cloud.load_plan(storage, recovery.PLAN)
        ct = {t["id"]:t for t in cp["requests"]}
        intents, cr = recovery.read_ledger(storage)
        geometry = recovery.retained_geometry_rows(storage, cp, intents, cr)
        accepted = recovery.accepted_rows(intents, cr, geometry)
        timeouts = recovery.timed_out_rows(intents, cr)
        if (set(accepted)&set(geometry) or set(accepted)&set(timeouts)
                or set(geometry)&set(timeouts) or set(accepted)|set(geometry)|set(timeouts)!=set(ct)):
            raise ValueError("Cloud original ledger is not reconciled")
    for s in selected:
        rid = s["requestId"]
        if s["platform"] == "local":
            t, r = lt[rid], receipts[rid]
            row = auth.verify_attempt_evidence(local_root, r, lp, client=storage)
            yield bind_original(s, t, lp, r, row, r.get("renderCheckpoint"))
            continue
        t = ct[rid]
        intent, r = accepted[rid]
        if (r["resultKey"] != intent["resultKey"] or r["attemptId"] != intent["attemptId"]
                or r["sha256"] != s["sourceSha256"]):
            raise ValueError("Selected cloud original receipt differs")
        raw = cloud.get_bytes(storage, intent["resultKey"])
        if hashlib.sha256(raw).hexdigest() != r["sha256"]:
            raise ValueError("Selected cloud artifact bytes differ")
        row = json.loads(raw)
        if (row.get("awsRequestId") != r.get("awsRequestId") or row.get("functionVersion") not in ("7","8")
                or (rid == recovery.FAILED and row.get("functionVersion") != "8")):
            raise ValueError("Selected cloud invocation differs")
        checkpoint = row.get("renderCheckpoint")
        candidate = cp["renderCandidates"].get(rid)
        if checkpoint != r.get("renderCheckpoint"):
            raise ValueError("Selected cloud checkpoint receipt differs")
        if candidate:
            decision = eligible(row["stages"]["final"], candidate["criteria"])
            if (row["selection"] != candidate["expectedInventory"]
                    or not decisions_equivalent(row.get("reviewRenderDecision"), decision)
                    or bool(checkpoint) != decision["eligible"]):
                raise ValueError("Selected cloud candidate decision differs")
        elif checkpoint:
            raise ValueError("Unplanned selected cloud checkpoint")
        normalized = {**r, "requestId":intent["requestId"], "request":intent["request"]}
        source = bind_original(s,t,cp,normalized,row,checkpoint)
        if checkpoint:
            cloud.verify_archive(storage, checkpoint, intent["resultKey"].removesuffix(".json")+".zip",
                                 original=row, request=t["request"])
        yield source

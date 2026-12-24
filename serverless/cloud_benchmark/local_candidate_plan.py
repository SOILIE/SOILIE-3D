"""Freeze the local render shortlist from the original completed cloud plan."""
import re
from serverless.benchmark.review_render_candidates import POLICY, validate
from serverless.common.object_counts import validate_selection


def validate_candidates(candidates, tasks):
    if not isinstance(candidates, dict) or not candidates or not set(candidates) <= tasks.keys():
        raise ValueError("Invalid or missing frozen render candidates")
    for identity, candidate in candidates.items():
        if set(candidate) != {"expectedInventory", "criteria"}:
            raise ValueError("Unexpected candidate fields")
        request = tasks[identity]["request"]
        if validate(candidate["criteria"])["roomType"] != request["roomType"]:
            raise ValueError("Candidate room differs from frozen allocation")
        validate_selection(request, candidate["expectedInventory"])
    return candidates


def freeze(cloud, render, mixed, snapshot):
    from serverless.cloud_benchmark.authoritative import digest
    from serverless.cloud_benchmark.r2_observer_recovery import PLAN
    if (cloud.get("planSha256") != PLAN or digest({k:v for k,v in cloud.items()
            if k != "planSha256"}) != PLAN or cloud.get("phase") != "authoritative"
            or cloud.get("mixedAllocationSha256") != digest(mixed)):
        raise ValueError("Not the completed original direct-R2 cloud plan")
    original = cloud["configuration"]["runtimeSnapshot"]
    if any(snapshot.get(k) != original.get(k) for k in ("sourceCommit", "version", "files", "provenanceSha256")):
        raise ValueError("Local model/assets differ from frozen cloud science model")
    if (render.get("policy") != POLICY or render.get("mixedAllocationSha256") != digest(mixed)
            or digest(render) != cloud.get("renderPlanSha256")
            or not re.fullmatch(r"[a-f0-9]{64}", render.get("baselineSha256", ""))):
        raise ValueError("Local candidate plan differs from the original shared shortlist")
    tasks = {t["id"]: t for t in mixed}
    candidates = validate_candidates(render["candidates"], tasks)
    if {k:v for k,v in candidates.items() if tasks[k]["platform"] == "lambda"} != cloud["renderCandidates"]:
        raise ValueError("Original cloud candidate slice differs")
    local = {k:v for k,v in candidates.items() if tasks[k]["platform"] == "local"}
    validate_candidates(local, {k:t for k,t in tasks.items() if t["platform"] == "local"})
    return {"primaryCloudPlanSha256": PLAN, "renderPlanSha256": digest(render), "renderCandidates": local}


def validate_local(plan):
    from serverless.cloud_benchmark.r2_observer_recovery import PLAN
    if (plan.get("primaryCloudPlanSha256") != PLAN or not re.fullmatch(r"[a-f0-9]{64}",
                                                                      plan.get("renderPlanSha256", ""))):
        raise ValueError("Missing original cloud/render plan identity")
    return validate_candidates(plan.get("renderCandidates"), {t["id"]:t for t in plan["requests"]})

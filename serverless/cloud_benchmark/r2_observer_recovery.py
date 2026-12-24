"""Explicit, narrowly scoped recovery of the 2026-12-24 observer-only failure.

The frozen scientific allocation and model are unchanged. The original failed
receipt remains immutable. Exactly one known failed request may receive a new
paid attempt; settled successes are never generated again. A client timeout may
be reconciled only from original R2 bytes and the exact billable AWS invocation.
"""
from copy import deepcopy
from concurrent.futures import ThreadPoolExecutor, wait, FIRST_COMPLETED
from datetime import datetime, UTC
import argparse, hashlib, json, re, signal, time, uuid
import boto3
from botocore.config import Config
from botocore.exceptions import ReadTimeoutError, ClientError
from serverless.cloud_benchmark import r2_direct_campaign as c
from serverless.benchmark.review_render_candidates import eligible, decisions_equivalent

PLAN="f42cb74d4c52b7c55441a27884b892c9ec015e403482bc37c4c3ce4077223d1b"
FAILED="lambda-living_room-0122"
FAILED_ATTEMPT="531dd94a8c504e2fbaee98e085f1d324"
FAILED_AWS="c6e70650-4123-444b-a76c-5b8df27e2996"
OLD_IMAGE="sha256:3e0eddade4cc9ab774a518b94b124a1c92017e08dba30935011be51e65d4c89f"
NEW_IMAGE="sha256:d84cfa5fc8c170d7befb4270df81a8109c7fa524c3f2ac206eae33195ec165b9"
REPO="soilie3d-benchmark-temporary"
REGISTRY=c.ACCOUNT+".dkr.ecr."+c.REGION+".amazonaws.com/"+REPO+"@"
REVISION_KEY=c.PREFIX+"/observer-recovery/"+PLAN+".json"
RETRY_SUFFIX="/observer-retry-v1"

def read_ledger(storage):
    # Only known private campaign ledger objects, exact same receipt checks as the original.
    keys=[obj["Key"] for page in storage.get_paginator("list_objects_v2").paginate(Bucket=c.R2_BUCKET,Prefix=c.PREFIX+"/ledger/") for obj in page.get("Contents",[]) if obj["Key"].endswith(("/intent.json","/receipt.json"))]
    def read(key):return key,json.loads(c.get_bytes(storage,key))
    intents={};receipts={}
    with ThreadPoolExecutor(max_workers=6) as pool:
        for key,value in pool.map(read,keys):
            if key.endswith("/intent.json"):intents[key[:-12]]=value
            else:receipts[key[:-13]]=value
    if set(receipts)!=set(intents):raise ValueError("Unsettled paid invocation; reconcile original result, never replay")
    for key,r in receipts.items():
        if r["attemptId"]!=intents[key]["attemptId"] or r["planSha256"]!=intents[key]["planSha256"]:raise ValueError("Receipt/intent identity mismatch")
    return intents,receipts

def is_native_timeout(r):
    return (r.get("status")=="failed" and r.get("errorCode")=="TIMEOUT"
            and r.get("terminalFailure")=="native-placement-timeout"
            and bool(r.get("sha256")) and bool(r.get("resultKey"))
            and 850 <= r.get("billedSeconds",0) <= 900)

def timed_out_rows(intents,receipts):
    rows={}
    for key,i in intents.items():
        if i["planSha256"]==PLAN and is_native_timeout(receipts[key]):
            if i["requestId"]==FAILED or i["requestId"] in rows:raise ValueError("Unexpected or repeated timeout")
            rows[i["requestId"]]=(i,receipts[key])
    return rows

def is_native_geometry_refusal(r):
    reason=r.get("modelFailure")
    return (r.get("status")=="failed" and isinstance(reason,str)
            and any(reason.startswith(prefix) for prefix in c.MODEL_FAILURE_PREFIXES)
            and bool(r.get("sha256")) and bool(r.get("resultKey"))
            and 0 < r.get("billedSeconds",0) <= 900)

def retained_geometry_rows(storage,p,intents,receipts):
    """Preserve only explicit, verified original geometry refusals, unscored."""
    rows={};expected={t["id"]:t for t in p["requests"]}
    for key,i in intents.items():
        if i["planSha256"]!=PLAN:continue
        r=receipts[key]
        if not is_native_geometry_refusal(r):continue
        rid=i["requestId"]
        if rid==FAILED or rid in rows or rid not in expected or r["resultKey"]!=i["resultKey"]:
            raise ValueError("Unexpected or repeated geometry refusal")
        raw=c.get_bytes(storage,i["resultKey"])
        if hashlib.sha256(raw).hexdigest()!=r["sha256"]:raise ValueError("Geometry refusal digest differs")
        row=c.auth.validate_artifact(json.loads(raw),expected[rid],p)
        if (row.get("functionVersion")!="8" or row.get("awsRequestId")!=r["awsRequestId"]
            or row.get("renderCheckpoint") or c.terminal_model_failure(row)!=r["modelFailure"]):
            raise ValueError("Geometry refusal does not reconcile with original result")
        rows[rid]=(i,r)
    return rows

def accepted_rows(intents,receipts,geometry=()):
    rows={};failed_key=c.PREFIX+"/ledger/"+PLAN+"/"+FAILED
    failure=receipts.get(failed_key,{})
    if (failure.get("status"),failure.get("attemptId"),failure.get("awsRequestId"),failure.get("error"))!=("failed",FAILED_ATTEMPT,FAILED_AWS,"Lambda function error"):
        raise ValueError("Original observer failure does not reconcile")
    for key,i in intents.items():
        if i["planSha256"]!=PLAN:continue
        r=receipts[key]
        if key==failed_key:continue
        if (is_native_timeout(r) and i["requestId"]!=FAILED) or (is_native_geometry_refusal(r) and i["requestId"] in geometry):continue
        if r.get("status")!="complete":raise ValueError("A different or subsequent failure requires exact separate reconciliation")
        if i["requestId"] in rows:raise ValueError("Duplicate completed frozen request")
        if i["requestId"]==FAILED and key!=failed_key+RETRY_SUFFIX:raise ValueError("Unrecognized observer retry identity")
        rows[i["requestId"]]=(i,r)
    return rows

def iter_primary_outcomes(storage):
    """Read the finished original cloud allocation without dispatch or writes."""
    from serverless.cloud_benchmark.corrected_outcomes import validated_artifact_outcome
    p=c.load_plan(storage,PLAN)
    intents,receipts=read_ledger(storage)
    geometry=retained_geometry_rows(storage,p,intents,receipts)
    successes=accepted_rows(intents,receipts,geometry)
    timeouts=timed_out_rows(intents,receipts)
    expected={t["id"]:t for t in p["requests"]}
    if (set(successes)&set(timeouts) or set(successes)&set(geometry)
            or set(timeouts)&set(geometry)
            or set(successes)|set(timeouts)|set(geometry)!=set(expected)):
        raise ValueError("Frozen cloud allocation is not reconciled")
    settled={**successes,**timeouts,**geometry}
    for task in p["requests"]:
        intent,receipt=settled[task["id"]]
        if (receipt["resultKey"]!=intent["resultKey"]
                or receipt["attemptId"]!=intent["attemptId"]):
            raise ValueError("Cloud receipt differs from original intent")
        raw=c.get_bytes(storage,intent["resultKey"])
        if hashlib.sha256(raw).hexdigest()!=receipt["sha256"]:
            raise ValueError("Original cloud artifact digest differs")
        row=json.loads(raw)
        if row.get("awsRequestId")!=receipt.get("awsRequestId") or row.get("functionVersion") not in ("7","8"):
            raise ValueError("Original cloud invocation identity differs")
        if task["id"]==FAILED and row.get("functionVersion")!="8":
            raise ValueError("Observer recovery version differs")
        normalized={**receipt,"requestId":intent["requestId"],"request":intent["request"]}
        outcome=validated_artifact_outcome(task,p,normalized,row,model_failure=c.terminal_model_failure(row))
        yield outcome, row["stages"]["final"] if outcome["outcome"]=="complete" else None


def effective_plan(storage,session):
    p=c.load_plan(storage,PLAN);cfg=p["configuration"]
    if cfg["function"]!=REPO+":7" or cfg["image"]!=REGISTRY+OLD_IMAGE:raise ValueError("Frozen original model configuration differs")
    ecr=session.client("ecr")
    def manifest(d):
        values=ecr.batch_get_image(repositoryName=REPO,imageIds=[{"imageDigest":d}],acceptedMediaTypes=["application/vnd.oci.image.manifest.v1+json"])["images"]
        if len(values)!=1:raise ValueError("Expected one private OCI manifest")
        return json.loads(values[0]["imageManifest"])
    old,new=manifest(OLD_IMAGE),manifest(NEW_IMAGE)
    if new["layers"][:-1]!=old["layers"] or len(new["layers"])!=len(old["layers"])+1 or new["layers"][-1]["size"]!=7728:raise ValueError("Observer delta is not the exact original inherited runtime")
    effective=deepcopy(p);effective["configuration"].update(function=REPO+":8",image=REGISTRY+NEW_IMAGE)
    c.verify_function(effective,session)
    revision={"version":"observer-only-recovery-v1","planSha256":PLAN,"originalFunction":cfg["function"],"originalImage":cfg["image"],"newFunction":effective["configuration"]["function"],"newImage":effective["configuration"]["image"],"unchangedRuntimeSnapshot":cfg["runtimeSnapshot"],"originalRenderPlanSha256":p["renderPlanSha256"],"originalFailure":{"requestId":FAILED,"attemptId":FAILED_ATTEMPT,"awsRequestId":FAILED_AWS,"reason":"Candidate matching decision differs after native final placement"},"delta":new["layers"][-1],"observerCommit":"38d84fe","files":{"serverless/benchmark/review_render_candidates.py":"1ada04e6b68a24267470e8beb009a98a3a0c3ac35758897e2429af34a6874a11","serverless/cloud_benchmark/handler.py":"16750f34a54032b91b07f6783c15ac4f1b1fb71fe80754313869b15c9a3816ce"}}
    c.immutable_json(storage,REVISION_KEY,revision)
    return effective

def reconcile_completed(storage,logs,p,task,intent,key):
    # Client timeout can occur after Lambda finishes. No call is repeated.
    for attempt in range(6):
        try:
            raw=c.get_bytes(storage,intent["resultKey"]);row=c.auth.validate_artifact(json.loads(raw),task,p)
            if row.get("functionVersion")!="8" or (row["status"]!="complete" and row.get("errorCode")!="TIMEOUT"):raise ValueError("Original result not a supported terminal exact version")
            aws=row["awsRequestId"]
            if not re.fullmatch(r"[\da-fA-F-]{36}",aws):raise ValueError("Invalid invocation ID")
            created=datetime.fromisoformat(intent["createdAt"])
            events=logs.filter_log_events(logGroupName="/aws/lambda/"+REPO,filterPattern='"'+aws+'"',startTime=int(created.timestamp()*1000)-15000)["events"]
            msgs=[e["message"] for e in events];reports=[m for m in msgs if m.startswith("REPORT RequestId: "+aws)]
            if sum(m.startswith("START RequestId: "+aws+" Version: 8") for m in msgs)!=1 or sum(m.startswith("END RequestId: "+aws) for m in msgs)!=1 or len(reports)!=1:raise ValueError("Missing original AWS START/END/REPORT")
            observed=[json.loads(m) for m in msgs if m.startswith('{') and '"stage": "placing"' in m]
            expected={k:task["request"][k] for k in ("seed","roomType","objectCount")}
            if len(observed)!=1 or observed[0].get("awsRequestId")!=aws or observed[0].get("request")!=expected:raise ValueError("Original AWS request differs")
            billed=re.search(r"Billed Duration:\s*([\d.]+) ms",reports[0]); assert billed
            seconds=float(billed[1])/1000;cfg=p["configuration"]
            receipt={"planSha256":PLAN,"attemptId":intent["attemptId"],"awsRequestId":aws,"billedSeconds":seconds,"costUSD":c.auth.invocation_cost(seconds,cfg["rateCard"],cfg["memoryMB"],cfg["ephemeralMB"]),"finishedAt":datetime.fromtimestamp(max(e["timestamp"] for e in events)/1000,UTC).isoformat(),"status":row["status"],"sha256":hashlib.sha256(raw).hexdigest(),"resultKey":intent["resultKey"],"generationSeconds":row.get("generationSeconds"),"reconciledFrom":"Original CloudWatch and private R2 after client read timeout"}
            candidate=p["renderCandidates"].get(task["id"])
            if row["status"]=="failed":
                receipt.update(errorCode="TIMEOUT",terminalFailure="native-placement-timeout")
                if not is_native_timeout(receipt) or row.get("renderCheckpoint"):raise ValueError("Failed result is not a genuine bounded native timeout")
            elif candidate:
                expected=eligible(row["stages"]["final"],candidate["criteria"])
                if row["selection"]!=candidate["expectedInventory"] or not decisions_equivalent(row["reviewRenderDecision"],expected):raise ValueError("Candidate evidence differs")
                if expected["eligible"]:
                    c.verify_archive(storage,row["renderCheckpoint"],intent["resultKey"].removesuffix(".json")+".zip");receipt["renderCheckpoint"]=row["renderCheckpoint"]
                elif row.get("renderCheckpoint"):raise ValueError("Unexpected archive")
            elif row.get("renderCheckpoint"):raise ValueError("Unplanned archive")
            identity={"attemptId":intent["attemptId"],"awsRequestId":aws,"executedVersion":"8","invokeApiRequestId":None,"logTail":"".join(msgs),"reconciledFrom":"Original CloudWatch after client read timeout"}
            try: existing=json.loads(c.get_bytes(storage,key+"/identity.json"))
            except ClientError as exc:
                if exc.response.get("ResponseMetadata",{}).get("HTTPStatusCode")!=404:raise
                c.immutable_json(storage,key+"/identity.json",identity)
            else:
                if any(existing.get(k)!=identity[k] for k in ("attemptId","awsRequestId","executedVersion")):raise ValueError("Existing invocation identity differs")
            c.immutable_json(storage,key+"/receipt.json",receipt);return receipt
        except Exception:
            if attempt==5:raise
            time.sleep(10)

def run(storage):
    session=boto3.Session(profile_name="hms",region_name=c.REGION)
    if session.client("sts").get_caller_identity()["Account"]!=c.ACCOUNT:raise ValueError("Wrong HMS account")
    p=effective_plan(storage,session);cfg=p["configuration"];lock=c.PREFIX+"/controller-lock.json";owner={"owner":uuid.uuid4().hex,"planSha256":PLAN,"observerRecovery":REVISION_KEY,"startedAt":c.now()};c.immutable_json(storage,lock,owner)
    try:
        intents,receipts=read_ledger(storage);geometry=retained_geometry_rows(storage,p,intents,receipts);prior=accepted_rows(intents,receipts,geometry);timeouts=timed_out_rows(intents,receipts);pending=set(timeouts)|set(geometry);spent=sum(r["costUSD"] for r in receipts.values());tasks=[t for t in p["requests"] if t["id"] not in prior and t["id"] not in pending];reserved=c.auth.invocation_cost(915,cfg["rateCard"],cfg["memoryMB"],cfg["ephemeralMB"])
        if set(prior)&pending or set(timeouts)&set(geometry) or (set(prior)|pending)-{t["id"] for t in p["requests"]}:raise ValueError("Unexpected completed request")
        print(json.dumps({"recoveredOriginalComplete":len(prior),"remaining":len(tasks),"retainedTimeouts":len(timeouts),"retainedGeometryRefusals":len(geometry),"totalPaidUSD":spent,"modelSource":cfg["runtimeSnapshot"]["sourceCommit"],"observerVersion":8}),flush=True)
        lambda_client=session.client("lambda",config=Config(read_timeout=930,connect_timeout=15,retries={"total_max_attempts":1},max_pool_connections=c.CONCURRENCY));logs=session.client("logs")
        def invoke(task):
            key=c.PREFIX+"/ledger/"+PLAN+"/"+task["id"]+(RETRY_SUFFIX if task["id"]==FAILED else "");attempt=uuid.uuid4().hex;req=task["request"];result=c.PREFIX+"/attempts/"+PLAN+"/soilie-"+req["roomType"]+"-"+str(req["seed"])+"/"+attempt+".json";intent={"attemptId":attempt,"requestId":task["id"],"request":req,"planSha256":PLAN,"resultKey":result,"reservedUSD":reserved,"createdAt":c.now(),"observerRecovery":REVISION_KEY};c.immutable_json(storage,key+"/intent.json",intent)
            try:return c.invoke(storage,lambda_client,p,task,intent,key)
            except ReadTimeoutError:return reconcile_completed(storage,logs,p,task,intent,key)
        if FAILED not in prior:
            if spent+reserved>c.BUDGET-c.INFRA_RESERVE:raise ValueError("Cap would be exceeded")
            retry=next(t for t in tasks if t["id"]==FAILED);r=invoke(retry);spent+=r["costUSD"]
            print(json.dumps({"exactObserverRetry":FAILED,"status":r["status"],"costUSD":r["costUSD"],"totalPaidUSD":spent}),flush=True)
            if r["status"]!="complete":raise RuntimeError("Exact observer retry failed; no further dispatch")
            tasks.remove(retry);prior[FAILED]=(None,r)
        active={};stopping=False;completed=len(prior)
        def stop(*_):
            nonlocal stopping
            stopping=True
        signal.signal(signal.SIGINT,stop);signal.signal(signal.SIGTERM,stop)
        with ThreadPoolExecutor(max_workers=c.CONCURRENCY) as pool:
            while tasks or active:
                while tasks and len(active)<c.CONCURRENCY and not stopping and spent+reserved*(len(active)+1)<=c.BUDGET-c.INFRA_RESERVE:
                    t=tasks.pop(0);active[pool.submit(invoke,t)]=t
                if not active:break
                done,_=wait(active,timeout=2,return_when=FIRST_COMPLETED)
                for f in done:
                    t=active.pop(f)
                    try:
                        r=f.result();spent+=r["costUSD"];completed+=int(r["status"]=="complete");stopping|=r["status"]!="complete" and not is_native_timeout(r) and not is_native_geometry_refusal(r)
                        print(json.dumps({"requestId":t["id"],"status":r["status"],"terminalFailure":r.get("terminalFailure"),"modelFailure":r.get("modelFailure"),"complete":completed,"target":len(p["requests"]),"totalPaidUSD":spent}),flush=True)
                    except Exception as e:stopping=True;print(json.dumps({"requestId":t["id"],"status":"uncertain","errorType":type(e).__name__}),flush=True)
        if stopping or tasks:raise RuntimeError("Campaign stopped; original evidence retained, no silent retry")
        a,b=read_ledger(storage);geometry=retained_geometry_rows(storage,p,a,b);rows=accepted_rows(a,b,geometry);timeouts=timed_out_rows(a,b);pending=set(timeouts)|set(geometry)
        if set(rows)&pending or set(timeouts)&set(geometry) or set(rows)|pending!={t["id"] for t in p["requests"]}:raise RuntimeError("Frozen allocation incomplete")
        print(json.dumps({"complete":len(rows),"target":len(p["requests"]),"pendingNativeTimeouts":sorted(timeouts),"pendingGeometryRefusals":sorted(geometry),"totalPaidUSD":spent}),flush=True)
        if pending:raise RuntimeError("Original failed rooms retained and still require completion; no substitute seed")
    finally:
        if json.loads(c.get_bytes(storage,lock))==owner:storage.delete_object(Bucket=c.R2_BUCKET,Key=lock)
        else:raise RuntimeError("Controller lock not owned")

if __name__=="__main__":
    a=argparse.ArgumentParser(description=__doc__);a.add_argument("--credential-file",required=True);args=a.parse_args();run(c.r2_client(args.credential_file))

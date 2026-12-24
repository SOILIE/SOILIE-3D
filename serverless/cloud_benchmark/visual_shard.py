"""Scoped native render continuation; consumes one exact placed checkpoint, never places rooms."""
import hashlib
import json
import os
from pathlib import Path
import re
import subprocess
import tempfile
from urllib.parse import urlsplit,parse_qs,unquote
from urllib.request import Request,build_opener
import zipfile

from serverless.cloud_benchmark.r2_direct_contract import (
    PREFIX,R2_BUCKET,R2_HOST,NoRedirect,validate_upload,upload_exact,
)

CHECKPOINT_FILES={"placed-scene.blend","placed-scene.json","request.json","selection.json",
                  "input.json","capture.json","worker.json","process.log"}
EXTRA_CHECKPOINT_FILES={"checkpoint-restore.json","checkpoint-restore.log"}
MAX_CHECKPOINT_BYTES=600*1024*1024
MAX_SHARD_FRAMES=4

def validate_download(download,request,allowed_host=R2_HOST):
    if not isinstance(download,dict) or set(download)!={"key","url","sha256","bytes"}:
        raise ValueError("Expected one exact checkpoint")
    key=download["key"];identity="soilie-"+request["roomType"]+"-"+str(request["seed"])
    pattern=rf"{PREFIX}/attempts/[0-9a-f]{{64}}/{re.escape(identity)}/[0-9a-f]{{32}}\.zip"
    if not isinstance(key,str) or not re.fullmatch(pattern,key):raise ValueError("Checkpoint key differs")
    if not re.fullmatch("[0-9a-f]{64}",download["sha256"]) or type(download["bytes"]) is not int or not 0<download["bytes"]<=MAX_CHECKPOINT_BYTES:
        raise ValueError("Checkpoint byte identity invalid")
    url=urlsplit(download["url"]);query=parse_qs(url.query)
    if (url.scheme!="https" or url.netloc!=allowed_host or url.fragment
        or unquote(url.path)!=f"/{R2_BUCKET}/{key}"
        or query.get("X-Amz-Algorithm")!=["AWS4-HMAC-SHA256"]
        or not query.get("X-Amz-Signature") or query.get("X-Amz-SignedHeaders")!=["host"]):
        raise ValueError("Expected exact scoped checkpoint GET")
    if not 1<=int(query.get("X-Amz-Expires",["0"])[0])<=1200:
        raise ValueError("Checkpoint GET expires outside bounded attempt")
    return key

def digest_file(path):
    h=hashlib.sha256();size=0
    with path.open("rb") as f:
        for chunk in iter(lambda:f.read(1024*1024),b""):
            h.update(chunk);size+=len(chunk)
    return h.hexdigest(),size

def fetch_checkpoint(download,request,work,allowed_host):
    validate_download(download,request,allowed_host)
    target=work/"checkpoint.zip"
    h=hashlib.sha256();size=0
    with build_opener(NoRedirect()).open(Request(download["url"],method="GET"),timeout=120) as response, target.open("wb") as output:
        for chunk in iter(lambda:response.read(1024*1024),b""):
            size+=len(chunk)
            if size>download["bytes"]:raise ValueError("Checkpoint size exceeded")
            h.update(chunk);output.write(chunk)
    if (h.hexdigest(),size)!=(download["sha256"],download["bytes"]):
        raise ValueError("Exact checkpoint download differs")
    with zipfile.ZipFile(target) as z:
        names=z.namelist()
        if len(names)!=len(set(names)) or not CHECKPOINT_FILES<=(set(names)-{"bundle-manifest.json"}) or not set(names)<=CHECKPOINT_FILES|EXTRA_CHECKPOINT_FILES|{"bundle-manifest.json"}:
            raise ValueError("Checkpoint components differ")
        if sum(x.file_size for x in z.infolist())>MAX_CHECKPOINT_BYTES:raise ValueError("Checkpoint expanded size too large")
        manifest=json.loads(z.read("bundle-manifest.json"))
        if {r["file"] for r in manifest}!=set(names)-{"bundle-manifest.json"}:raise ValueError("Checkpoint manifest differs")
        for r in manifest:
            name=r["file"];dest=work/name
            with z.open(name) as source,dest.open("wb") as output:
                for chunk in iter(lambda:source.read(1024*1024),b""):output.write(chunk)
            if digest_file(dest)!=(r["sha256"],r["bytes"]):raise ValueError("Checkpoint component differs")
    target.unlink()
    # Bind the exact scientific request and restored placement evidence.
    from serverless.benchmark.render_checkpoint import canonical_hash,layout_evidence
    saved=json.loads((work/"request.json").read_bytes())
    if any(saved.get(k)!=request[k] for k in ("seed","roomType","objectCount")):raise ValueError("Checkpoint request differs")
    state=json.loads((work/"placed-scene.json").read_bytes())
    capture=json.loads((work/"capture.json").read_bytes())
    if state["placementSha256"]!=canonical_hash(layout_evidence(capture["stages"]["final"])):
        raise ValueError("Checkpoint placement hash differs")
    return state

def run_visual_shard(event,context,runtime,allowed_host):
    if set(event)!={"seed","roomType","objectCount","visualShard"}:raise ValueError("Invalid visual shard event")
    request={k:event[k] for k in ("seed","roomType","objectCount")}
    spec=event["visualShard"]
    if not isinstance(spec,dict) or set(spec)!={"checkpoint","frames","upload"}:raise ValueError("Invalid visual shard spec")
    frames=spec["frames"]
    if not isinstance(frames,list) or not 1<=len(frames)<=MAX_SHARD_FRAMES or any(type(i) is not int or i<0 for i in frames) or frames!=sorted(set(frames)):
        raise ValueError("Choose 1–4 sorted distinct native shots")
    validate_upload(spec["upload"],request,allowed_host,kind="render")
    if spec["upload"]["key"]==spec["checkpoint"]["key"]:raise ValueError("Visual output cannot overwrite checkpoint")
    with tempfile.TemporaryDirectory(prefix="visual-",dir="/tmp") as name:
        work=Path(name);state=fetch_checkpoint(spec["checkpoint"],request,work,allowed_host)
        if max(frames)>=4*len(state["inputs"])+2:raise ValueError("Shot outside native sequence")
        for rel in ("assets","modules","data"):
            (work/rel).symlink_to(Path(runtime)/rel,target_is_directory=True)
        env=os.environ.copy();env["PWD"]=str(work);env["PYTHONHASHSEED"]="0"
        env["PYTHONPATH"]=os.pathsep.join(("/var/task",str(runtime)))
        command=[os.environ["BLENDER_PATH"],"--background",str(work/"placed-scene.blend"),"--threads","1","--python-exit-code","2","--python",
                 "/var/task/serverless/benchmark/render_checkpoint.py","--","--checkpoint-dir",str(work),"--frames",",".join(map(str,frames))]
        with (work/"render-shard.log").open("wb") as log:
            subprocess.run(command,cwd=work,env=env,stdout=log,stderr=subprocess.STDOUT,
                           timeout=max(1,min(860,context.get_remaining_time_in_millis()/1000-30)),check=True)
        result=json.loads((work/"render-result.json").read_bytes())
        if result.get("renderedFrameIndices")!=frames or result.get("totalShots")!=4*len(state["inputs"])+2:
            raise ValueError("Rendered native shot identity differs")
        output=Path(result["path"]).resolve()
        if not output.is_relative_to(work.resolve()):raise ValueError("Output escaped shard workspace")
        total=result["totalShots"];prefix=result["filename"]
        if Path(prefix).name!=prefix:raise ValueError("Invalid native frame names")
        expected={"01_birds_eye_view.png" if i==0 else "02_birds_eye_view.png" if i==total-1 else f"{prefix}_{i:04d}.png" for i in frames}
        if {p.name for p in output.glob("*.png")}!=expected:raise ValueError("Rendered PNG set differs")
        files=[(output/x,x) for x in sorted(expected)]
        files.extend([(output/"00_blender_inputs.json","00_blender_inputs.json"),(work/"render-shard.log","render-shard.log")])
        # The ephemeral path is not part of the cross-shard native output identity.
        result.pop("path",None)
        (work/"render-result.json").write_text(json.dumps(result,separators=(",",":")),encoding="utf-8")
        files.append((work/"render-result.json","render-result.json"))
        manifest=[{"file":n,"sha256":digest_file(p)[0],"bytes":p.stat().st_size} for p,n in files]
        meta={"schemaVersion":1,"checkpointSha256":spec["checkpoint"]["sha256"],"placementSha256":state["placementSha256"],"frames":frames,"totalShots":total,"files":manifest,"awsRequestId":context.aws_request_id}
        archive=work/"native-visual-shard.zip"
        with zipfile.ZipFile(archive,"w",zipfile.ZIP_DEFLATED,compresslevel=3) as z:
            for p,n in files:z.write(p,n)
            z.writestr("visual-shard-manifest.json",json.dumps(meta,separators=(",",":")))
        raw=archive.read_bytes();sha=hashlib.sha256(raw).hexdigest()
        key=upload_exact(spec["upload"],request,raw,allowed_host=allowed_host,kind="render")
        return {"key":key,"sha256":sha,"bytes":len(raw),"frames":frames,"awsRequestId":context.aws_request_id}

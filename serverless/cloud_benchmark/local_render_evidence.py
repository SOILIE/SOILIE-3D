"""Archive optional native local review checkpoints without repeating placement."""
import hashlib
import json
from pathlib import Path
import shutil
import tempfile
import zipfile

from serverless.benchmark.render_checkpoint import canonical_hash, layout_evidence
from serverless.benchmark.review_render_candidates import eligible, decisions_equivalent
from serverless.cloud_benchmark.checkpoint import write_json
from serverless.cloud_benchmark.local_r2_evidence import key_for, bucket_for


REQUIRED = ("placed-scene.blend", "placed-scene.json", "request.json", "selection.json",
            "input.json", "capture.json", "worker.json", "process.log")


def decision(plan, attempt, row):
    candidate = plan["renderCandidates"].get(attempt["requestId"])
    if row["status"] != "complete":
        return False
    if candidate is None:
        if row.get("reviewRenderDecision") or row.get("mode") == "checkpoint":
            raise ValueError("Unplanned local review checkpoint")
        return False
    if (row.get("selection") != candidate["expectedInventory"] or not decisions_equivalent(
            row.get("reviewRenderDecision"), eligible(row["stages"]["final"], candidate["criteria"]))):
        raise ValueError("Original local candidate membership differs")
    required = row["reviewRenderDecision"]["eligible"]
    if required != (row.get("mode") == "checkpoint"):
        raise ValueError("Candidate checkpoint does not match frozen decision")
    return required


def stream_digest(stream):
    digest = hashlib.sha256()
    count = 0
    for chunk in iter(lambda:stream.read(1024*1024), b""):
        digest.update(chunk)
        count += len(chunk)
    return digest.hexdigest(), count


def verify_raw_bundle(file, row, request, receipt):
    file.seek(0)
    if stream_digest(file) != (receipt["sha256"], receipt["bytes"]):
        raise ValueError("Native checkpoint ZIP digest differs")
    file.seek(0)
    with zipfile.ZipFile(file) as z:
        manifest = json.loads(z.read("bundle-manifest.json"))
        if (manifest != receipt["files"] or len(manifest) != len(REQUIRED)
                or sorted(z.namelist()) != sorted([*REQUIRED, "bundle-manifest.json"])
                or sorted(r["file"] for r in manifest) != sorted(REQUIRED)):
            raise ValueError("Native checkpoint manifest differs")
        capture = json.loads(z.read("capture.json"))
        state = json.loads(z.read("placed-scene.json"))
        expected = canonical_hash(layout_evidence(row["stages"]["final"]))
        if (state.get("schemaVersion") != 1 or state.get("placementSha256") != expected
                or canonical_hash(layout_evidence(capture["stages"]["final"])) != expected
                or json.loads(z.read("request.json")) != request
                or json.loads(z.read("selection.json"))["objects"] != row["selection"]):
            raise ValueError("Native checkpoint is not the original placement")
        for member in manifest:
            with z.open(member["file"]) as stream:
                if stream_digest(stream) != (member["sha256"], member["bytes"]):
                    raise ValueError("Native checkpoint component differs")


def archive_key(plan, attempt):
    return key_for(plan, attempt).removesuffix(".json") + ".checkpoint.zip"


def verify_remote(storage, plan, attempt, row, receipt):
    if (not receipt or receipt["key"] != archive_key(plan, attempt)
            or receipt["bucket"] != bucket_for(plan)):
        raise ValueError("Native checkpoint storage identity differs")
    response = storage.get_object(Bucket=bucket_for(plan), Key=receipt["key"])
    stream = response["Body"]
    try:
        with tempfile.SpooledTemporaryFile(max_size=32*1024*1024) as archive:
            shutil.copyfileobj(stream, archive, length=1024*1024)
            verify_raw_bundle(archive, row, attempt["request"], receipt)
    finally:
        stream.close()


def archive_candidate(root, plan, attempt, row, storage):
    required = decision(plan, attempt, row)
    root = Path(root).resolve()
    folder = (root / attempt["directory"]).resolve()
    if folder != root / "attempts" / attempt["requestId"] / "0001" or not folder.is_relative_to(root):
        raise ValueError("Unexpected candidate work directory")
    work = folder / "work-00000"
    sidecar = folder / "review-checkpoint.remote.json"
    if not required:
        if sidecar.exists() or attempt.get("renderCheckpoint"):
            raise ValueError("Unexpected checkpoint for noncandidate")
        return
    if storage is None:
        raise ValueError("Private native checkpoint storage required")
    key = archive_key(plan, attempt)
    if sidecar.exists():
        receipt = json.loads(sidecar.read_bytes())
        verify_remote(storage, plan, attempt, row, receipt)
    else:
        if work.is_symlink() or work.resolve() != work or not work.is_dir():
            raise ValueError("Original native checkpoint directory unavailable")
        manifest = []
        with tempfile.SpooledTemporaryFile(max_size=32*1024*1024) as archive:
            with zipfile.ZipFile(archive, "w", compression=zipfile.ZIP_DEFLATED, compresslevel=3) as z:
                for name in REQUIRED:
                    path = work / name
                    if path.is_symlink() or not path.is_file() or path.resolve() != path or not path.stat().st_size:
                        raise ValueError("Incomplete native checkpoint component: " + name)
                    with path.open("rb") as stream:
                        sha, size = stream_digest(stream)
                    manifest.append({"file":name, "sha256":sha, "bytes":size})
                    z.write(path, name)
                z.writestr(zipfile.ZipInfo("bundle-manifest.json", (1980,1,1,0,0,0)), json.dumps(manifest,separators=(",",":")))
            archive.seek(0)
            sha, size = stream_digest(archive)
            receipt = {"key":key, "bucket":bucket_for(plan), "sha256":sha, "bytes":size, "files":manifest}
            verify_raw_bundle(archive, row, attempt["request"], receipt)
            archive.seek(0)
            try:
                storage.put_object(Bucket=bucket_for(plan), Key=key, Body=archive,
                                   ContentType="application/zip", IfNoneMatch="*")
            except Exception as exc:
                if getattr(exc,"response",{}).get("Error",{}).get("Code") not in ("412","PreconditionFailed"):
                    raise
            verify_remote(storage, plan, attempt, row, receipt)
        write_json(sidecar, receipt)
    attempt["renderCheckpoint"] = receipt
    # The only removable directory is the exact, verified original scratch.
    if work.exists():
        if work.is_symlink() or work.resolve() != work or not work.is_relative_to(root):
            raise ValueError("Unsafe native checkpoint scratch path")
        for member in receipt["files"]:
            path = work/member["file"]
            if not path.exists() and not path.is_symlink():
                # Receipt was written before cleanup, allowing crash recovery.
                continue
            if path.is_symlink() or path.resolve() != path:
                raise ValueError("Native checkpoint component path changed")
            with path.open("rb") as stream:
                if stream_digest(stream) != (member["sha256"], member["bytes"]):
                    raise ValueError("Native checkpoint work changed before cleanup")
        shutil.rmtree(work)
    return receipt

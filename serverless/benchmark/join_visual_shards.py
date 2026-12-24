"""Join actual disjoint native visual shards; no synthesis of missing frames."""
import hashlib
import json
from pathlib import Path
import zipfile

from serverless.benchmark.finish_render_checkpoint import finish

def combine(shard_paths,checkpoint_dir,runtime,work):
    work=Path(work).resolve();checkpoint_dir=Path(checkpoint_dir).resolve()
    state=json.loads((checkpoint_dir/"placed-scene.json").read_bytes())
    output=work/"output"/"1";output.mkdir(parents=True,exist_ok=False)
    seen=set();base=None;source_inputs=None;checkpoint_sha=None
    for path in shard_paths:
        with zipfile.ZipFile(path) as z:
            m=json.loads(z.read("visual-shard-manifest.json"))
            if m["placementSha256"]!=state["placementSha256"] or m["totalShots"]!=4*len(state["inputs"])+2:
                raise ValueError("Visual shard belongs to a different placement")
            if checkpoint_sha is None:checkpoint_sha=m["checkpointSha256"]
            if checkpoint_sha!=m["checkpointSha256"] or set(m["frames"]) & seen:
                raise ValueError("Visual shards overlap or differ in checkpoint")
            seen.update(m["frames"])
            names=z.namelist()
            if len(names)!=len(set(names)) or set(names)!={"visual-shard-manifest.json",*(r["file"] for r in m["files"])}:
                raise ValueError("Visual shard manifest differs")
            for x in m["files"]:
                raw=z.read(x["file"])
                if len(raw)!=x["bytes"] or hashlib.sha256(raw).hexdigest()!=x["sha256"]:raise ValueError("Visual shard component differs")
                if x["file"].endswith(".png"):
                    if Path(x["file"]).name!=x["file"] or (output/x["file"]).exists():raise ValueError("Unexpected duplicate frame")
                    (output/x["file"]).write_bytes(raw)
            r=json.loads(z.read("render-result.json"));indices=r.pop("renderedFrameIndices")
            if indices!=m["frames"]:raise ValueError("Shot receipt differs")
            if base is None:base=r
            if base!=r:raise ValueError("Original native render result differs across shards")
            inp=z.read("00_blender_inputs.json")
            if source_inputs is None:source_inputs=inp
            if source_inputs!=inp:raise ValueError("Original inputs differ across shards")
    if base is None or seen!=set(range(base["totalShots"])):raise ValueError("Native output not complete")
    (output/"00_blender_inputs.json").write_bytes(source_inputs)
    base["path"]=str(output)
    (checkpoint_dir/"render-result.json").write_text(json.dumps(base,separators=(",",":")),encoding="utf-8")
    return finish(runtime,checkpoint_dir,work)

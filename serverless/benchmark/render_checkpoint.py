"""Native placement checkpoint and exact render-only continuation (Blender Python)."""
from pathlib import Path
import hashlib
import json
import random

# Avoid importing bpy in ordinary Python tests.
def canonical_hash(value):
    return hashlib.sha256(json.dumps(value,sort_keys=True,separators=(",",":")).encode()).hexdigest()

def layout_evidence(stage):
    fields={"support","frontDirection","frontConvention"}
    return {"units":stage["units"],"room":stage["room"],
            "objects":[{k:v for k,v in item.items() if k not in fields} for item in stage["objects"]]}

def as_tuple(value):
    return tuple(as_tuple(x) for x in value) if isinstance(value,list) else value

def save_checkpoint(directory,og_inputs,inputs,params,colors,walls,entrance,stage):
    import bpy
    directory=Path(directory)
    # Keep the original insertion order: the native animation shuffles these keys.
    rows={}
    for name,row in inputs.items():
        obj=row["blender_obj"]
        rows[name]={**{k:v for k,v in row.items() if k!="blender_obj"},"blenderObjectName":obj.name}
    state={"schemaVersion":1,"ogInputs":og_inputs,"inputs":rows,"params":params,
           "colors":{k:list(v) for k,v in colors.items()},"walls":[w.name for w in walls],
           "entrance":entrance,"pythonRandomState":random.getstate(),
           "placementSha256":canonical_hash(layout_evidence(stage))}
    # Fail before archive if there are any unexpected non-serializable native fields.
    raw=json.dumps(state,separators=(",",":")).encode()
    checkpoint=directory/"placed-scene.blend"
    bpy.ops.wm.save_as_mainfile(filepath=str(checkpoint),copy=True,compress=True)
    if not checkpoint.is_file() or not checkpoint.stat().st_size:raise RuntimeError("Native Blender checkpoint was not saved")
    (directory/"placed-scene.json").write_bytes(raw)

def render_checkpoint(directory,model,verify_only=False,frame_indices=None):
    import bpy
    from mathutils import Vector
    from serverless.benchmark.capture_model import snapshot
    directory=Path(directory)
    state=json.loads((directory/"placed-scene.json").read_bytes())
    if state["schemaVersion"]!=1:raise ValueError("Wrong checkpoint schema")
    if Path(bpy.data.filepath).resolve()!= (directory/"placed-scene.blend").resolve():
        raise ValueError("The exact placed-scene Blender file must already be loaded")
    inputs={}
    for name,row in state["inputs"].items():
        obj=bpy.data.objects.get(row["blenderObjectName"])
        if obj is None:raise RuntimeError("Checkpoint is missing native object "+name)
        inputs[name]={**{k:v for k,v in row.items() if k!="blenderObjectName"},"blender_obj":obj}
    walls=[bpy.data.objects[name] for name in state["walls"]]
    bpy.context.view_layer.update()
    actual=snapshot(inputs,"final")
    if canonical_hash(layout_evidence(actual))!=state["placementSha256"]:
        raise RuntimeError("Loaded native checkpoint geometry differs")
    if verify_only:
        (directory/"checkpoint-restore.json").write_text(json.dumps({"placementSha256":state["placementSha256"],"exactNativeGeometryRestored":True},separators=(",",":")),encoding="utf-8")
        return None
    random.setstate(as_tuple(state["pythonRandomState"]))
    colors={k:Vector(v) for k,v in state["colors"].items()}
    # A shard can omit the first ordinary still, so Blender may not create
    # the otherwise fresh output directory before the native input JSON.
    Path("output").mkdir(exist_ok=True)
    original_folder=model.generate_next_output_folder
    def initialized_folder():
        folder=original_folder()
        (Path("output")/folder).mkdir(exist_ok=False)
        return folder
    model.generate_next_output_folder=initialized_folder
    result=model.render_placed_scene(state["ogInputs"],inputs,state["params"],colors,walls,state["entrance"],None,frame_indices=frame_indices)
    (directory/"render-result.json").write_text(json.dumps(result,separators=(",",":")),encoding="utf-8")
    return result

def main():
    import argparse,importlib.util,sys
    root=str(Path(__file__).resolve().parents[2])
    if root not in sys.path:sys.path.insert(0,root)
    # Match capture_model.main: render.py intentionally imports its original standalone modules.
    module_root=str(Path.cwd()/"modules")
    if module_root not in sys.path:sys.path.insert(0,module_root)
    parser=argparse.ArgumentParser()
    parser.add_argument("--checkpoint-dir",type=Path,required=True)
    parser.add_argument("--verify-only",action="store_true")
    parser.add_argument("--frames",help="Comma-separated native shot indices; default is complete visual output")
    a=parser.parse_args(sys.argv[sys.argv.index("--")+1:])
    spec=importlib.util.spec_from_file_location("observed_model","modules/render.py")
    model=importlib.util.module_from_spec(spec);spec.loader.exec_module(model)
    render_checkpoint(a.checkpoint_dir,model,a.verify_only,[int(x) for x in a.frames.split(",")] if a.frames else None)

if __name__=="__main__":main()

"""Complete the original GIF and placement CSV after all native visual shots exist."""
from pathlib import Path
import argparse
import csv
import json
from serverless.common.model_runtime import animate_model_output

def finish(runtime,checkpoint_dir,work_dir):
    work=Path(work_dir).resolve()
    result=json.loads((Path(checkpoint_dir)/"render-result.json").read_bytes())
    output=Path(result["path"]).resolve()
    if not output.is_relative_to(work) or not output.is_dir():raise ValueError("Output must remain in the scoped visual workspace")
    name=result["filename"]
    if not name or Path(name).name!=name:raise ValueError("Invalid native render name")
    state=json.loads((Path(checkpoint_dir)/"placed-scene.json").read_bytes())
    n=4*len(state["inputs"])
    expected={f"{name}_{i:04d}.png" for i in range(1,n+1)}
    observed={p.name for p in output.glob(f"{name}_*.png")}
    if observed!=expected or not all((output/x).is_file() for x in ("00_blender_inputs.json","01_birds_eye_view.png","02_birds_eye_view.png")):
        raise ValueError("Native full output is incomplete; do not synthesize missing frames")
    gif=animate_model_output(Path(runtime).resolve(),name,output)
    if not gif.is_file():raise RuntimeError("Native GIF was not created")
    rows=result["data"]
    with (output/f"{name}.csv").open("w",newline="",encoding="utf-8") as f:
        writer=csv.DictWriter(f,fieldnames=list(rows[0]));writer.writeheader();writer.writerows(rows)
    return output

def main():
    p=argparse.ArgumentParser()
    p.add_argument("--runtime",required=True);p.add_argument("--checkpoint-dir",required=True);p.add_argument("--work-dir",required=True)
    a=p.parse_args();print(finish(a.runtime,a.checkpoint_dir,a.work_dir))
if __name__=="__main__":main()

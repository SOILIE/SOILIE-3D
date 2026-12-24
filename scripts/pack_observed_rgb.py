"""Pack the complete checked RGB recollection exactly; never publish partial data."""
import argparse
from contextlib import closing
import hashlib
import json
from pathlib import Path
import sqlite3
import numpy as np


def digest(path):
    h=hashlib.sha256()
    with path.open("rb") as stream:
        for block in iter(lambda:stream.read(1024*1024),b""):
            h.update(block)
    return h.hexdigest()


def pack(root, destination, expected_frames=864):
    root,destination=Path(root),Path(destination)
    receipt=json.loads((root/"palette-receipt.json").read_text())
    if receipt["frameCount"] != expected_frames or digest(root/"object_colors.csv") != receipt["sha256"]:
        raise ValueError("Require verified complete original RGB recollection")
    if destination.exists():
        raise FileExistsError(destination)
    with closing(sqlite3.connect((root/"exact-rgb.sqlite").resolve().as_uri()+"?mode=ro",uri=True)) as db:
        frame_count,frame_pixels=db.execute("SELECT COUNT(*),SUM(count) FROM frame").fetchone()
        row_count,pixel_count,category_count=db.execute("SELECT COUNT(*),SUM(count),COUNT(DISTINCT category) FROM pixel").fetchone()
        if (frame_count,pixel_count,category_count)!=(receipt["frameCount"],receipt["pixels"],receipt["categories"]) or frame_pixels!=pixel_count:
            raise ValueError("Complete palette receipt and stored counts disagree")
        categories=[]; offsets=[0]; colors=[]; counts=[]
        groups={}
        for (category,) in db.execute("SELECT DISTINCT category FROM pixel"):
            groups.setdefault(category.lower(),[]).append(category)
        for label,raw_labels in sorted(groups.items()):
            placeholders=",".join("?" for _ in raw_labels)
            query=f"SELECT rgb,SUM(count) FROM pixel WHERE category IN ({placeholders}) GROUP BY rgb ORDER BY rgb"
            data=np.fromiter(db.execute(query,raw_labels),dtype=np.dtype([("rgb","<u4"),("count","<u8")]))
            categories.append(label)
            colors.append(data["rgb"]); counts.append(data["count"])
            offsets.append(offsets[-1]+len(data))
        packed_rows=offsets[-1]
        if sorted(categories)!=categories or packed_rows>row_count:
            raise ValueError("Palette group order/row count mismatch")
    partial=destination.with_suffix(destination.suffix+".partial")
    with partial.open("wb") as stream:
        np.savez_compressed(stream,categories=np.asarray(categories),
            offsets=np.asarray(offsets,dtype=np.uint64),
            rgb=np.concatenate(colors),counts=np.concatenate(counts))
    # Prove exact integer count conservation after encoding, not just a successful write.
    with np.load(partial,allow_pickle=False) as data:
        if len(data["rgb"])!=packed_rows or int(data["counts"].sum(dtype=np.uint64))!=pixel_count:
            raise ValueError("Packed palette mismatch")
    partial.replace(destination)
    result={**receipt,"packedSha256":digest(destination),"packedRows":packed_rows,"packedBytes":destination.stat().st_size}
    destination.with_suffix(".receipt.json").write_text(json.dumps(result,indent=2),encoding="utf-8")
    return result


if __name__=="__main__":
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("--source",type=Path,required=True)
    p.add_argument("--output",type=Path,required=True)
    args=p.parse_args()
    print(json.dumps(pack(args.source,args.output),indent=2))

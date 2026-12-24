"""Rebuild the appearance distribution from verified native RGB/annotation pairs.

No geometry relations or archived study outputs are rewritten. A resumable
histogram store aggregates exact RGB frequencies; final CSV is emitted only
when every frame in the frozen source inventory is present.
"""
import argparse
import csv
import hashlib
import io
import json
from pathlib import Path
import sqlite3
import sys
import time
from urllib.error import HTTPError, URLError
from urllib.request import urlopen

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from PIL import Image
from modules.color_sampling import annotated_pixel_histogram, COLOR_COLUMNS
from modules.object_identity import normalize_object_class, normalize_instance_id


def sha(data):
    return hashlib.sha256(data).hexdigest()


def checked(data, digest, size=None):
    if (size is not None and len(data) != size) or sha(data) != digest:
        raise ValueError("Scientific source bytes do not match the frozen receipt")
    return data


def regions_for_frame(annotation, frame_index, origin):
    objects = annotation["objects"]
    regions = {}
    for poly in annotation["frames"][frame_index]["polygon"]:
        index = poly["object"]
        if type(index) is not int or not 0 <= index < len(objects) or not objects[index]:
            raise ValueError("Invalid source object identity")
        category, sep, instance = objects[index]["name"].partition(":")
        category = normalize_object_class(category)
        instance = normalize_instance_id(instance if sep else str(index))
        key = (category, instance)
        if len(poly["x"]) != len(poly["y"]):
            raise ValueError("Inconsistent source polygon")
        vertices = [(round(x)-origin, round(y)-origin) for x,y in zip(poly["x"],poly["y"])]
        regions.setdefault(key, (category, []))[1].append(vertices)
    return regions


def run(receipts, source_root, output, selected, fetch_princeton):
    receipts, source_root, output = [Path(p).resolve() for p in (receipts,source_root,output)]
    output.mkdir(parents=True, exist_ok=True)
    records = sorted((receipts/"scene-receipts").glob("*/*.json"))
    if not records:
        raise ValueError("No frozen source scene receipts")
    inventory_names = ["sun3d-files.json","washington-files.json"]
    manifest = sha(b"".join(bytes.fromhex(sha(p.read_bytes())) for p in records+[receipts/n for n in inventory_names]))
    sun = {r["source"]["url"]:r for r in json.loads((receipts/inventory_names[0]).read_text())["files"]}
    washington = {r["path"]:r for r in json.loads((receipts/inventory_names[1]).read_text())["files"]}
    db = sqlite3.connect(output/"exact-rgb.sqlite")
    db.executescript("""
        CREATE TABLE IF NOT EXISTS meta (key TEXT PRIMARY KEY, value TEXT NOT NULL);
        CREATE TABLE IF NOT EXISTS frame (identity TEXT PRIMARY KEY, source_sha TEXT NOT NULL, count INTEGER NOT NULL);
        CREATE TABLE IF NOT EXISTS pixel (category TEXT, rgb INTEGER, count INTEGER NOT NULL, PRIMARY KEY(category,rgb)) WITHOUT ROWID;
    """)
    saved = db.execute("SELECT value FROM meta WHERE key='source_manifest'").fetchone()
    if saved and saved[0] != manifest:
        raise ValueError("Different source manifest; use a new output directory")
    with db:
        db.execute("INSERT OR IGNORE INTO meta VALUES ('source_manifest',?)",(manifest,))
    expected = set()
    for p in records:
        scene = json.loads(p.read_text(encoding="utf-8"))
        dataset = scene["dataset"]
        expected.update(f"{dataset}/{frame['scene']}/{frame['jsonFrameIndex']}" for frame in scene["frames"])
        if selected != "all" and dataset != selected:
            continue
        annotation_path = source_root/"json"/dataset/scene["annotation"]
        if not annotation_path.is_file() and dataset == "princeton":
            annotation_path = ROOT/"json"/dataset/scene["annotation"]
        annotation = json.loads(checked(annotation_path.read_bytes(),scene["annotationSha256"]))
        for f in scene["frames"]:
            identity = f"{dataset}/{f['scene']}/{f['jsonFrameIndex']}"
            name = f["image"]["name"]
            relative = f"data/{dataset}/{f['scene']}/image/{name}"
            local = source_root/relative
            if dataset == "princeton":
                url = f"https://sun3d.cs.princeton.edu/data/{f['scene']}/image/{name}"
                rec = sun[url]
                digest, size = rec["sha256"], rec["source"]["bytes"]
            else:
                rec = washington[relative]
                digest, size = rec["sha256"], rec["bytes"]
            old = db.execute("SELECT source_sha FROM frame WHERE identity=?",(identity,)).fetchone()
            if old:
                if old[0] != digest:
                    raise ValueError("Prior frame source identity mismatch")
                continue
            if local.is_file():
                raw = local.read_bytes()
            elif dataset == "princeton" and fetch_princeton:
                # Exact public source URL and expected byte length from the
                # original receipt. Never save an unbounded response.
                for attempt in range(5):
                    try:
                        with urlopen(url, timeout=45) as response:
                            raw = response.read(size+1)
                        break
                    except (HTTPError, URLError) as error:
                        if attempt == 4 or isinstance(error, HTTPError) and error.code not in (408,429,500,502,503,504):
                            raise
                        time.sleep(2 ** attempt)
            else:
                raise FileNotFoundError(local)
            with Image.open(io.BytesIO(checked(raw,digest,size))) as image:
                regions = regions_for_frame(annotation,f["jsonFrameIndex"],f["sourceGeometry"]["pixelOrigin"])
                rows = annotated_pixel_histogram(image,regions)
            pixels = sum(row["count"] for row in rows)
            with db:
                db.executemany("INSERT INTO pixel VALUES (?,?,?) ON CONFLICT(category,rgb) DO UPDATE SET count=count+excluded.count",
                    [(r["object_name"],(r["R"]<<16)|(r["G"]<<8)|r["B"],r["count"]) for r in rows])
                db.execute("INSERT INTO frame VALUES (?,?,?)",(identity,digest,pixels))
            print(f"{identity}: {pixels} annotated pixels",flush=True)
    got = {row[0] for row in db.execute("SELECT identity FROM frame")}
    if not got <= expected:
        raise ValueError("Unexpected frame identity in histogram")
    print(f"Verified {len(got)}/{len(expected)} original source frames",flush=True)
    if got != expected:
        return
    path = output/"object_colors.csv"
    if path.exists():
        raise FileExistsError("Complete palette already exists")
    partial = path.with_suffix(".csv.partial")
    with partial.open("w",encoding="utf-8",newline="") as stream:
        writer = csv.writer(stream)
        writer.writerow(COLOR_COLUMNS)
        for category,rgb,count in db.execute("SELECT category,rgb,count FROM pixel ORDER BY category,rgb"):
            writer.writerow((category,rgb>>16,(rgb>>8)&255,rgb&255,count))
    partial.replace(path)
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda:stream.read(1024*1024),b""):
            digest.update(chunk)
    result = {"sourceManifestSha256":manifest,"frameCount":len(got),"pixels":db.execute("SELECT SUM(count) FROM pixel").fetchone()[0],"categories":db.execute("SELECT COUNT(DISTINCT category) FROM pixel").fetchone()[0],"sha256":digest.hexdigest()}
    (output/"palette-receipt.json").write_text(json.dumps(result,indent=2),encoding="utf-8")


if __name__=="__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--receipts",required=True,type=Path)
    parser.add_argument("--source-root",required=True,type=Path)
    parser.add_argument("--output",required=True,type=Path)
    parser.add_argument("--dataset",choices=("all","princeton","washington"),default="all")
    parser.add_argument("--fetch-princeton",action="store_true")
    args = parser.parse_args()
    run(args.receipts,args.source_root,args.output,args.dataset,args.fetch_princeton)

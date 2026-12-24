"""Retrieve only recorded native Washington RGB-D samples and annotation inputs.

Original frame ordering is reconstructed from the complete hashed file inventory.
Actual selected bytes, native preprocessing, and resulting annotation hashes
must all match the previous source receipts; no synthetic placeholders.
"""
import argparse
from collections import OrderedDict
import hashlib
import io
import json
from pathlib import Path, PurePosixPath
import sys
import time
from unittest.mock import patch
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen
from zipfile import ZipFile

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT))


def sha(path):
    h=hashlib.sha256()
    with path.open("rb") as stream:
        for block in iter(lambda:stream.read(1024*1024),b""):
            h.update(block)
    return h.hexdigest()


class RemoteZip(io.RawIOBase):
    """Bounded seekable public ZIP with exact HTTP Range validation."""
    block_size = 1024*1024

    def __init__(self,url,size):
        super().__init__()
        self.url,self.size,self.pos=url,size,0
        self.cache=OrderedDict()

    def readable(self): return True
    def seekable(self): return True
    def tell(self): return self.pos
    def seek(self,offset,whence=0):
        target = offset if whence==0 else self.pos+offset if whence==1 else self.size+offset
        if not 0<=target<=self.size: raise ValueError("Invalid ZIP seek")
        self.pos=target
        return target

    def _block(self,index):
        if index in self.cache:
            self.cache.move_to_end(index)
            return self.cache[index]
        start=index*self.block_size
        end=min(start+self.block_size,self.size)-1
        request=Request(self.url,headers={"Range":f"bytes={start}-{end}","Accept-Encoding":"identity"})
        for attempt in range(5):
            try:
                with urlopen(request,timeout=60) as response:
                    if response.status != 206 or response.headers.get("Content-Range") != f"bytes {start}-{end}/{self.size}":
                        raise ValueError("Unexpected public ZIP range response")
                    data=response.read(end-start+2)
                    if len(data)!=end-start+1: raise ValueError("Short or oversized ZIP range")
                break
            except (HTTPError,URLError) as error:
                if attempt==4 or isinstance(error,HTTPError) and error.code not in (408,429,500,502,503,504): raise
                time.sleep(2**attempt)
        self.cache[index]=data
        if len(self.cache)>12:self.cache.popitem(last=False)
        return data

    def read(self,n=-1):
        end=self.size if n<0 else min(self.size,self.pos+n)
        if end-self.pos > 128*1024*1024:
            raise ValueError("Unbounded remote archive read refused")
        chunks=[]
        while self.pos<end:
            index,offset=divmod(self.pos,self.block_size)
            data=self._block(index)
            take=min(len(data)-offset,end-self.pos)
            chunks.append(data[offset:offset+take])
            self.pos+=take
        return b"".join(chunks)


def recover(receipts,out,scene_filter):
    receipts,out=Path(receipts).resolve(),Path(out).resolve()
    old=json.loads((receipts/"washington-preprocess.json").read_text())
    files={r["path"]:r for r in json.loads((receipts/"washington-files.json").read_text())["files"]}
    archives={r["source"]["url"].rsplit("/",1)[-1]:r for r in json.loads((receipts/"washington-archives.json").read_text())["archives"]}
    from modules import import_tools as core
    from modules.source_geometry import pair_rgb_depth_files, EXACT_FRAME_ID
    active={}
    def fetch(relative,digest):
        record=files[relative]
        if record["sha256"]!=digest:raise ValueError("Conflicting source receipts for "+relative)
        path=out/PurePosixPath(relative)
        if not path.resolve().is_relative_to(out):raise ValueError("Unsafe inventory path")
        if path.is_file():
            if path.stat().st_size!=record["bytes"] or sha(path)!=digest:raise ValueError("Existing source bytes mismatch")
            return
        archive=record["archive"]
        if archive not in active:
            rec=archives[archive]["source"]
            active[archive]=ZipFile(RemoteZip(rec["url"],rec["bytes"]))
        z=active[archive]
        info=z.getinfo(record["member"])
        if info.file_size!=record["bytes"] or f"{info.CRC:08x}"!=record["crc32"]:
            raise ValueError("ZIP directory does not match original source inventory")
        path.parent.mkdir(parents=True,exist_ok=True)
        part=path.with_suffix(path.suffix+".partial")
        h=hashlib.sha256()
        with z.open(info) as src, part.open("wb") as dst:
            for block in iter(lambda:src.read(1024*1024),b""):
                h.update(block);dst.write(block)
        if part.stat().st_size!=record["bytes"] or h.hexdigest()!=digest:
            raise ValueError("Verified ZIP member mismatch")
        part.replace(path)
    try:
        scenes=old["scenes"]
        for receipt in scenes:
            scene=receipt["scene"]
            if scene_filter and scene not in scene_filter.split(","):continue
            target=out/"json"/"washington"/receipt["outputs"]["json"]["name"]
            prefix=f"data/washington/{scene}/"
            for sample in receipt["samples"]:
                fetch(prefix+"image/"+sample["image"],sample["imageSha256"])
                fetch(prefix+"depth/"+sample["depth"],sample["depthSha256"])
            for entry in receipt["annotations"].values():
                fetch("data/washington/pc/"+entry["name"],entry["sha256"])
            if target.is_file():
                if sha(target)!=receipt["outputs"]["json"]["sha256"]:raise ValueError("Existing annotation mismatch")
                print(scene,"verified existing native annotation",flush=True)
                continue
            images=sorted(p.split("/")[-1] for p in files if p.startswith(prefix+"image/"))
            depths=sorted(p.split("/")[-1] for p in files if p.startswith(prefix+"depth/"))
            pairs=pair_rgb_depth_files(images,depths,EXACT_FRAME_ID)
            if len(pairs)!=receipt["sourceFrameCount"]:raise ValueError("Full original frame inventory mismatch")
            indices=core._sample_indices(len(pairs),receipt["requestedFrameSamples"])
            if indices!=[s["poseIndex"] for s in receipt["samples"]] or any(
                (pairs[i].image_name,pairs[i].depth_name)!=(s["image"],s["depth"])
                for i,s in zip(indices,receipt["samples"])):
                raise ValueError("Original native sample identities mismatch")
            folder=out/"data"/"washington"/scene
            annotation_dir=out/"json"/"washington"
            pc=out/"data"/"washington"/"pc"
            with patch.object(core,"_washington_frame_pairs",return_value=pairs):
                generated=core.project_annotations_3D_to_2D(str(folder),scene,str(annotation_dir),
                    core._scene_annotation_files(str(pc),scene),receipt["requestedFrameSamples"])
            if generated["samples"]!=receipt["samples"] or generated["outputs"]!=receipt["outputs"] or sha(target)!=receipt["outputs"]["json"]["sha256"]:
                raise ValueError("Native reconstruction differs from the original annotation receipt")
            print(scene,"verified reconstructed native annotation",flush=True)
    finally:
        for archive in active.values():archive.close()


if __name__=="__main__":
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--receipts",required=True,type=Path)
    parser.add_argument("--output",required=True,type=Path)
    parser.add_argument("--scene")
    args=parser.parse_args()
    recover(args.receipts,args.output,args.scene)

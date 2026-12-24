"""Quality-blind prioritized full-render candidates for both fixed hardware halves.
This enumerates only seeded inventory metadata, never places or renders local rooms.
"""
import argparse
from collections import Counter, defaultdict
import hashlib
import json
from pathlib import Path
from serverless.benchmark.review_render_candidates import POLICY,signature,density,validate
from serverless.cloud_benchmark.authoritative import allocation,digest

def build(tasks,scenes,select,aliases,alternates=3):
    groups=Counter((s["model"],s["roomType"]) for s in scenes)
    if groups!=Counter({(m,r):120 for m in ("layoutgpt","infinigen_controlled") for r in ("bedroom","living_room")}):
        raise ValueError("Require the definitive 480 baseline rooms, 120 per stratum")
    if len({s["id"] for s in scenes})!=480:raise ValueError("Duplicate baseline identity")
    targets=defaultdict(list)
    for s in scenes:
        targets[s["roomType"]].append({"id":s["id"],"model":s["model"],"inventory":dict(signature(s["objects"],aliases)),"density":density(s)})
    ranked=defaultdict(list)
    selections={}
    for task in tasks:
        req=task["request"]; labels=select(req)
        selections[task["id"]]=labels
        own=signature([{"label":v} for v in labels],aliases)
        anchor={"bedroom":"bed","living_room":"sofa"}[req["roomType"]]
        for t in targets[req["roomType"]]:
            other=Counter(t["inventory"]); n=sum((own-other).values())
            if sum(own.values())==sum(other.values()) and own[anchor]==other[anchor] and n<=1:
                rank=hashlib.sha256(("review-render-v1:"+t["id"]+":"+task["id"]).encode()).hexdigest()
                ranked[(task["platform"],t["id"])].append((n,rank,task["id"],t))
    chosen=defaultdict(list)
    for matches in ranked.values():
        for _,_,tid,t in sorted(matches,key=lambda x:x[:3])[:alternates]:
            chosen[tid].append(t)
    by_id={t["id"]:t for t in tasks}
    candidates={k:{"expectedInventory":selections[k],"criteria":validate({"policy":POLICY,"aliases":aliases,"roomType":by_id[k]["request"]["roomType"],"targets":sorted(v,key=lambda x:x["id"])})} for k,v in chosen.items()}
    return candidates

def main():
    p=argparse.ArgumentParser(description=__doc__);p.add_argument("--baseline-bank",required=True);p.add_argument("--baseline-sha256",required=True);p.add_argument("--runtime",type=Path,required=True);p.add_argument("--side-table-equivalence",action="store_true");p.add_argument("--output",required=True);a=p.parse_args()
    raw=Path(a.baseline_bank).read_bytes()
    if hashlib.sha256(raw).hexdigest()!=a.baseline_sha256:raise ValueError("Frozen baseline bank digest differs")
    scenes=json.loads(raw)["scenes"];scenes=[s for s in scenes if s["model"] in ("layoutgpt","infinigen_controlled")]
    from serverless.common.model_runtime import select_model_objects
    tasks=allocation()
    candidates=build(tasks,scenes,lambda req:select_model_objects(a.runtime,req,0),{"nightstand":"side table"} if a.side_table_equivalence else {})
    doc={"policy":POLICY,"baselineSha256":a.baseline_sha256,"mixedAllocationSha256":digest(tasks),"candidates":candidates}
    Path(a.output).write_text(json.dumps(doc,sort_keys=True,separators=(",",":")),encoding="utf-8")
    print(json.dumps({"candidatesByPlatform":dict(Counter(t["platform"] for t in tasks if t["id"] in candidates)),"planSha256":digest(doc)}))
if __name__=="__main__":main()

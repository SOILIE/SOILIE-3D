from collections import Counter
import math
from serverless.benchmark.review_inventory_roles import SEMANTIC_FAMILIES
from serverless.benchmark.support_policy import ARCHITECTURE

POLICY = "review-candidate-broad-role-density-v2"
MAX_DIFFERENCE = .25

def signature(objects, aliases):
    labels = []
    for item in objects:
        label = item["label"]
        if item.get("kind", "furniture") != "furniture" or label.lower().replace(" ", "_").split(".")[0] in ARCHITECTURE:
            continue
        label = label.lower().replace("_"," ").strip()
        labels.append(SEMANTIC_FAMILIES.get(label,label))
    return Counter(labels)

def polygon_area(points):
    return abs(sum(x*v-y*u for (x,y),(u,v) in zip(points,points[1:]+points[:1])))/2

def footprint_area(corners):
    points = sorted(set((float(c[0]),float(c[1])) for c in corners))
    if len(points)<3: return 0.
    def half(seq):
        result=[]
        for p in seq:
            while len(result)>1:
                a,b=result[-2:]
                if (b[0]-a[0])*(p[1]-a[1])-(b[1]-a[1])*(p[0]-a[0])>0:break
                result.pop()
            result.append(p)
        return result
    return polygon_area(half(points)[:-1]+half(reversed(points))[:-1])

def density(scene):
    room=scene["room"]
    regions=room.get("regions")
    if regions is None:regions=[{"polygon":room["polygon"],"holes":room.get("holes",[])}]
    area=sum(polygon_area(r["polygon"])-sum(polygon_area(h) for h in r.get("holes",[])) for r in regions)
    if not math.isfinite(area) or area<=0:raise ValueError("Invalid room area")
    items=[item for item in scene["objects"] if item.get("kind","furniture")=="furniture" and item["label"].lower().replace(" ","_").split(".")[0] not in ARCHITECTURE]
    value=sum(footprint_area(item["corners"]) for item in items)/area
    if not math.isfinite(value):raise ValueError("Invalid furniture density")
    return value

def validate(criteria):
    if set(criteria)!={"policy","aliases","roomType","targets"} or criteria["policy"]!=POLICY or criteria["roomType"] not in ("bedroom","living_room"):
        raise ValueError("Invalid frozen review candidate criteria")
    if criteria["aliases"]!={}:raise ValueError("Use the frozen broad-role aliases only")
    targets=criteria["targets"]
    if not isinstance(targets,list) or not targets or len(targets)>480:raise ValueError("Expected finite frozen target bank")
    ids=set()
    for row in targets:
        if set(row)!={"id","inventory","density","model"} or row["model"] not in ("layoutgpt","infinigen_controlled") or not isinstance(row["id"],str) or not row["id"] or row["id"] in ids:raise ValueError("Invalid target identity")
        ids.add(row["id"])
        if not isinstance(row["inventory"],dict) or not row["inventory"] or any(not isinstance(k,str) or type(v) is not int or v<=0 for k,v in row["inventory"].items()):raise ValueError("Invalid target inventory")
        if not isinstance(row["density"],(int,float)) or not math.isfinite(row["density"]) or row["density"]<0:raise ValueError("Invalid target density")
    return criteria

def compatible(own,target,anchor):
    total=sum(own.values())
    # The final manuscript uses one-third matched roles, not the exploratory
    # one-substitution or two-thirds pilot calipers.
    return total>0 and total==sum(target.values()) and own[anchor]==target[anchor] and 3*sum((own & target).values())>=total

def eligible(scene,criteria):
    criteria=validate(criteria)
    own=signature(scene["objects"],criteria["aliases"])
    d=density(scene)
    anchor={"bedroom":"bed","living_room":"sofa"}[criteria["roomType"]]
    matches=[]
    for r in criteria["targets"]:
        target=Counter(r["inventory"])
        delta=sum((own-target).values())
        if compatible(own,target,anchor) and abs(d-r["density"])<=MAX_DIFFERENCE:
            matches.append({"id":r["id"],"model":r["model"],"substitutions":delta,"densityDifference":abs(d-r["density"])})
    return {"eligible":bool(matches),"density":d,"matches":matches}


def decisions_equivalent(a, b):
    """Compare identical candidate memberships across Blender and host Python.

    Float summation may differ by a few ulps across runtimes. The calipers and
    membership are exact: this tolerance never adds or removes a candidate.
    """
    def close(x, y):
        return (type(x) in (float, int) and type(y) in (float, int)
                and math.isfinite(x) and math.isfinite(y)
                and math.isclose(x, y, rel_tol=0.0, abs_tol=1e-12))
    if not isinstance(a, dict) or not isinstance(b, dict): return False
    if set(a) != {'eligible','density','matches'} or set(b) != set(a): return False
    if type(a['eligible']) is not bool or a['eligible'] is not b['eligible'] or not close(a['density'], b['density']): return False
    if not isinstance(a['matches'], list) or not isinstance(b['matches'], list) or len(a['matches']) != len(b['matches']): return False
    for x,y in zip(a['matches'],b['matches']):
        if not isinstance(x,dict) or not isinstance(y,dict) or set(x) != {'id','model','substitutions','densityDifference'} or set(y) != set(x): return False
        if any(x[k] != y[k] for k in ('id','model','substitutions')) or not close(x['densityDifference'],y['densityDifference']): return False
    return True

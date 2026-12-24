"""Read native door evidence without adding baseline-generated geometry.

Threshold signatures are separately reported as inferred unless a native
tagged cutter record is available. Missing entrance evidence is never supplied
by a synthetic opening or treated as a blocked entrance.
"""
import numpy as np
from shapely.geometry import Polygon, Point, LineString
from serverless.benchmark.geometry import room_regions


def _ring(points, tolerance=1e-6):
    clean=[]
    for point in points:
        p=np.asarray(point,dtype=float)
        if not clean or np.linalg.norm(p-clean[-1])>tolerance:clean.append(p)
    if len(clean)>1 and np.linalg.norm(clean[0]-clean[-1])<=tolerance:clean.pop()
    changed=True
    while changed and len(clean)>3:
        changed=False
        for i,p in enumerate(clean):
            a=p-clean[i-1]; b=clean[(i+1)%len(clean)]-p
            if abs(a[0]*b[1]-a[1]*b[0])<=tolerance*max(np.linalg.norm(a),np.linalg.norm(b),1) and np.dot(a,b)>0:
                clean.pop(i);changed=True;break
    return clean


def native_threshold_candidates(scene):
    """Exact characteristic geometry, never a fabricated native semantic tag."""
    if scene.get("model")!="infinigen_controlled" or scene.get("units")!="m":
        return []
    matches=[]
    for region in room_regions(scene["room"]):
        points=_ring(region["polygon"])
        for i in range(len(points)):
            a,b,c,d=[points[(i+j)%len(points)] for j in range(4)]
            e0,e1,e2=b-a,c-b,d-c
            depth,width=np.linalg.norm(e0),np.linalg.norm(e1)
            # Native constants: wall thickness .2-.3m, ordinary door width
            # .85-1m (with a small exact cutter epsilon). A half-wall threshold
            # protrusion has equal opposite perpendicular sides.
            if not (.098<=depth<=.152 and .84<=width<=1.005):continue
            if np.linalg.norm(e0+e2)>3e-4 or abs(np.dot(e0,e1))>3e-4:continue
            base=LineString([a,d])
            if abs(base.length-width)>3e-4:continue
            polygon=Polygon(region["polygon"],region.get("holes",[]))
            outward=(b-a)/depth
            center=(a+d)/2
            if not polygon.covers(Point(center+outward*depth*.5)) or not polygon.covers(Point(center-outward*.02)):
                continue
            matches.append({"threshold":[a.tolist(),d.tolist()],"widthM":float(width),
                            "halfWallDepthM":float(depth),"inwardNormal":(-outward).tolist(),
                            "source":"native Infinigen floor threshold geometric signature",
                            "status":"geometry-derived; individual semantic tag not independently recovered"})
    return matches




def match_native_cutters(scene, state_objects, blend_objects, tolerance=1e-3):
    """Associate original semantic door cutters and native floor thresholds.

    Caller must independently verify the state and blend SHA256 against the
    scene provenance. Matrix translations are the saved native cutter centres;
    threshold candidates already preserve the room's original floor geometry.
    Missing geometry and unmatched tags remain explicit rather than invented.
    """
    room_id=scene.get("provenance",{}).get("roomId")
    if not room_id:
        raise ValueError("Original Infinigen room identity is required")
    candidates=native_threshold_candidates(scene)
    available=set(range(len(candidates)))
    matched=[]; unmatched=[]
    for key, item in sorted(state_objects.items()):
        tags=set(item.get("tags", ()))
        if "Semantics(cutter)" not in tags or not tags.intersection({"Semantics(door)","Semantics(entrance)"}):
            continue
        rooms=[r.get("target_name") for r in item.get("relations",())
               if r.get("relation",{}).get("relation_type")=="CutFrom"]
        if room_id not in rooms:
            continue
        record=blend_objects.get(item.get("obj"))
        result={"nativeId":key,"nativeObject":item.get("obj"),"connectedRooms":rooms,
                "kind":"door" if "Semantics(door)" in tags else "entrance"}
        if not record:
            unmatched.append(dict(result,status="native tag; saved transform unavailable"));continue
        matrix=np.asarray(record["matrix"],dtype=float)
        center=matrix[:3,3]
        result["nativeCenterM"]=center.tolist()
        indices=[]
        for i in available:
            q=candidates[i]; threshold=np.asarray(q["threshold"])
            wall_center=threshold.mean(axis=0)-np.asarray(q["inwardNormal"])*q["halfWallDepthM"]
            if np.linalg.norm(center[:2]-wall_center)<=tolerance:indices.append(i)
        if len(indices)!=1:
            unmatched.append(dict(result,status="native tag and position; floor threshold not uniquely matched"));continue
        idx=indices[0];available.remove(idx)
        matched.append(dict(candidates[idx],**result,status="native semantic cutter and saved transform matched to original floor threshold"))
    return {"matched":matched,"unmatchedNative":unmatched,"unmatchedGeometry":[candidates[i] for i in sorted(available)]}

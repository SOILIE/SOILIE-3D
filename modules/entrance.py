"""Deterministic furniture-first entrance placement on a rectangular envelope.

Use conservative world-space furniture footprints, not centroid distances.
Choose an unobstructed wall opening where possible, then maximize clearance
of its interior approach. No furniture is moved or scored to place the door.
"""
from math import hypot, ceil, isfinite

DOOR_WIDTH = 0.9
DOOR_HEIGHT = 2.05
CORNER_MARGIN = 0.12
APPROACH_DEPTH = 0.9
GRID = 0.05
WALLS = ("Back Wall", "Front Wall", "Right Wall", "Left Wall")


def rect_distance(a,b):
    return hypot(max(0,a[0]-b[1],b[0]-a[1]),max(0,a[2]-b[3],b[2]-a[3]))


def clip(a,b):
    r=(max(a[0],b[0]),min(a[1],b[1]),max(a[2],b[2]),min(a[3],b[3]))
    return r if r[0]<r[1] and r[2]<r[3] else None


def blocked_area(rect,obstacles):
    clipped=[r for o in obstacles if (r:=clip(rect,o)) is not None]
    xs=sorted({x for r in clipped for x in r[:2]})
    area=0.0
    for x0,x1 in zip(xs,xs[1:]):
        spans=sorted((r[2],r[3]) for r in clipped if r[0]<x1 and r[1]>x0)
        union=0.0
        if spans:
            lo,hi=spans[0]
            for a,b in spans[1:]:
                if a>hi:
                    union+=hi-lo;lo,hi=a,b
                else:hi=max(hi,b)
            union+=hi-lo
        area+=(x1-x0)*union
    return area


def choose_entrance(bounds, furniture, mounted=(), *, width=DOOR_WIDTH,
                    height=DOOR_HEIGHT, approach_depth=APPROACH_DEPTH):
    """Return wall, threshold and approach geometry with explicit blockage.

    Each obstacle is (xmin,xmax,ymin,ymax). Mounted objects are only those
    whose vertical interval intersects the door aperture. A blocked approach
    is allowed if unavoidable, but an opening must not cut a mounted object.
    """
    xmin,xmax,ymin,ymax=map(float,bounds)
    if not all(isfinite(x) for x in (xmin,xmax,ymin,ymax,width,height,approach_depth)) or xmin>=xmax or ymin>=ymax or min(width,height,approach_depth)<=0:
        raise ValueError("Invalid room or door geometry")
    best=None
    for wall_index,wall in enumerate(WALLS):
        is_x=wall_index<2
        tangential_min,tangential_max=(ymin,ymax) if is_x else (xmin,xmax)
        lo=tangential_min+width/2+CORNER_MARGIN
        hi=tangential_max-width/2-CORNER_MARGIN
        if hi<lo:continue
        count=max(1,ceil((hi-lo)/GRID))
        normal_sign=1 if wall_index in (0,2) else -1
        wall_coord=(xmin,xmax,ymin,ymax)[wall_index]
        inward_span=(xmax-xmin) if is_x else (ymax-ymin)
        depth=min(approach_depth,inward_span)
        for i in range(count+1):
            t=lo+(hi-lo)*i/count
            a,b=t-width/2,t+width/2
            edge=wall_coord+normal_sign*depth
            n0,n1=sorted((wall_coord,edge))
            rect=(n0,n1,a,b) if is_x else (a,b,n0,n1)
            # Include modest casing thickness on each side of the wall plane.
            cut=(wall_coord-.15,wall_coord+.15,a-.07,b+.07) if is_x else (a-.07,b+.07,wall_coord-.15,wall_coord+.15)
            if any(clip(cut,m) is not None for m in mounted):continue
            blocked=blocked_area(rect,furniture)
            clearance=min((rect_distance(rect,o) for o in furniture),default=max(xmax-xmin,ymax-ymin))
            throat=(wall_coord,wall_coord,a,b) if is_x else (a,b,wall_coord,wall_coord)
            threshold_clearance=min((rect_distance(throat,o) for o in furniture),default=max(xmax-xmin,ymax-ymin))
            score=(round(blocked,9),-round(clearance,9),-round(threshold_clearance,9),wall_index,abs(t-(lo+hi)/2),i)
            if best is None or score<best[0]:
                segment=[[wall_coord,a],[wall_coord,b]] if is_x else [[a,wall_coord],[b,wall_coord]]
                best=(score,{"wall":wall,"threshold":segment,"center":[wall_coord,t] if is_x else [t,wall_coord],
                    "inwardNormal":[normal_sign,0] if is_x else [0,normal_sign],
                    "widthM":width,"heightM":height,"approachDepthM":depth,
                    "approachBounds":list(rect),"blockedAreaM2":blocked,
                    "clearanceM":clearance,"thresholdClearanceM":threshold_clearance,
                    "source":"furniture-first maximin doorway heuristic",
                    "approachStatus":"clear-box-envelope" if blocked<=1e-9 else "partly-obstructed"})
    if best is None:
        return None
    return best[1]

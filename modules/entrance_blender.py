"""Install a licensed entrance in an already-finalized Blender room envelope."""
import hashlib
import json
from pathlib import Path
from math import atan2
import bpy
from mathutils import Matrix, Vector
from modules.entrance import choose_entrance

ROOT = Path(__file__).resolve().parents[1]
ASSETS = ROOT / "assets" / "entrance"
VARIANTS = (
    ("wooden-interior-door.glb", {"wooden_interior_door","door_mesh","handle_mesh"}, True),
    ("interior-door-wall-2-m.glb", {"door_mesh"}, False),
    ("hotel-corridor-door-wall.glb", {"door_wall_leaf_geo"}, False),
)


def box(obj):
    points=[obj.matrix_world @ Vector(c) for c in obj.bound_box]
    return (min(p.x for p in points),max(p.x for p in points),
            min(p.y for p in points),max(p.y for p in points),
            min(p.z for p in points),max(p.z for p in points))


def _source_objects(file, names):
    before={o.as_pointer() for o in bpy.context.scene.objects}
    bpy.ops.import_scene.gltf(filepath=str(ASSETS/file))
    created=[o for o in bpy.context.scene.objects if o.as_pointer() not in before]
    selected=[o for o in created if o.type=="MESH" and o.name.split(".")[0] in names]
    if {o.name.split(".")[0] for o in selected} != names:
        raise RuntimeError("Unexpected entrance asset mesh nodes: "+file)
    transforms={o.name:o.matrix_world.copy() for o in selected}
    for o in selected:
        o.parent=None
        o.matrix_world=transforms[o.name]
    for o in created:
        if o not in selected:
            bpy.data.objects.remove(o,do_unlink=True)
    bpy.context.view_layer.update()
    return selected


def _mark(obj, wall):
    obj["soilieEntrance"] = True
    obj["soilieEntranceWall"] = wall


def _frame(placement, center, theta, thickness, floor_z):
    """Neutral jambs for source variants whose wall mesh is not imported."""
    width,height=placement["widthM"],placement["heightM"]
    frame_mat=bpy.data.materials.get("SOILIE neutral entrance casing")
    if frame_mat is None:
        frame_mat=bpy.data.materials.new("SOILIE neutral entrance casing")
        frame_mat.diffuse_color=(.7,.7,.7,1)
        frame_mat.use_nodes=True
        frame_mat.node_tree.nodes.get("Principled BSDF").inputs["Base Color"].default_value=(.7,.7,.7,1)
    rotation=Matrix.Rotation(theta,4,"Z")
    pieces=[(-width/2-.035,height/2,.07,thickness+.04,height),
            (width/2+.035,height/2,.07,thickness+.04,height),
            (0,height+.035,width+.14,thickness+.04,.07)]
    for index,(x,z,w,d,h) in enumerate(pieces):
        bpy.ops.mesh.primitive_cube_add(size=1,location=Vector((center[0],center[1],floor_z))+rotation.to_3x3()@Vector((x,0,z)))
        obj=bpy.context.object
        obj.name=f"Entrance Casing {index+1}"
        obj.scale=(w,d,h)
        obj.rotation_euler.z=theta
        obj.data.materials.append(frame_mat)
        _mark(obj,placement["wall"])


def install(inputs, bounds, subtract_overlap):
    floor_z=bpy.data.objects["Floor"].location.z
    furniture=[]; mounted=[]
    for name,row in inputs.items():
        obj=row["blender_obj"]
        lo_x,hi_x,lo_y,hi_y,lo_z,hi_z=box(obj)
        if lo_z>=floor_z+2.05 or hi_z<=floor_z+0.005:
            continue
        shape=(lo_x,hi_x,lo_y,hi_y)
        if name.split(".")[0].lower() in {"window","blinds","curtain","door"}:
            mounted.append(shape)
        else:
            furniture.append(shape)
    available_height=min(box(bpy.data.objects[name])[5] for name in
                         ("Left Wall","Right Wall","Front Wall","Back Wall"))-floor_z
    height=min(2.05,available_height-.14)
    if height<1.8:
        raise RuntimeError("Room envelope is too low for an entrance")
    placement=choose_entrance(bounds,furniture,mounted,height=height)
    if placement is None:
        placement=choose_entrance(bounds,furniture,mounted,width=.75,height=height)
    if placement is None:
        raise RuntimeError("No architectural wall segment can contain an entrance clear of mounted openings")
    wall=bpy.data.objects[placement["wall"]]
    wall_bounds=box(wall)
    axis_x=placement["inwardNormal"][0]!=0
    thickness=(wall_bounds[1]-wall_bounds[0]) if axis_x else (wall_bounds[3]-wall_bounds[2])
    # The threshold is the interior face, while the physical door is centered
    # within the slab thickness.
    inward=Vector((*placement["inwardNormal"],0))
    center=Vector((*placement["center"],floor_z))-inward*thickness/2
    width,height=placement["widthM"],placement["heightM"]
    bpy.ops.mesh.primitive_cube_add(size=1,location=(center.x,center.y,floor_z+height/2-.01))
    cutter=bpy.context.object
    cutter.name="_SOILIE_Entrance_Opening"
    cutter.dimensions=(thickness+.10,width,height+.02) if axis_x else (width,thickness+.10,height+.02)
    bpy.context.view_layer.update()
    try:
        subtract_overlap(cutter,wall)
    finally:
        bpy.data.objects.remove(cutter,do_unlink=True)
    # Hash stable furniture poses to choose a visual asset without consuming
    # the stochastic model's random state. Every variant shares a portal width.
    key=json.dumps([(n,[round(float(v),5) for v in r["blender_obj"].location]) for n,r in sorted(inputs.items())])
    variant=VARIANTS[int(hashlib.sha256(key.encode()).hexdigest()[:8],16)%len(VARIANTS)]
    file,nodes,includes_frame=variant
    parts=_source_objects(file,nodes)
    bounds_list=[box(o) for o in parts]
    b=[min(v[i] for v in bounds_list) if i%2==0 else max(v[i] for v in bounds_list) for i in range(6)]
    span=Vector((b[1]-b[0],b[3]-b[2],b[5]-b[4]))
    if min(span)<=0 or max(span.x,span.z)<span.y:
        raise RuntimeError("Unexpected CC0 door asset dimensions")
    target=Vector((width+.17 if includes_frame else width-.02,
                   thickness+.04 if includes_frame else span.y,
                   height+.14 if includes_frame else height-.02))
    theta=atan2(inward.x,-inward.y)
    anchor=Vector(((b[0]+b[1])/2,(b[2]+b[3])/2,b[4]))
    origin=center.copy()
    if not includes_frame:origin.z+=.01
    transformation=(Matrix.Translation(origin) @ Matrix.Rotation(theta,4,"Z")
                    @ Matrix.Diagonal((*[target[i]/span[i] for i in range(3)],1))
                    @ Matrix.Translation(-anchor))
    for index,obj in enumerate(parts):
        obj.matrix_world=transformation @ obj.matrix_world
        obj.name=f"Entrance Door {index+1}"
        _mark(obj,placement["wall"])
    if not includes_frame:
        _frame(placement,center,theta,thickness,floor_z)
    bpy.context.view_layer.update()
    placement.update({"asset":file,"floorZ":floor_z,
                      "doorLeafState":"closed; potential passage when opened",
                      "accessInterpretation":"conservative projected furniture-envelope approach, not a full accessibility or swing certificate"})
    bpy.context.scene["soilieEntrance"]=json.dumps(placement)
    return placement

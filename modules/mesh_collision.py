"""Mesh-aware broad/narrow-phase collision and bounded directional clearance.

Actual evaluated world-space triangles determine contact candidates. Closed
connected components additionally support containment tests; open surfaces
cannot establish a solid-volume assertion. AABBs only eliminate disjoint
pairs and bound the directional search, never alone require a displacement.
"""
from collections import defaultdict
import math
from mathutils import Vector
from mathutils.bvhtree import BVHTree
import bpy

CONTACT = 1e-5  # Same numerical contact tolerance as mesh support settlement.
CLEARANCE = 0.001
DIRECTIONS = ((1, 0), (-1, 0), (0, 1), (0, -1))


class _TranslatedTree:
    """Query an unchanged component BVH at a translated world-space pose."""
    def __init__(self, tree, shift):
        self.tree, self.shift = tree, shift.copy()

    def _world_result(self, result):
        hit, normal, index, distance = result
        return (None if hit is None else hit+self.shift, normal, index, distance)

    def find_nearest(self, point):
        return self._world_result(self.tree.find_nearest(point-self.shift))

    def ray_cast(self, origin, direction):
        return self._world_result(self.tree.ray_cast(origin-self.shift, direction))


class MeshShape:
    def __init__(self, vertices, polygons, bounds=None):
        self.vertices = vertices
        self.polygons = polygons
        if not vertices or not polygons:
            raise ValueError('Mesh has no rendered surface for collision')
        self.low, self.high = bounds if bounds is not None else (
            tuple(min(v[i] for v in vertices) for i in range(3)),
            tuple(max(v[i] for v in vertices) for i in range(3)))
        self._tree = None
        self._components = None
        self._translation_source = None
        self._translation_shift = None

    @property
    def tree(self):
        if self._tree is None:
            self._tree = BVHTree.FromPolygons(self.vertices, self.polygons, all_triangles=False, epsilon=0.0)
        return self._tree

    @property
    def components(self):
        if self._components is not None:
            return self._components
        if self._translation_source is not None:
            shift = self._translation_shift
            self._components = [(tuple(p+shift for p in points),
                                 _TranslatedTree(tree,shift) if tree is not None else None,
                                 tuple(low[i]+shift[i] for i in range(3)),
                                 tuple(high[i]+shift[i] for i in range(3)))
                                for points,tree,low,high in self._translation_source.components]
            return self._components
        # Surface-connected components matter: an entirely enclosed disconnected
        # part can exist even when the first vertex of the asset is outside.
        parent = list(range(len(self.vertices)))
        def root(x):
            while parent[x] != x:
                parent[x] = parent[parent[x]]
                x = parent[x]
            return x
        for poly in self.polygons:
            r = root(poly[0])
            for i in poly[1:]:
                parent[root(i)] = r
        groups = defaultdict(list)
        for poly in self.polygons:
            groups[root(poly[0])].append(poly)
        result = []
        for faces in groups.values():
            counts = defaultdict(int)
            for poly in faces:
                for a, b in zip(poly, poly[1:] + poly[:1]):
                    counts[(min(a,b), max(a,b))] += 1
            closed = bool(counts) and all(n == 2 for n in counts.values())
            # Each disconnected closed component owns only its actual vertices.
            # Passing the entire asset to every component BVH scales memory as
            # component count times whole-asset size (e.g. leaves or textiles).
            indices = sorted({i for face in faces for i in face})
            low = tuple(min(self.vertices[index][i] for index in indices) for i in range(3))
            high = tuple(max(self.vertices[index][i] for index in indices) for i in range(3))
            if closed:
                compact = {i: index for index, i in enumerate(indices)}
                tree = BVHTree.FromPolygons(
                    [self.vertices[i] for i in indices],
                    [tuple(compact[i] for i in face) for face in faces],
                    all_triangles=False, epsilon=0.0)
            else:
                tree = None
            probes = [self.vertices[faces[0][0]]]
            if tree is not None:
                # A coincident closed surface needs a genuine interior probe,
                # not only a boundary vertex. Try both sides of a nondegenerate
                # face and validate using original closed-component parity.
                for index in range(0, len(faces), max(1, len(faces)//24)):
                    face = faces[index]
                    a, b, c = (self.vertices[i] for i in face[:3])
                    normal = (b-a).cross(c-a)
                    if normal.length <= 1e-10:
                        continue
                    center = (a+b+c)/3
                    offset = normal.normalized() * CONTACT * 4
                    for point in (center+offset, center-offset):
                        if _inside(point, tree):
                            probes.append(point)
                            break
                    if len(probes) >= 25:
                        break
            result.append((tuple(probes), tree, low, high))
        self._components = result
        return result

    def translated(self, delta):
        shift = Vector(delta)
        bounds = (tuple(self.low[i]+shift[i] for i in range(3)),
                  tuple(self.high[i]+shift[i] for i in range(3)))
        candidate = MeshShape([v + shift for v in self.vertices], self.polygons, bounds)
        candidate._translation_source = self._translation_source or self
        candidate._translation_shift = shift if self._translation_source is None else self._translation_shift + shift
        return candidate


def evaluated_shape(obj):
    depsgraph = bpy.context.evaluated_depsgraph_get()
    evaluated = obj.evaluated_get(depsgraph)
    mesh = evaluated.to_mesh()
    try:
        return MeshShape([evaluated.matrix_world @ v.co for v in mesh.vertices],
                         [tuple(p.vertices) for p in mesh.polygons])
    finally:
        evaluated.to_mesh_clear()


class MeshCache:
    def __init__(self):
        self.shapes = {}

    def shape(self, obj):
        transform = tuple(float(x) for row in obj.matrix_world for x in row)
        key = obj.as_pointer()
        old = self.shapes.get(key)
        if old is None or old[0] != transform:
            old = transform, evaluated_shape(obj)
            self.shapes[key] = old
        return old[1]


def bounds_overlap(a, b):
    return all(min(a.high[i], b.high[i]) - max(a.low[i], b.low[i]) > CONTACT for i in range(3))


def _inside(point, tree):
    near = tree.find_nearest(point)
    if near[0] is None or near[3] <= CONTACT:
        return False
    # Multiple non-axis-aligned rays avoid most vertex/edge degeneracies.
    # Parity is applicable only to an edge-manifold closed component.
    votes = []
    for ray in ((1, .371, .217), (.213, 1, .517), (.337, .193, 1)):
        direction = Vector(ray).normalized()
        origin = point.copy()
        hits = 0
        for _ in range(20000):
            hit, _, _, _ = tree.ray_cast(origin, direction)
            if hit is None:
                break
            hits += 1
            origin = hit + direction * CONTACT * 8
        else:
            raise RuntimeError('Mesh containment ray did not terminate')
        votes.append(hits % 2 != 0)
    return sum(votes) >= 2


def _closed(shape):
    return bool(shape.components) and all(tree is not None for _, tree, _, _ in shape.components)


def _exact_closed_overlap(first, second):
    """Use the exact Boolean on private world-space mesh copies.

    Surface BVHs may omit coplanar intersections and cannot distinguish
    tangential contact from positive occupied volume. Closed solids have a
    volume definition, so independently resolve that uncertainty here.
    """
    import bmesh
    meshes, objects = [], []
    previous_active = bpy.context.view_layer.objects.active
    previous_selected = tuple(bpy.context.selected_objects)
    def volume(mesh):
        bm = bmesh.new()
        try:
            bm.from_mesh(mesh)
            if not bm.faces:
                return 0.0
            if any(not edge.is_manifold for edge in bm.edges):
                raise RuntimeError('Exact mesh intersection is not a closed solid')
            bmesh.ops.recalc_face_normals(bm, faces=list(bm.faces))
            result = abs(float(bm.calc_volume(signed=True)))
            if not math.isfinite(result):
                raise RuntimeError('Invalid exact mesh intersection volume')
            return result
        finally:
            bm.free()
    try:
        for shape in (first, second):
            mesh = bpy.data.meshes.new('SOILIE collision operand')
            meshes.append(mesh)
            mesh.from_pydata(shape.vertices, [], shape.polygons)
            mesh.update()
            obj = bpy.data.objects.new('SOILIE collision operand', mesh)
            bpy.context.scene.collection.objects.link(obj)
            objects.append(obj)
        first_volume, second_volume = (volume(mesh) for mesh in meshes)
        if min(first_volume, second_volume) <= 0:
            raise RuntimeError('Closed collision operand has no positive volume')
        bpy.context.view_layer.objects.active = objects[0]
        bpy.ops.object.select_all(action='DESELECT')
        objects[0].select_set(True)
        mod = objects[0].modifiers.new('Exact overlap', 'BOOLEAN')
        mod.operation = 'INTERSECT'
        mod.solver = 'EXACT'
        mod.object = objects[1]
        bpy.ops.object.modifier_apply(modifier=mod.name)
        result_mesh = objects[0].data
        if result_mesh not in meshes:
            meshes.append(result_mesh)
        return volume(result_mesh) > max(1e-10, min(first_volume, second_volume)*1e-6)
    finally:
        for obj in objects:
            bpy.data.objects.remove(obj, do_unlink=True)
        for mesh in meshes:
            if mesh.users == 0:
                bpy.data.meshes.remove(mesh)
        bpy.ops.object.select_all(action='DESELECT')
        for obj in previous_selected:
            if bpy.context.view_layer.objects.get(obj.name) is obj:
                obj.select_set(True)
        bpy.context.view_layer.objects.active = previous_active


def intersects(first, second, *, exact=False):
    if not bounds_overlap(first, second):
        return False
    if (first.low == second.low and first.high == second.high
            and len(first.vertices)==len(second.vertices)
            and first.polygons == second.polygons and first.vertices == second.vertices):
        return True  # Coincident distinct mesh instances are overlapping.
    if exact and _closed(first) and _closed(second):
        return _exact_closed_overlap(first, second)
    if first.tree.overlap(second.tree):
        return True
    # No triangle crossings does not prove disjoint solids: test enclosed
    # components in both directions, including representatives of open parts.
    for source, target in ((first, second), (second, first)):
        for points, _, _, _ in source.components:
            for _, closed_tree, low, high in target.components:
                if closed_tree is None:
                    continue
                # A point outside a component's bounds cannot be in its
                # interior. Keep the original parity test for possible hits.
                if any(all(low[i]-CONTACT <= point[i] <= high[i]+CONTACT for i in range(3))
                       and _inside(point, closed_tree) for point in points):
                    return True
    return False


def translated_intersects(moving, fixed, delta, *, exact=False):
    """Equivalent relative-pose test, shifting the smaller mesh acceleration.

    Intersection and closed-solid occupied volume are translation invariant.
    Shifting the fixed operand oppositely preserves relative pose and avoids
    rebuilding the larger operand's BVH for every candidate.
    """
    shift=Vector(delta)
    if any(min(moving.high[i]+shift[i],fixed.high[i]) -
           max(moving.low[i]+shift[i],fixed.low[i]) <= CONTACT for i in range(3)):
        return False
    if len(moving.polygons) <= len(fixed.polygons):
        return intersects(moving.translated(shift),fixed,exact=exact)
    return intersects(moving,fixed.translated(-shift),exact=exact)


def candidate_distance(moving, fixed, direction, *, grid=10, iterations=9):
    """First sampled collision-free interval along one cardinal axis, refined.

    Concave shapes need not have monotonic overlap along a ray. Search the
    distance from zero in a bounded grid, then bisect the first *observed*
    transition. The guaranteed AABB exit is merely the search bound. The
    returned candidate is always independently mesh-checked, not a claim of
    an analytic global minimum across all real-valued translations.
    """
    dx, dy = direction
    axis = 0 if dx else 1
    sign = dx or dy
    bound = ((fixed.high[axis] - moving.low[axis]) if sign > 0
             else (moving.high[axis] - fixed.low[axis])) + CLEARANCE
    if bound <= 0:
        return None
    def clear(distance, exact=False):
        shift = (dx*distance, dy*distance, 0)
        if any(min(moving.high[i] + shift[i], fixed.high[i])
               - max(moving.low[i] + shift[i], fixed.low[i]) <= CONTACT for i in range(3)):
            return True
        return not translated_intersects(moving, fixed, shift, exact=exact)
    previous = 0.0
    for step in range(1, grid+1):
        distance = bound * step/grid
        if clear(distance):
            lo, hi = previous, distance
            for _ in range(iterations):
                mid = (lo+hi)/2
                if clear(mid):
                    hi = mid
                else:
                    lo = mid
            # Leave a small tolerance against exact triangle contact where
            # possible; verify the chosen offset instead of assuming it safe.
            padded = min(bound, hi + CLEARANCE)
            if clear(padded, exact=True):
                return padded
            if clear(hi, exact=True):
                return hi
            if clear(distance, exact=True):
                # The surface approximation missed a coplanar closed-solid
                # intrusion. Refine this bracket with the exact test.
                lo, hi = hi, distance
                for _ in range(iterations):
                    mid = (lo+hi)/2
                    if clear(mid, exact=True): hi = mid
                    else: lo = mid
                return hi
        previous = distance
    return None

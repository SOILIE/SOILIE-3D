"""Finish vertical placement against mesh surfaces without changing sampling.

The overlap pass may place an item on the top of a support's bounding box.
A bed's headboard, for example, is higher than its mattress. This pass moves
the item straight down to the first actual surface. It never rescales objects
or invents a supporting plane outside the finite room floor.
"""
import math
import heapq
from itertools import count

# Ten micrometres is below the reported centimetre precision but above the
# accumulated float32 transform error observed in metre-scale imported meshes.
CONTACT_TOLERANCE_M = 1e-5
FIXED_CLASSES = frozenset({
    'window', 'opaque_window', 'blinds', 'curtain', 'wall', 'wooden_wall',
    'door', 'floor', 'ceiling', 'switch', 'power_outlet', 'clock', 'picture',
    'painting', 'mirror',
})
# Window assemblies are mounted decoration/openings, not furniture platforms.
# Their thin frames/folds can intercept a vertical contact query and otherwise
# suspend a bag beside the wall. Keep the assembly fixed, but settle furniture
# against the floor or eligible furniture below it instead.
NON_SUPPORT_CLASSES = frozenset({'window', 'opaque_window', 'blinds', 'curtain'})


def _cross(a, b):
    return a[0] * b[1] - a[1] * b[0]


def _clip(first, second):
    """Intersect projected triangles; retain edge/edge contact candidates.

Vertex rays alone miss supports whose edges cross under the object without
any vertex lying inside the other triangle. Clipping includes those crossings.
"""
    output = [tuple(point[:2]) for point in first]
    orientation = _cross((second[1][0]-second[0][0], second[1][1]-second[0][1]),
                         (second[2][0]-second[0][0], second[2][1]-second[0][1]))
    if abs(orientation) < 1e-14:
        return []
    sign = 1 if orientation > 0 else -1
    for i in range(3):
        a, b = second[i], second[(i+1) % 3]
        def side(point):
            return sign * _cross((b[0]-a[0], b[1]-a[1]), (point[0]-a[0], point[1]-a[1]))
        source, output = output, []
        if not source:
            break
        previous = source[-1]
        previous_side = side(previous)
        for current in source:
            current_side = side(current)
            if (current_side >= 0) != (previous_side >= 0):
                weight = previous_side / (previous_side-current_side)
                output.append((previous[0]+weight*(current[0]-previous[0]),
                               previous[1]+weight*(current[1]-previous[1])))
            if current_side >= 0:
                output.append(current)
            previous, previous_side = current, current_side
    return output


def _height(triangle, point):
    a, b, c = triangle
    ab, ac = (b[0]-a[0], b[1]-a[1]), (c[0]-a[0], c[1]-a[1])
    ap = (point[0]-a[0], point[1]-a[1])
    area = _cross(ab, ac)
    return a[2] + _cross(ap, ac)/area*(b[2]-a[2]) + _cross(ab, ap)/area*(c[2]-a[2])


def triangle_drop(upper, lower):
    """First vertical contact between two triangles, or infinity if disjoint."""
    overlap = _clip(upper, lower)
    if not overlap:
        return math.inf
    gaps = [_height(upper, point)-_height(lower, point) for point in overlap]
    if max(gaps) < -CONTACT_TOLERANCE_M:
        return math.inf  # The other surface is wholly above this triangle.
    return max(0.0, min(gaps))


def _projected_contacts(upper, lower):
    """Batch the exact clipping steps to reject empty projected intersections.

    Dense meshes can have millions of overlapping triangle boxes without any
    intersecting triangles. Keep clipping's edge/vertex order and arithmetic;
    only the independent triangle pairs are evaluated together. Survivors still
    use triangle_drop, in their original search order, for the contact distance.
    """
    import numpy as np
    if upper.dtype != np.float64 or lower.dtype != np.float64:
        return np.ones(len(upper), dtype=bool)
    points = upper[:, :, :2].copy()
    rows = np.arange(len(points))
    lengths = np.full(len(points), 3)
    safe = np.isfinite(points).all(axis=(1, 2)) & np.isfinite(lower).all(axis=(1, 2))
    with np.errstate(over='ignore', invalid='ignore', divide='ignore'):
        ab = lower[:, 1, :2] - lower[:, 0, :2]
        ac = lower[:, 2, :2] - lower[:, 0, :2]
        orientation = ab[:, 0]*ac[:, 1] - ab[:, 1]*ac[:, 0]
        safe &= np.isfinite(orientation)
        lengths[np.abs(orientation) < 1e-14] = 0
        sign = np.where(orientation > 0, 1, -1)
        for edge in range(3):
            active = np.arange(points.shape[1])[None, :] < lengths[:, None]
            a, b = lower[:, edge, :2], lower[:, (edge+1) % 3, :2]
            direction = b-a
            delta = points-a[:, None, :]
            sides = sign[:, None] * (
                direction[:, None, 0]*delta[:, :, 1]
                - direction[:, None, 1]*delta[:, :, 0])
            safe &= np.all(np.isfinite(sides) | ~active, axis=1)
            previous_sides = np.roll(sides, 1, axis=1)
            previous_sides[:, 0] = sides[rows, np.maximum(lengths-1, 0)]
            previous = np.roll(points, 1, axis=1)
            previous[:, 0] = points[rows, np.maximum(lengths-1, 0)]
            crossings = active & ((sides >= 0) != (previous_sides >= 0))
            inside = active & (sides >= 0)
            emitted = crossings.astype(int) + inside
            offsets = np.cumsum(emitted, axis=1) - emitted
            lengths = emitted.sum(axis=1)
            width = int(lengths.max())
            if not width:
                break
            # Allow duplicate boundary vertices just as the scalar clip does;
            # do not impose a polygon-size cap or simplify the geometry.
            output = np.zeros((len(points), width, 2))
            pair, vertex = np.nonzero(crossings)
            weights = previous_sides[pair, vertex] / (
                previous_sides[pair, vertex] - sides[pair, vertex])
            intersections = previous[pair, vertex] + weights[:, None] * (
                points[pair, vertex] - previous[pair, vertex])
            safe[pair[~np.isfinite(intersections).all(axis=1)]] = False
            output[pair, offsets[pair, vertex]] = intersections
            pair, vertex = np.nonzero(inside)
            output[pair, offsets[pair, vertex]+crossings[pair, vertex]] = points[pair, vertex]
            points = output
    # Unusual/non-finite arithmetic must reach the original scalar routine.
    return (lengths > 0) | ~safe


def _outside_first_edge(low, high, triangles):
    """Prove a whole box fails clipping's first edge for every lower triangle."""
    import numpy as np
    if triangles.dtype != np.float64:
        return False
    a, b, c = triangles[:, 0, :2], triangles[:, 1, :2], triangles[:, 2, :2]
    ab, ac = b-a, c-a
    orientation = ab[:, 0]*ac[:, 1] - ab[:, 1]*ac[:, 0]
    corners = np.asarray(((low[0], low[1]), (low[0], high[1]),
                          (high[0], low[1]), (high[0], high[1])))
    delta = corners[None, :, :] - a[:, None, :]
    sides = np.where(orientation > 0, 1, -1)[:, None] * (
        ab[:, None, 0]*delta[:, :, 1] - ab[:, None, 1]*delta[:, :, 0])
    # Extrema of this linear half-plane test occur at box corners. If every
    # corner is outside, every triangle vertex in the node is outside too;
    # the original _clip would emit no points on its very first iteration.
    return bool(np.all(np.isfinite(sides)) and np.all(
        (np.abs(orientation) < 1e-14) | np.all(sides < 0, axis=1)))


def evaluated_surface(obj):
    import bpy
    import numpy as np
    evaluated = obj.evaluated_get(bpy.context.evaluated_depsgraph_get())
    mesh = evaluated.to_mesh()
    try:
        mesh.calc_loop_triangles()
        vertices = [tuple(evaluated.matrix_world @ vertex.co) for vertex in mesh.vertices]
        faces = []
        for face in mesh.loop_triangles:
            a, b, c = [vertices[index] for index in face.vertices]
            if abs(_cross((b[0]-a[0], b[1]-a[1]), (c[0]-a[0], c[1]-a[1]))) > 1e-14:
                faces.append(tuple(face.vertices))
        if not faces:
            raise RuntimeError('Mesh has no finite horizontal supporting projection: ' + obj.name)
        triangles = np.asarray([tuple(vertices[index] for index in face) for face in faces])
        lows, highs = triangles.min(axis=1), triangles.max(axis=1)
        def build(indices):
            low, high = lows[indices].min(axis=0), highs[indices].max(axis=0)
            if len(indices) <= 16:
                return (low, high, indices, None)
            axis = int(np.argmax((high-low)[:2]))
            ordered = indices[np.argsort(lows[indices, axis]+highs[indices, axis], kind='stable')]
            middle = len(ordered)//2
            return (low, high, None, (build(ordered[:middle]), build(ordered[middle:])))
        return {
            'vertices': vertices,
            'triangles': triangles,
            # Blender's triangle BVH ignores coplanar containment. A 2D AABB
            # hierarchy supplies conservative candidates for exact clipping.
            'projection': build(np.arange(len(triangles))),
            'triangleLows': lows, 'triangleHighs': highs,
            'low': tuple(min(v[axis] for v in vertices) for axis in range(3)),
            'high': tuple(max(v[axis] for v in vertices) for axis in range(3)),
        }
    finally:
        evaluated.to_mesh_clear()


def surface_drop(upper, lower, limit=math.inf):
    """Exact vertical triangle contact after projected BVH broad-phase pruning."""
    import numpy as np
    if any(upper['high'][axis] < lower['low'][axis] or lower['high'][axis] < upper['low'][axis]
           for axis in (0, 1)):
        return math.inf
    result = limit
    # Search the smallest possible gap first. Dense flat meshes used to scan
    # millions of equally good triangles after already finding first contact.
    # A node's min-Z minus the other's max-Z is an admissible lower bound.
    # 1e-12 m absorbs interpolation roundoff only, six orders below our actual
    # contact tolerance; it is not an approximation to the mesh or a fallback.
    roundoff = 1e-12
    global_bound = max(0.0, upper['low'][2]-lower['high'][2])
    sequence = count()
    pending = []
    def push(first, second):
        bound = max(0.0, float(first[0][2]-second[1][2]))
        heapq.heappush(pending, (bound, next(sequence), first, second))
    push(upper['projection'], lower['projection'])

    def candidates():
        groups, size, warmup = [], 0, 0
        while pending:
            bound, _, first, second = heapq.heappop(pending)
            if bound >= result-roundoff:
                continue
            if (np.any(first[1][:2] < second[0][:2]) or np.any(second[1][:2] < first[0][:2])
                    or first[1][2]-second[0][2] < -CONTACT_TOLERANCE_M):
                continue
            if (result > CONTACT_TOLERANCE_M and first[3] is not None and second[2] is not None
                    and _outside_first_edge(first[0], first[1], lower['triangles'][second[2]])):
                continue
            if first[2] is not None and second[2] is not None:
                a, b = first[2], second[2]
                matches = np.all(upper['triangleHighs'][a, None, :2] >= lower['triangleLows'][b, :2], axis=2)
                matches &= np.all(lower['triangleHighs'][b, :2] >= upper['triangleLows'][a, None, :2], axis=2)
                matches &= upper['triangleLows'][a, None, 2]-lower['triangleHighs'][b, 2] <= result
                matches &= upper['triangleHighs'][a, None, 2]-lower['triangleLows'][b, 2] >= -CONTACT_TOLERANCE_M
                i, j = np.nonzero(matches)
                if len(i):
                    groups.append(np.column_stack((a[i], b[j])))
                    size += len(i)
                    if warmup < 256 or size >= 4096:
                        warmup += size
                        yield np.concatenate(groups)
                        groups, size = [], 0
            elif first[3] is not None and (second[3] is None or np.prod((first[1]-first[0])[:2]) >= np.prod((second[1]-second[0])[:2])):
                for child in first[3]:
                    push(child, second)
            else:
                for child in second[3]:
                    push(first, child)
        if groups:
            yield np.concatenate(groups)

    # Process the first leaves immediately for cheap early contacts, then
    # amortize dense clipping without changing the heap/triangle order.
    # Buffering may admit extra candidates after the best gap improves; recheck
    # each one's original bound against the current result before using it.
    for pairs in candidates():
        # An already-touching finite limit can make even an empty scalar clip
        # trigger the legacy early return; retain those calls in that case.
        if result > CONTACT_TOLERANCE_M and len(pairs) >= 32:
            contact = _projected_contacts(upper['triangles'][pairs[:, 0]],
                                          lower['triangles'][pairs[:, 1]])
            pairs = pairs[contact]
        for i, j in pairs:
            if max(0.0, upper['triangleLows'][i,2]-lower['triangleHighs'][j,2]) >= result-roundoff:
                continue
            result = min(result, triangle_drop(upper['triangles'][i], lower['triangles'][j]))
            if result <= CONTACT_TOLERANCE_M or result <= global_bound+roundoff:
                return max(0.0, result)
    return result


def settle_objects(inputs):
    """Drop furniture in height order so supporting objects settle first.

Existing floor contacts stay untouched. Wall-mounted objects stay mounted.
Only Z translation changes; ordering and ties use stable instance IDs.
"""
    import bpy
    from mathutils import Vector
    bpy.context.view_layer.update()
    floor = bpy.data.objects.get('Floor')
    if floor is None:
        raise RuntimeError('Support settlement requires the actual floor mesh')
    floor_surface = evaluated_surface(floor)
    entries = [(name, value['blender_obj']) for name, value in inputs.items()
               if name.split('.')[0].lower() not in FIXED_CLASSES]
    def bottom(entry):
        return min((entry[1].matrix_world @ vertex.co).z for vertex in entry[1].data.vertices)
    entries.sort(key=lambda entry: (bottom(entry), entry[0]))
    # Eligibility for movement is distinct from eligibility as a support.
    # In particular, a fixed window or covering must not suspend furniture.
    settled = [(name, value['blender_obj']) for name, value in inputs.items()
               if name.split('.')[0].lower() in FIXED_CLASSES - NON_SUPPORT_CLASSES]
    moves = []
    surfaces = {}
    for name, obj in entries:
        low = bottom((name, obj))
        floor_gap = low-floor_surface['high'][2]
        if abs(floor_gap) <= CONTACT_TOLERANCE_M:
            settled.append((name, obj))
            continue
        if floor_gap < -CONTACT_TOLERANCE_M:
            # The floor is a hard support surface. Correct penetration as well
            # as floating; subsequent higher objects settle onto this position.
            shift = -floor_gap+CONTACT_TOLERANCE_M/2
            obj.location.z += shift
            bpy.context.view_layer.update()
            moves.append({'id': name, 'dropM': -shift, 'reason': 'below_floor'})
            settled.append((name, obj))
            continue
        own = evaluated_surface(obj)
        # The real finite floor is a support, not an infinite Z=0 shortcut.
        drop = surface_drop(own, floor_surface)
        for base_name, base in settled:
            bounds = [base.matrix_world @ Vector(point) for point in base.bound_box]
            if any(max(v[axis] for v in bounds) < own['low'][axis]
                   or min(v[axis] for v in bounds) > own['high'][axis] for axis in (0, 1)):
                continue
            if base_name not in surfaces:
                surfaces[base_name] = evaluated_surface(base)
            drop = min(drop, surface_drop(own, surfaces[base_name], drop))
        if not math.isfinite(drop):
            raise RuntimeError('No supporting surface beneath ' + name)
        if drop > CONTACT_TOLERANCE_M:
            # Blender stores transforms in float32. Leave half the documented
            # ten-micrometre contact tolerance so rounding cannot push touching
            # open triangles through one another. Measurements retain this gap.
            obj.location.z -= max(0, drop-CONTACT_TOLERANCE_M/2)
            bpy.context.view_layer.update()
            moves.append({'id': name, 'dropM': drop})
        settled.append((name, obj))
    return moves

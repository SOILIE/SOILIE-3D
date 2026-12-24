"""Deterministic per-instance facing relationships for SOILIE-3D."""
import math

# Only the original meaningful category relations are admitted. Every
# occurrence is considered; competing compatible targets are ranked by actual
# planar centre distance, then the stable model instance ID, never row order.
FRONT_ANY = {"chair": {"table", "coffee_table", "dining_table"},
             "sofa": {"coffee_table", "table"},
             "sofa_chair": {"coffee_table", "table"}}
FRONT_FRONT = {"chair": {"desk"}, "office_chair": {"desk"},
               "sofa": {"tv", "tv_stand"}, "sofa_chair": {"tv", "tv_stand"}}


def label(identifier):
    return identifier.partition('.')[0].lower()


def cardinal(source, destination):
    dx, dy = destination[0] - source[0], destination[1] - source[1]
    if math.hypot(dx, dy) <= 1e-8:
        return None
    # Equal-near diagonal bearings have two equally close cardinal choices.
    # Resolve float32 world-centre rounding deterministically toward X within
    # one micrometre, below the mesh contact tolerance (ten micrometres).
    if abs(dx) + 1e-6 < abs(dy):
        return 90 if dy > 0 else 270
    return 0 if dx > 0 else 180


def nearest(origin, options, centers):
    p = centers[origin]
    return min(options, key=lambda other: (
        (centers[other][0] - p[0])**2 + (centers[other][1] - p[1])**2,
        other))


def pair_headings(centers, headings):
    """Return planned headings and auditable directed instance assignments.

    Reciprocal desk/TV orientation uses the nearest follower that actually
    selected the target; other followers still orient toward their own target.
    A nightstand retains the original nearest-bed same-direction rule.
    Coincident plan centres have no bearing; defer their heading until separation.
    """
    desired = dict(headings)
    assignments = {}
    reciprocal = {}
    for follower in sorted(centers):
        kind = label(follower)
        # A workstation/display gives a dedicated facing relation, as in the
        # original front-front precedence. Among that class of alternatives,
        # choose the closest instance. Otherwise choose a nearby table.
        dedicated = FRONT_FRONT.get(kind, set())
        options = [other for other in centers if other != follower and label(other) in dedicated]
        if not options:
            options = [other for other in centers if other != follower and label(other) in FRONT_ANY.get(kind, set())]
        if not options:
            continue
        target = nearest(follower, options, centers)
        assignments[follower] = target
        direction = cardinal(centers[follower], centers[target])
        if direction is not None:
            desired[follower] = direction
        if label(target) in FRONT_FRONT.get(kind, set()):
            reciprocal.setdefault(target, []).append(follower)
    for target, followers in sorted(reciprocal.items()):
        follower = nearest(target, followers, centers)
        assignments[target] = follower
        direction = cardinal(centers[target], centers[follower])
        if direction is not None:
            desired[target] = direction
    for follower in sorted(centers):
        if label(follower) != 'night_stand':
            continue
        targets = [other for other in centers if label(other) == 'bed']
        if targets:
            target = nearest(follower, targets, centers)
            assignments[follower] = target
            desired[follower] = desired[target]
    return desired, assignments


def heading_error(actual, expected):
    return abs((actual - expected + 180) % 360 - 180)

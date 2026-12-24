"""Presentation-only names and functional fronts; never alter scene geometry.

The coordinate adapters are explicit, not inferred from the box's longest edge
or from which direction would make a layout look better. See FRONT_CONVENTIONS.md.
"""
import math


LEGACY_PRESENTATION_VERSION = 'functional-fronts-neutral-labels-v3'
PREVIOUS_PRESENTATION_VERSION = 'functional-fronts-nightstand-headings-neutral-labels-v4'
PRESENTATION_VERSION = 'functional-fronts-uniform-neutral-labels-v5'
DARK_PRESENTATION_VERSION = 'functional-fronts-uniform-charcoal-v6'
ORDERED_REVIEW_VIEWS = (('plan', 'Plan View'), ('oblique1', 'Oblique View 1'), ('oblique2', 'Oblique View 2'))
NIGHTSTAND_HEADING_MEANING = 'saved placement heading; not a drawer/access direction'
FRONT_LEGEND = 'The green arrow points from the center of the object toward its front. On a bed, it points toward the foot.'
LAYOUTGPT_FRONT = '3D-FRONT local +Z mapped to benchmark XY'
LEGACY_LAYOUTGPT_FRONT = 'released local +X orientation heading'

# Display vocabulary is deliberately independent of the frozen matching policy.
# Aliases remove spelling/factory cues, but keep functionally different classes
# (a stool is not a backed chair; a ceiling light is not a floor lamp) distinct.
ALIASES = {
    'single bed': 'bed', 'double bed': 'bed', 'kids bed': 'bed',
    'night stand': 'nightstand', 'corner side table': 'side table',
    'round end table': 'side table', 'sidetable desk': 'side table',
    'simple desk': 'desk', 'dressing table': 'vanity',
    'wardrobe': 'storage', 'closet': 'storage', 'cupboard': 'storage',
    'cabinet': 'storage', 'children cabinet': 'storage', 'dresser': 'storage',
    'wine cabinet': 'storage', 'single cabinet': 'storage', 'kitchen cabinet': 'storage',
    'bookshelf': 'shelf', 'cell shelf': 'shelf', 'large shelf': 'shelf',
    'simple bookcase': 'shelf', 't v stand': 'tv stand',
    'dining chair': 'chair', 'dressing chair': 'chair', 'office chair': 'chair',
    'sofa chair': 'chair', 'armchair': 'chair', 'lounge chair': 'chair',
    'multi seat sofa': 'sofa', 'l shaped sofa': 'sofa', 'loveseat sofa': 'sofa',
    'ceiling lamp': 'ceiling light', 'pendant lamp': 'ceiling light',
    'large plant container': 'plant', 'bin': 'waste bin', 'trash can': 'waste bin',
}

# Only categories whose functional front is established by source conventions.
# Small accessories and freely usable tables have no asserted functional front.
FRONT_MEANINGS = {
    'bed': 'head to foot', 'desk': 'toward the working/user edge',
    'vanity': 'toward the working/user edge', 'chair': 'away from the seat back',
    'sofa': 'away from the backrest', 'storage': 'toward the accessible face',
    'shelf': 'toward the accessible face', 'tv stand': 'toward the accessible face',
    'laptop': 'toward the keyboard/user edge', 'tv': 'out from the screen',
}
# The old dictionary remains available to reproduce historical evidence exactly.
# The current policy treats a declared nightstand front like other storage fronts.
DECLARED_FRONT_MEANINGS = {**FRONT_MEANINGS, 'nightstand': 'toward the accessible face'}


def presentation_label(label):
    name = ' '.join(label.lower().replace('_', ' ').replace('-', ' ').split())
    return ALIASES.get(name, name)


def unit_xy(values):
    if len(values) != 2 or not all(math.isfinite(float(v)) for v in values):
        raise ValueError('Front direction must be a finite XY vector')
    x, y = map(float, values)
    length = math.hypot(x, y)
    if length <= 1e-9:
        raise ValueError('Front direction has no horizontal component')
    return [x / length, y / length]


def layoutgpt_front(orientation_degrees):
    """ATISS row-vector +Z @ R, then source X/Z -> benchmark X/Y."""
    theta = math.radians(float(orientation_degrees))
    return unit_xy([math.sin(theta), math.cos(theta)])


def functional_front(scene, item, *, annotation_version=PRESENTATION_VERSION):
    """Read a verified semantic front, or None where this task asserts none.

    Frozen legacy outputs remain immutable. Their +X heading can be converted
    exactly to +Z-in-XZ without moving a vertex or changing a source transform.
    Unknown conventions fail closed instead of silently assuming an axis.
    """
    meanings = front_meanings(annotation_version)
    if presentation_label(item['label']) not in meanings:
        return None
    direction = _source_direction(scene, item)
    if presentation_label(item['label']) == 'nightstand':
        _validate_root_direction(scene, item, direction)
    return direction


def _source_direction(scene, item):
    """Adapt a saved source axis, including frozen LayoutGPT's earlier +X axis."""
    front = item.get('frontDirection')
    convention = item.get('frontConvention')
    if front is None:
        raise ValueError(f"Missing functional-front evidence for {item.get('id')}")
    x, y = unit_xy(front)
    if convention == LEGACY_LAYOUTGPT_FRONT and scene['model'] == 'layoutgpt':
        return [-y, x]
    if convention == LAYOUTGPT_FRONT and scene['model'] == 'layoutgpt':
        return [x, y]
    if convention == 'SOILIE-3D asset-corrected local +X' and scene['model'] == 'soilie':
        return [x, y]
    if convention == 'Infinigen canonical Subpart.Front local +X axis' and scene['model'] in ('infinigen', 'infinigen_controlled'):
        return [x, y]
    # Explicit convention for synthetic geometry tests, not accepted in packets.
    if convention == 'fixture functional front' and scene.get('fixture') is True:
        return [x, y]
    raise ValueError(f"Unverified front convention for {scene.get('id')}/{item.get('id')}: {convention}")


def uses_opposing_obliques(annotation_version):
    """Select explicit review cameras while keeping unversioned archives frozen."""
    if annotation_version in (PRESENTATION_VERSION, DARK_PRESENTATION_VERSION, PREVIOUS_PRESENTATION_VERSION):
        return True
    if annotation_version in (None, LEGACY_PRESENTATION_VERSION):
        return False
    raise ValueError(f'Unknown annotation version: {annotation_version}')


def includes_placement_headings(annotation_version):
    """Only historical v4 assigned a separate meaning to nightstand arrows."""
    uses_opposing_obliques(annotation_version)  # Validate unknown policies.
    return annotation_version == PREVIOUS_PRESENTATION_VERSION


def front_meanings(annotation_version=PRESENTATION_VERSION):
    uses_opposing_obliques(annotation_version)
    return DECLARED_FRONT_MEANINGS if annotation_version in (PRESENTATION_VERSION, DARK_PRESENTATION_VERSION) else FRONT_MEANINGS


def annotation_meaning(item, *, annotation_version=PRESENTATION_VERSION):
    if includes_placement_headings(annotation_version) and presentation_label(item['label']) == 'nightstand':
        return NIGHTSTAND_HEADING_MEANING
    return front_meanings(annotation_version).get(presentation_label(item['label']))


def annotation_direction(scene, item, *, annotation_version=PRESENTATION_VERSION):
    """Adapt the declared front under the requested, immutable review policy."""
    if not includes_placement_headings(annotation_version) or presentation_label(item['label']) != 'nightstand':
        return functional_front(scene, item, annotation_version=annotation_version)
    direction = _source_direction(scene, item)
    _validate_root_direction(scene, item, direction)
    return direction


def _validate_root_direction(scene, item, direction):
    """Keep source-pose integrity checks independent of reviewer vocabulary."""
    if scene['model'] in ('infinigen', 'infinigen_controlled'):
        # A real Infinigen nightstand must retain the emitted assembly-root pose;
        # the factory name or the shape of its enclosing box cannot supply it.
        transform = item.get('transform')
        try:
            root_axis = unit_xy([transform[0][0], transform[1][0]])
            valid_matrix = len(transform) == 4 and all(len(row) == 4 for row in transform)
            valid_matrix = valid_matrix and all(math.isfinite(float(v)) for row in transform for v in row)
        except (TypeError, IndexError, ValueError):
            valid_matrix = False
        if not valid_matrix or math.dist(root_axis, direction) > 1e-6:
            raise ValueError(f"Missing or inconsistent Infinigen nightstand root heading for {item.get('id')}")

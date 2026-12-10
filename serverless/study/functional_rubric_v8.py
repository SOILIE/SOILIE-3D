"""Judge absolute size and relative proportions within one of five dimensions."""
from serverless.study import functional_rubric_v7 as previous

VERSION = 'functional-use-v8'
PROFILES = previous.PROFILES
STIMULUS_VERSION = previous.STIMULUS_VERSION
CHECKLIST = previous.CHECKLIST
EVIDENCE_INSTRUCTION = previous.EVIDENCE_INSTRUCTION

DIMENSION_GUIDE = {**previous.DIMENSION_GUIDE, 'proportions': (
    'Size', 'Are individual objects plausibly life-sized for their categories, and are their sizes plausible relative to one another?')}
OVERVIEW = previous.OVERVIEW.replace(' — '.join(previous.DIMENSION_GUIDE['proportions']),
                                     ' — '.join(DIMENSION_GUIDE['proportions']), 1)

SIZE = (
    'Judge both parts of Size on each side, including lights and accessories. Return one overall size judgment.\n\n'
    'Absolute size — one observation per numbered object. Ask whether the object is plausibly life-sized for '
    'its category. Read boxDimensionsM for the longer and shorter horizontal spans and the vertical height '
    'in metres. The spans measure the smallest rectangle enclosing the object box in plan. The height runs '
    'from the bottom to the top of the box in the pose shown. Use boxVolumesM3 for its enclosing-box volume '
    'in cubic metres. Boxes include empty space, such as the space beneath a tabletop. When size seems '
    'implausible, name the object and the measurement that supports that conclusion.\n\n'
    'Relative proportions — one observation per unordered pair of objects. Ask whether the two boxes have '
    'plausible volumes relative to one another. In volumeRatios, each value divides the first object’s box '
    'volume by the second’s within that room. A ratio of 2 means twice the volume. Name the objects and '
    'their ratio when a relative discrepancy matters. If all objects were twice as long, wide and tall, '
    'their pairwise ratios would stay the same even though their absolute sizes could be implausible.\n\n'
    'Allow for ordinary variation within each category and apply the same standard to both rooms. Use uncertain '
    'when the measurements and category label leave a suspected problem unresolved. Every object and pair is '
    'relevant, so never use not_applicable. Exclude appearance, facing, spacing and apparent size on the screen.\n\n'
    'For the overall judgment, weigh established defects from both checks by severity and how widely they '
    'affect the room. Consider affected objects for absolute size and affected pairs for relative proportions. '
    'Pairs are more numerous by construction. Do not tally the two lists together or give extra weight to '
    'one abnormal object just because it occurs in many pairs. If the rooms have comparably serious problems '
    'on different checks and neither has a clear overall advantage, choose tie and explain the trade-off.'
)

# Keep the rest of the frozen relationships instructions word for word.
RELATIONSHIPS = previous.DIMENSIONS['relationships'].replace(
    'A bedside surface serves the person near the bed head.',
    'If a surface appears to serve a bed, identify where someone could reach it, for example while lying '
    'near the pillow or sitting at the foot of the bed. Either placement can be useful. A nearby surface '
    'can also serve a different activity.'
)
ACCESS = previous.DIMENSIONS['access'].replace('its heading alone', 'its facing alone')
DIMENSIONS = {**previous.DIMENSIONS, 'proportions': SIZE, 'relationships': RELATIONSHIPS, 'access': ACCESS}


def prompt(profile):
    label, _ = DIMENSION_GUIDE[profile]
    sections = [OVERVIEW, f'Your assignment — {label}\n{DIMENSIONS[profile]}', previous.READING]
    if profile in ('relationships', 'access', 'room_function'):
        sections.append(previous.SPATIAL_EVIDENCE)
    return '\n\n'.join([*sections, CHECKLIST])


def version(profile):
    return VERSION

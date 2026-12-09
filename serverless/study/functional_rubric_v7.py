"""Review one dimension in the context of the five questions the study asks."""
from serverless.study.functional_rubric_v6 import PROFILES, STIMULUS_VERSION

VERSION = 'functional-use-v7'

# Every reviewer sees these questions in the same order before learning their role.
DIMENSION_GUIDE = {
    'orientation': ('Orientation', 'Which way does each marked object face relative to its intended use?'),
    'proportions': ('Relative size', 'Are the volume ratios between pairs of furniture or accessory boxes plausible?'),
    'relationships': ('Relationships', 'Does the placement of two objects support a specific interaction between them?'),
    'access': ('Access / circulation', 'Is there usable space to reach and use each functional object in its present location?'),
    'room_function': ('Room function', 'How well does the arrangement support the activities of the room as a whole?'),
}
OVERVIEW = (
    'Five dimensions of room review\n' +
    '\n'.join(f'{i}. {label} — {question}'
              for i, (label, question) in enumerate(DIMENSION_GUIDE.values(), 1)) +
    '\nEach judgment compares the two rooms on one of these questions. A feature can have more than one '
    'consequence. Score only the consequence relevant to the dimension assigned below.'
)

DIMENSIONS = {
    'orientation': (
        'For each marked object, follow its arrow and identify the direction appropriate to its role. '
        'Seating arrows point away from the backrest, desk arrows indicate the working edge, and storage arrows '
        'indicate the accessible face. A chair at a desk should face the working edge. A seating group can face its own activity. '
        'For a nightstand serving a bed, check whether its front points in the same direction as the bed’s '
        'head-to-foot arrow. Use the bed it serves in a room with several beds. '
        'There is no requirement to face the room center, align with every bed, or put a bed head against a wall.\n\n'
        'Separate facing from space. A chair facing away from its desk can have a facing problem even with ample clearance. '
        'A chair facing the desk with too little room to pull back can have a sensible orientation. '
        'Leave the pullback gap to Access / circulation. A cabinet whose front points straight into an adjacent wall '
        'can have a facing problem. Simply pointing toward another piece of furniture does not establish one. '
        'For a facing defect, name the marked front, what it faces, and why that direction conflicts with its use. '
        'Record one observation per object on each side. Use not_applicable for every object without a marked front.'
    ),
    'proportions': (
        'Assess every supplied unordered pair on each side, including lights and accessories. Use the supplied ratio '
        'of the first object’s enclosing-box volume to the second’s within that room. Identify the two numbered '
        'objects and their ratio when a size discrepancy drives your decision. Multiplying all volumes in one room '
        'by a common factor leaves its ratios unchanged. A small normalization object can make other values look large.\n\n'
        'Apply the same allowance for ordinary variation to both rooms. The catalog gives example envelope volumes '
        'from a small single-retailer sample. Its ranges are reference points. An outlying ratio alone does not '
        'establish a defect. Missing catalog coverage carries no penalty. Assume ordinary furniture sizes. '
        'Do not invent a miniature or specialist piece to explain either side. Where category breadth or '
        'limited evidence prevents a conclusion, use uncertain. '
        'Every pair is relevant, so never use not_applicable. Exclude shape, aspect ratio, absolute size, facing, '
        'spacing and comparisons of screen size between panels. Boxes include empty space.'
    ),
    'relationships': (
        'For every unordered pair on each side, decide whether the objects have an identifiable interaction. '
        'Judge whether their relative positions, distance and grouping support that interaction. For example, '
        'a chair across the room from its desk can be easy to reach yet poorly placed for working at that desk. '
        'A bedside surface serves the person near the bed head. Separate activity groups can be sensible. '
        'Use not_applicable when there is no identifiable interaction between the two objects.\n\n'
        'A coffee table in front of a sofa can be usefully within reach. If claiming interference, say which objects '
        'interfere and what use is impaired. Check the gap, how much of the front is spanned, and height in the '
        'oblique views. A box intersection or an object somewhere between two others is insufficient on its own. '
        'An obstruction of an actual TV sightline requires evidence about the screen and its height. '
        'Leave an object’s facing by itself to Orientation, the approach space for one object to Access / circulation, '
        'and the overall activity pattern to Room function.'
    ),
    'access': (
        'For each functional object on each side, identify the space a person would use to approach or operate it. '
        'Keep the arrangement as shown. A chair facing its desk can still lack room to pull back. Conversely, '
        'a chair facing away from its desk earns no access penalty for its heading alone. Use a front arrow to '
        'locate the relevant side. For an access defect, identify that side, the obstruction, and the movement '
        'or use it blocks. If a front faces an adjacent wall, assess the actual usable space there.\n\n'
        'A bed needs one complete accessible edge other than its head. The foot edge qualifies, and a complete '
        'long side is preferable with other factors equal. Check the full sofa front, the approach to a bedside '
        'unit’s front, and at least one usable position at a desk. Ordinary tucked chairs may pull or turn locally '
        'without moving other furniture. Check the available movement space and end position. A box-clear candidate '
        'supports that specific local movement. A not_established search result alone leaves feasibility uncertain.\n\n'
        'Consider all neighbors across the relevant front and the extent of any blockage. A tall object may impair '
        'use of a viewing position if it blocks the sightline to an actual TV. Decorative objects need no '
        'separate approach and receive '
        'not_applicable as destinations, though they can obstruct another object. Limit circulation judgments to '
        'visible local space. Door positions, door swings, entrance routes and accessibility compliance are outside '
        'scope. Leave whether furniture faces the right target to Orientation.'
    ),
    'room_function': (
        'Identify the activities supported by the furniture actually present, such as sleeping, working or sitting '
        'together. For each object on each side, record its role in an activity or zone. Use not_applicable if no '
        'activity can be established for it. Then compare whether each room’s arrangement lets those activities '
        'work together. A clear aisle alone does not make a work or seating area usable.\n\n'
        'Use local details only to explain a consequence for an activity. For example, a blocked chair matters here '
        'if it prevents use of the room’s working position. Ordinary tucked chairs can serve a desk if locally '
        'usable. A bed needs one complete accessible non-head edge, which can be the foot. A sofa needs front '
        'access, and a desk needs one working position. Give loss of an existing activity more weight than minor inconvenience. '
        'Avoid adding up the other four scores, rewarding more furniture, or penalizing missing expected furniture.'
    ),
}

READING = (
    'Read both rooms\n'
    'Use the numbered Plan View, Oblique View 1 and Oblique View 2. The oblique views look from opposite sides '
    'at the same elevation and zoom within each room. Each room is fitted separately, so screen size cannot '
    'establish physical scale across rooms. Numbers identify the same '
    'object across its three views. A green arrow points from the object’s center toward its modeled front. '
    'On a bed it points toward the foot. Use the marked direction as given. Do not infer a front where no '
    'arrow is shown. Arrow length serves legibility.\n'
    'Use the objects and geometry supplied. Do not infer a generator, hidden parts, absent counterparts, or a TV '
    'from a TV stand. Give no preference to room outline or inventory alone. An enclosing box can contain empty '
    'space. Check both height and plan evidence before inferring interference. Resolve discrepancies between '
    'the views and the supplied measurements. If the evidence cannot resolve a '
    'dimension-relevant claim, record uncertain.'
)
CHECKLIST = (
    'Record the comparison\n'
    'Complete every entry in requiredObservations on each side exactly once. Use the numbered object IDs as '
    'strings. For severity, none means plausible, minor a limited disadvantage, major a clear substantial defect, '
    'uncertain insufficient evidence, and not_applicable a genuinely irrelevant entry. Give a brief observable '
    'fact for each entry (180 characters maximum).\n'
    'Then choose left, right or tie for judgement. Choose a side only for a clear, meaningful advantage on the '
    'assigned dimension. Weigh severity first, then the proportion affected. Use tie for similarly plausible '
    'rooms, balanced trade-offs, or material uncertainty. Apply the same standard on both sides. '
    'For errorChoice, separately identify which side shows a dimension-relevant problem '
    '(left, right, both, neither or uncertain). Confidence is an integer from 1 (very uncertain) to 5 '
    '(very confident). It does not break a tie. In note, give the decisive comparison in at most 500 characters. '
    'Return only the requested JSON, with observations first. No target distribution of judgments is expected.'
)
EVIDENCE_INSTRUCTION = (
    'Case evidence follows. Object numbers refer to the key on that side of the image. Use the measurements '
    'that bear on your assigned question. A measurement alone is not a severity rating.'
)
SPATIAL_EVIDENCE = (
    'Reading the spatial measurements\n'
    'Front gaps are in units of the approached object’s depth. A negative gap indicates projected overlap. '
    'Frontage fractions give the share of the front spanned. Neither quantity establishes solid contact or '
    'person clearance. Chair candidates test straight box translations up to two chair depths backward or sideways '
    'and a clear chair-sized front patch, subject to boxes and room boundaries. These checks establish neither '
    'turning clearance nor a connected path for a person.'
)


def prompt(profile):
    label, _ = DIMENSION_GUIDE[profile]
    sections = [OVERVIEW, f'Your assignment — {label}\n{DIMENSIONS[profile]}', READING]
    if profile in ('relationships', 'access', 'room_function'):
        sections.append(SPATIAL_EVIDENCE)
    return '\n\n'.join([*sections, CHECKLIST])


def version(profile):
    return VERSION

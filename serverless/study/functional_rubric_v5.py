"""Pre-judgment placement-heading refresh; historical v1-v4 text stays frozen."""
from serverless.study import functional_rubric_v3 as previous

VERSION = 'functional-use-v5'
STIMULUS_VERSION = 'numbered-opposite-obliques-v1'
PROFILES = previous.PROFILES
COMMON = previous.COMMON.replace(
    'Cyan arrows give verified functional fronts; arrow length is a screen-space legibility aid, not clearance.',
    'Green arrows show the supplied object directions; a saved placement heading records generator '
    'rotation without establishing a drawer or access face. Arrow length is a screen-space legibility '
    'aid, not clearance.').replace(
    'numbered plan, oblique and birdseye views.',
    'numbered Plan View, Oblique View 1 and Oblique View 2. The two oblique views have the same elevation '
    'and opposite azimuths, 180 degrees apart, with a shared zoom within each room.').replace(
    'Panels are independently fitted; screen size is not physical scale.',
    'Rooms are independently fitted; screen size is not physical scale.')
DIMENSIONS = dict(previous.DIMENSIONS)
DIMENSIONS['orientation'] = DIMENSIONS['orientation'].replace(
    "Assess whether marked functional fronts face sensibly for each object's role and the relevant objects present.",
    "Assess whether marked functional fronts and placement headings face sensibly for each object's role "
    "and the relevant objects present.") + (
    ' Compare a nightstand placement heading with the relevant bed head-to-foot direction and its bedside '
    'role, independently of drawer presence. Do not require every nightstand to match every bed in a multi-bed room. '
    'An unmarked side table has no asserted placement direction.')
DIMENSIONS['access'] = DIMENSIONS['access'].replace(
    'front, and nightstands need front access.',
    'front. Nightstands need a reachable, usable bedside surface; a placement heading alone does not '
    'establish a required access face. Assess drawer or door approach only when supplied evidence '
    'establishes those features.')
CHECKLIST = previous.CHECKLIST.replace(
    'orientation entries without an asserted front are not_applicable.',
    'orientation entries without an asserted functional front or placement heading are not_applicable.')
EVIDENCE_INSTRUCTION = previous.EVIDENCE_INSTRUCTION + (
    ' Object direction and directionKind identify the marked arrow meaning; placement_heading does not '
    'assert a functional access front. A null front with a marked placement direction does not make '
    'orientation not_applicable. Front-gap facts apply only to asserted functional fronts, not '
    'placement headings.')


def prompt(profile):
    text = COMMON + 'Assigned dimension: ' + profile + '. ' + DIMENSIONS[profile] + '\n\n' + CHECKLIST
    # The new protocol must not silently inherit a historical camera reference
    # through a dimension or checklist when frozen rubrics are reused above.
    if 'bird' in (text + EVIDENCE_INSTRUCTION).lower() or not all(
            title in text for title in ('Plan View', 'Oblique View 1', 'Oblique View 2')):
        raise ValueError('Reviewer instructions disagree with the opposite-oblique camera policy')
    return text


def version(profile):
    return VERSION

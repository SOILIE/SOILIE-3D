"""Uniform modeled-front instructions; historical review versions stay frozen."""
from serverless.study import functional_rubric_v3 as previous

VERSION = 'functional-use-v6'
STIMULUS_VERSION = 'numbered-modeled-fronts-opposite-obliques-v1'
PROFILES = previous.PROFILES
COMMON = previous.COMMON.replace(
    'Cyan arrows give verified functional fronts; arrow length is a screen-space legibility aid, not clearance.',
    'Read each green arrow from the object\'s center toward its modeled front. On a bed, the arrowhead '
    'points toward the foot. Arrow length is a screen-space legibility aid, not clearance.').replace(
    'numbered plan, oblique and birdseye views.',
    'numbered Plan View, Oblique View 1 and Oblique View 2. The two oblique views have the same elevation '
    'and opposite azimuths, 180 degrees apart, with a shared zoom within each room.').replace(
    'Panels are independently fitted; screen size is not physical scale.',
    'Rooms are independently fitted; screen size is not physical scale.')
DIMENSIONS = dict(previous.DIMENSIONS)
# Retain the ordinary bedside alignment relationship without v5's separate
# placement-heading semantics or access exemption.
DIMENSIONS['orientation'] += (
    ' Compare bedside furniture with the relevant bed head-to-foot direction and its bedside role; '
    'do not require a relationship with every bed in a multi-bed room.')
CHECKLIST = previous.CHECKLIST
EVIDENCE_INSTRUCTION = previous.EVIDENCE_INSTRUCTION + (
    ' Object front and direction identify the marked modeled front; directionKind is functional_front. '
    'Judge normal functional use from the supplied evidence, and use uncertain when a claimed '
    'problem cannot be established.')


def prompt(profile):
    text = COMMON + 'Assigned dimension: ' + profile + '. ' + DIMENSIONS[profile] + '\n\n' + CHECKLIST
    if 'bird' in (text + EVIDENCE_INSTRUCTION).lower() or not all(
            title in text for title in ('Plan View', 'Oblique View 1', 'Oblique View 2')):
        raise ValueError('Reviewer instructions disagree with the opposite-oblique camera policy')
    return text


def version(profile):
    return VERSION

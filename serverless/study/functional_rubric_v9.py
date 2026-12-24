"""Six-dimension overview, five furniture assignments, and a distinct native-door supplement."""
from serverless.study import functional_rubric_v8 as previous

VERSION = 'functional-use-v9'
PROFILES = previous.PROFILES  # The sixth dimension is not a primary furniture assignment.
DOOR_PROFILE = 'door_access'
STIMULUS_VERSION = previous.STIMULUS_VERSION
CHECKLIST = previous.CHECKLIST
EVIDENCE_INSTRUCTION = previous.EVIDENCE_INSTRUCTION
DIMENSION_GUIDE = {**previous.DIMENSION_GUIDE,
    'access': ('General accessibility / circulation', 'Is there usable space within the room to approach and operate each functional object, independently of doorway positions?'),
    DOOR_PROFILE: ('Doorway accessibility', 'Do the actual marked entrances offer useful routes into and out of the room and to its usable activity areas?')}
OVERVIEW = ('Six dimensions of room review\n' + '\n'.join(
    f'{i}. {label} — {question}' for i,(label,question) in enumerate(DIMENSION_GUIDE.values(),1)) +
    '\nEach judgment compares the rooms on one assigned question only. The sixth is evaluated only in a separate packet with verified native doorway markers on both sides. '
    'When markers are not supplied, do not infer that doors are absent or blocked and do not assign the sixth dimension. '
    'General accessibility concerns usable space inside the room, not access from doors. Doorway accessibility concerns entry-linked routes, not local furniture clearance by itself. '
    'Score only the consequence relevant to your assigned dimension; room function concerns the activities supported by the furniture, not a separate doorway score.')
DIMENSIONS = {**previous.DIMENSIONS,
    'access': previous.DIMENSIONS['access'] + '\n\nFor this general-accessibility judgment, start conceptually within the room; do not assume an entry location. Evaluate local approach and operation, interior movement space and actual obstructions, not access from an entrance or the number of doors.',
    'room_function': previous.DIMENSIONS['room_function'] + '\n\nEvaluate the activities enabled by the furniture arrangement, independently of any unobserved doorway positions. Entry-linked route accessibility is the sixth, separate dimension.'}


def prompt(profile):
    if profile not in PROFILES:
        raise ValueError('Doorway accessibility requires a distinct native-door packet')
    label,_ = DIMENSION_GUIDE[profile]
    sections=[OVERVIEW,f'Your assignment — {label}\n{DIMENSIONS[profile]}',previous.previous.READING]
    if profile in ('relationships','access','room_function'):
        sections.append(previous.previous.SPATIAL_EVIDENCE)
    return '\n\n'.join([*sections,CHECKLIST])


def version(profile):
    if profile not in PROFILES: raise ValueError('Not a primary furniture assignment')
    return VERSION

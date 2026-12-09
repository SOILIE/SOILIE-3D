"""Read Infinigen front evidence independently of the presented arrow.

The saved root matrix can verify coordinate conversion, but cannot certify that
an emitted mesh actually retained its factory's functional landmarks. Keep that
distinction visible to callers rather than treating canonical face tags as a
second, independent observation of the furniture's function.
"""
import math
import re
import json
from pathlib import Path

from serverless.cloud_benchmark.front_infinigen_native import item_digest

from serverless.benchmark.review_annotations import FRONT_MEANINGS, presentation_label


_SOURCE = 'Infinigen fb7991e06580639202a4687937082cb63e931eb0'
_NATIVE_RECEIPTS = Path(__file__).resolve().parents[2] / '.codex/front-infinigen-20261208/receipts.json'


def _native_receipts():
    # Private scene identities and archive keys stay out of committed code.
    if not _NATIVE_RECEIPTS.is_file():
        return []
    return json.loads(_NATIVE_RECEIPTS.read_text(encoding='utf-8'))
_LANDMARKS = {
    'BedFactory': (
        'assets/seating/bed.py',
        'Factory places pillows at local X 0.1–0.4 times bed size and foot '
        'towels at X 0.5–0.8 times size; head-to-foot therefore follows +X.'),
    'ChairFactory': (
        'assets/seating/chairs/chair.py',
        'Factory builds the seat toward local -Y from its back, then bakes '
        'a +90 degree Z rotation; away from the back follows +X.'),
    'SimpleDeskFactory': (
        'assets/shelves/simple_desk.py',
        'Factory bakes a +90 degree Z rotation of the depth axis. A symmetric '
        'desk top alone does not establish a unique working edge.'),
    'SidetableDeskFactory': (
        'assets/shelves/simple_desk.py',
        'Factory builds a square top and four symmetrically placed cylindrical '
        'legs, then bakes a +90 degree Z rotation. This factory has no drawer, '
        'door or handle branch and establishes no unique accessible face.'),
    'SideTableFactory': (
        'assets/tables/dining_table.py',
        'Factory inherits TableDiningFactory and builds a square top with '
        'straight, pedestal or square supports and optional stretchers. No '
        'drawer, door or handle branch establishes a unique accessible face.'),
}


def source_evidence(scene, item):
    """Return a source-axis check; never read frontDirection/frontConvention.

    ``vector`` is the horizontal projection of the root's local +X. Missing or
    malformed transforms return no vector, with the reason, so an audit can
    display incomplete evidence without substituting its existing arrow.
    """
    result = {
        'vector': None,
        'basis': 'Infinigen saved root transform, local +X',
        'landmark': 'No per-instance native mesh landmarks were inspected.',
        'source': _SOURCE,
        'sourcePath': 'core/tagging.py:CANONICAL_TAG_MEANINGS',
        'nativeLandmarksVerified': False,
    }
    if scene.get('model') not in ('infinigen', 'infinigen_controlled'):
        result['basis'] = 'Not an Infinigen scene'
        return result
    label = presentation_label(item.get('label', ''))
    operator_only = label in ('side table', 'nightstand')
    if label not in FRONT_MEANINGS and not operator_only:
        result['basis'] = 'No functional front asserted for this category'
        return result
    if operator_only:
        # Preserve the coordinate heading separately from functional access.
        # A reviewer may score a nightstand placement arrow without claiming
        # that this axis identifies a drawer or a unique accessible face.
        result['rendererAxis'] = {'vector': None, 'basis': result['basis']}
        result['basis'] = 'No functional front asserted for this category'
        result['semanticFrontVerified'] = False

    # Source tags identify a factory, not an observed backrest/pillow location.
    factories = [match.group(1) for tag in item.get('sourceTags', [])
                 if isinstance(tag, str)
                 and (match := re.fullmatch(r'FromGenerator\((\w+Factory)\)', tag))]
    if len(factories) == 1:
        result['factory'] = factories[0]
        if factories[0] in _LANDMARKS:
            path, detail = _LANDMARKS[factories[0]]
            result['factorySourcePath'] = path
            result['landmark'] = detail + ' This instance has no native landmark verification.'
    if 'factorySourcePath' not in result:
        result['landmark'] = (
            'Canonical Front is the maximum local-X surface. No independent '
            'functional landmark is established here for this factory or instance.')

    matrix = item.get('transform')
    try:
        if len(matrix) != 4 or any(len(row) != 4 for row in matrix):
            raise ValueError
        if any(isinstance(value, bool) or not isinstance(value, (int, float))
               or not math.isfinite(value) for row in matrix for value in row):
            raise ValueError
        if any(abs(float(value) - expected) > 1e-8
               for value, expected in zip(matrix[3], (0, 0, 0, 1))):
            raise ValueError
        x, y, z = (float(matrix[index][0]) for index in range(3))
        length = math.hypot(x, y)
        if length <= 1e-8:
            result['basis'] = 'Saved local +X has no usable horizontal projection'
            return result
    except (TypeError, ValueError, OverflowError):
        result['basis'] = 'Missing or invalid saved 4 by 4 root transform'
        return result
    if operator_only:
        result['rendererAxis']['vector'] = [x / length, y / length]
        result['axisTiltDegrees'] = math.degrees(math.atan2(abs(z), length))
        return result
    result['vector'] = [x / length, y / length]
    result['axisTiltDegrees'] = math.degrees(math.atan2(abs(z), length))
    for receipt in _native_receipts():
        if receipt['sceneId'] != scene.get('id') or receipt['objectId'] != item.get('id'):
            continue
        try:
            matches = receipt['itemDigest'] == item_digest(item)
        except KeyError:
            matches = False
        if not matches:
            continue
        result['nativeLandmarksVerified'] = True
        result['nativeLandmarkEvidence'] = receipt
        if 'landmarkSummary' in receipt:
            result['landmark'] = receipt['landmarkSummary'] + ' ' + receipt['limits']
            break
        result['landmark'] = (
            f"Native archive checked: {len(receipt['pillowNames'])} parent-linked pillows "
            f"and {len(receipt['towelNames'])} foot towel(s). "
            'All pillow origins are headward of all towel origins in this emitted bed. '
            'This confirms head-to-foot +X for this bed; these are saved object origins, '
            'not evaluated mesh centroids.') if receipt['allPillowsHeadwardOfAllTowels'] else (
                'Native pillow/towel ordering disagrees with the expected +X convention; inspect this case.')
        break
    return result

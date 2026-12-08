"""Inspect source yaw independently of a frozen LayoutGPT arrow annotation.

The released layouts contain boxes, not selected meshes. A source-frame direction
therefore checks the yaw convention, but cannot establish a particular asset's
headboard, backrest or accessible face. Never infer those landmarks from shape.
"""
from __future__ import annotations

import hashlib
import json
import math
import re
from functools import lru_cache
from pathlib import Path

from serverless.benchmark.import_layoutgpt import COMMIT, FILES, verify_source


class SourceLookup:
    """Optional server-side, hash-checked original prediction lookup; no writes.

    Supply original released JSON bytes or retained API response bytes. Nothing
    is fetched implicitly, and raw prompts/provider bodies are never returned.
    """

    def __init__(self):
        self.releases = {}
        self.responses = {}
        self.records = {}

    def add_cache(self, raw, checksum):
        if hashlib.sha256(raw).hexdigest() != checksum:
            raise ValueError('Source evidence cache checksum differs')
        document = json.loads(raw)
        if document.get('schemaVersion') != 1:
            raise ValueError('Unknown source evidence cache')
        for record in document['records']:
            self.records[record['sceneId'], record['objectId']] = record

    def add_released(self, raw, room_type):
        checksum = verify_source(raw, room_type)
        self.releases[checksum] = json.loads(raw)

    def load_released(self):
        """Explicit opt-in: read both pinned author JSONs into memory over HTTPS.

        Call once during gallery setup, never for each object. No source files,
        credentials or cloud objects are written. Failure is visible to caller.
        """
        from urllib.request import urlopen
        for room_type, filename in FILES.items():
            url = f'https://raw.githubusercontent.com/UCSB-AI/LayoutGPT/{COMMIT}/llm_output/3D/{filename}'
            with urlopen(url, timeout=30) as response:
                self.add_released(response.read(), room_type)
        return self

    def add_response(self, raw, parser):
        """parser must be the separately pinned original parse_3D_layout."""
        response = json.loads(raw)
        objects = []
        for line in response['choices'][0]['message']['content'].splitlines():
            if not line.strip():
                continue
            try:
                label, box = parser(line, 'px')
                if label is not None:
                    objects.append((label, box))
            except (ValueError, KeyError, TypeError):
                pass  # Match importer instance numbering, including parse failures.
        self.responses[hashlib.sha256(raw).hexdigest()] = objects

    def prediction(self, scene, index):
        p = scene['provenance']
        if p.get('inferenceRerun') is False:
            rows = self.releases.get(p.get('sha256'))
            if rows is not None and p.get('file') == FILES.get(scene.get('roomType')):
                return rows[p['row']]['object_list'][index], {'sourceRow': p['row'], 'sourceFile': p['file']}
        rows = self.responses.get(p.get('responseSha256'))
        if rows is not None:
            return rows[index], {'responseSha256': p['responseSha256']}
        return None


def object_binding(item):
    """Bind source yaw to the complete object geometry, without its annotation."""
    data = {k: item[k] for k in ('id', 'label', 'corners')}
    return hashlib.sha256(json.dumps(data, sort_keys=True, separators=(',', ':')).encode()).hexdigest()


def extract_archive_sources(stream, expected_sha256, lookup, response_hashes, parser):
    """Read an original tar.gz once with bounded memory and verify its full hash.

    Only wanted raw provider responses (each at most 4 MiB) are parsed. The
    caller must discard the lookup on failure; no unverified cache is written.
    File members are never extracted to disk. Return matched raw-response count.
    """
    import tarfile
    hasher = hashlib.sha256()

    class Reader:
        def read(self, n=-1):
            data = stream.read(n)
            hasher.update(data)
            return data

    reader = Reader()
    found = set()
    with tarfile.open(fileobj=reader, mode='r|gz') as archive:
        for member in archive:
            if (member.isfile() and '/responses/' in member.name.replace('\\', '/')
                    and member.name.endswith('.json') and member.size <= 4*1024*1024):
                raw = archive.extractfile(member).read()
                checksum = hashlib.sha256(raw).hexdigest()
                if checksum in response_hashes:
                    lookup.add_response(raw, parser)
                    found.add(checksum)
    while reader.read(1024*1024):
        pass
    if hasher.hexdigest() != expected_sha256:
        raise ValueError('Original archive checksum differs; discard lookup')
    return len(found)


def cache_document(scenes, lookup, provenance):
    """Create a minimal operator cache only from matching original predictions."""
    records = []
    for scene in scenes:
        for item in scene['objects']:
            evidence = source_evidence(scene, item, lookup)
            if evidence.get('evidenceKind') != 'original-prediction':
                continue
            record = {'sceneId': scene['id'], 'objectId': item['id'],
                      'objectBindingSha256': object_binding(item)}
            record.update({k: evidence[k] for k in ('sourceOrientationDegrees', 'sourceFile', 'sourceRow', 'responseSha256') if k in evidence})
            records.append(record)
    return {'schemaVersion': 1, 'provenance': provenance, 'records': records}


@lru_cache(maxsize=1)
def default_source_lookup():
    """Discover the operator's small extracted cache once; never fetch remotely.

    The cache contains original angles and full object-binding digests, not raw
    chats, reviewer data or assets. Its adjacent receipt pins its exact bytes.
    Missing files preserve the explicitly labelled ordered-box fallback.
    """
    root = Path(__file__).resolve().parents[2]
    folder = root / '.codex/front-source-evidence'
    lookup = SourceLookup()
    try:
        pin = json.loads((folder / 'layoutgpt-source-receipt.json').read_bytes())
        lookup.add_cache((folder / 'layoutgpt-source.json').read_bytes(), pin['sha256'])
    except (OSError, KeyError, ValueError, TypeError):
        pass
    return lookup


def _ordered_frame(item):
    """Verify geometry.py product order; 0→2 is local +Y/source +Z.

    It is essential to check the entire order, not choose the longest box edge.
    The known importer maps source X/Z to XY and applies negative source yaw.
    """
    points = item['corners']
    if len(points) != 8 or any(len(p) != 3 for p in points):
        raise ValueError('Not eight XYZ corners')
    if not all(math.isfinite(float(v)) for p in points for v in p):
        raise ValueError('Nonfinite corner')
    edges = [[float(points[i][j])-float(points[0][j]) for j in range(3)] for i in (4, 2, 1)]
    lengths = [math.sqrt(sum(v*v for v in e)) for e in edges]
    if min(lengths) <= 1e-9:
        raise ValueError('Degenerate box')
    tolerance = max(lengths)*1e-7
    for i in range(8):
        expected = [float(points[0][j])+sum(edges[k][j] for k, bit in enumerate((4, 2, 1)) if i & bit) for j in range(3)]
        if any(abs(float(points[i][j])-expected[j]) > tolerance for j in range(3)):
            raise ValueError('Unknown corner order')
    x, y, z = edges
    if (abs(x[2]) > tolerance or abs(y[2]) > tolerance
            or abs(z[0])+abs(z[1]) > tolerance or z[2] <= 0
            or abs(sum(a*b for a, b in zip(x, y))) > lengths[0]*lengths[1]*1e-7
            or x[0]*y[1]-x[1]*y[0] <= 0):
        raise ValueError('Unknown imported frame')
    return [y[0]/lengths[1], y[1]/lengths[1]]


def source_evidence(scene, item, lookup=None):
    """Return a source-frame vector and explicit limits, never read the arrow.

    An optional SourceLookup upgrades reconstructed box yaw to original emitted
    yaw. A model/stage/commit guard prevents applying this ordering to arbitrary
    boxes; the gallery additionally verifies the canonical scene's frozen hash.
    """
    result = {'vector': None, 'basis': 'Source direction unavailable',
              'landmark': 'No asset mesh, headboard, backrest or accessible-face landmark is established by this box release.',
              'meshLandmarkVerified': False}
    p = scene.get('provenance', {})
    if (scene.get('model') != 'layoutgpt' or p.get('commit') != COMMIT
            or scene.get('stage') not in ('released-final-layout', 'api-final-layout')):
        return result
    result['sourceCommit'] = COMMIT
    result['sourceUrl'] = f'https://github.com/UCSB-AI/LayoutGPT/tree/{COMMIT}'
    try:
        match = re.fullmatch(r'object-(\d+)', item['id'])
        if match is None:
            return result
        index = int(match.group(1))
        if scene['objects'][index] != item:
            return result
        lookup = lookup if lookup is not None else default_source_lookup()
        cached = lookup.records.get((scene['id'], item['id']))
        if cached is not None:
            if cached['objectBindingSha256'] != object_binding(item):
                result['basis'] = 'Original prediction differs from frozen object'
                return result
            angle = float(cached['sourceOrientationDegrees'])
            if not math.isfinite(angle):
                return result
            result.update({k: cached[k] for k in ('sourceRow', 'sourceFile', 'responseSha256') if k in cached})
            result.update(vector=[math.sin(math.radians(angle)), math.cos(math.radians(angle))],
                          sourceOrientationDegrees=angle, sourceObjectIndex=index,
                          evidenceKind='original-prediction', basis='Original model-emitted yaw; source +Z',
                          axisExplanation='Source +Z maps to [sin(yaw), cos(yaw)] in the plan. This is a coordinate convention, not a visible furniture landmark.')
            if 'sourceFile' in cached:
                result['sourceUrl'] = f'https://github.com/UCSB-AI/LayoutGPT/blob/{COMMIT}/llm_output/3D/{cached["sourceFile"]}'
            return result
        vector = _ordered_frame(item)
        original = lookup.prediction(scene, index) if lookup else None
        if original:
            (label, box), identity = original
            # Original instance, category and full box must identify this object.
            from serverless.benchmark.geometry import box_corners
            angle = float(box['orientation'])
            corners = box_corners([box[k] for k in ('left', 'top', 'depth')],
                                  [box[k] for k in ('length', 'width', 'height')], -angle)
            if label != item['label'] or any(not math.isclose(a, b, rel_tol=1e-9, abs_tol=1e-7)
                    for arow, brow in zip(corners, item['corners']) for a, b in zip(arow, brow)):
                result['basis'] = 'Original prediction differs from frozen object'
                return result
            result.update(identity)
            if 'sourceFile' in identity:
                result['sourceUrl'] = f'https://github.com/UCSB-AI/LayoutGPT/blob/{COMMIT}/llm_output/3D/{identity["sourceFile"]}'
            result.update(vector=[math.sin(math.radians(angle)), math.cos(math.radians(angle))],
                          sourceOrientationDegrees=angle, basis='Original model-emitted yaw; source +Z',
                          evidenceKind='original-prediction')
        else:
            angle = math.degrees(math.atan2(vector[0], vector[1]))
            result.update(vector=vector, reconstructedOrientationDegrees=angle,
                          basis='Imported ordered box frame; source +Z', evidenceKind='ordered-box-frame')
        result['sourceObjectIndex'] = index
        result['axisExplanation'] = 'Source +Z maps to [sin(yaw), cos(yaw)] in the plan. This is a coordinate convention, not a visible furniture landmark.'
        return result
    except (KeyError, IndexError, TypeError, ValueError, OverflowError):
        return result

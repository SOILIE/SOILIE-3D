"""Reject stale gap aggregates before combining or releasing saved evidence.

These checks never regenerate scenes or certify old numbers by changing a
version string. Reaggregation must use the saved per-object source evidence.
"""
from serverless.benchmark.box_support import METHOD
from serverless.benchmark.support_policy import POLICY, gap_eligible


def validate_gap_rows(rows):
    """Allow unavailable diagnostics; require policy provenance for measured gaps."""
    fields = ('supportGapCm', 'floorSupportGapCm', 'objectSupportGapCm')
    for row in rows:
        metrics = row['metrics']
        measured = (any(metrics.get(key) is not None for key in fields)
                    or any(metrics.get('supportCategoryCounts', {}).values()))
        if measured and metrics.get('supportGapPolicy') != POLICY:
            identity = row.get('sceneId') or row.get('scene', {}).get('id', '<unknown>')
            raise ValueError('Stale support gap policy for '+identity+
                             '; reaggregate from saved per-object source scenes and support samples (no regeneration)')


def validate_gap_evidence(rows, supports, boxes=None, box_summary=None):
    validate_gap_rows(rows)
    if any(room.get('objects') for room in supports.get('rooms', [])):
        if supports.get('supportGapPolicy') != POLICY:
            raise ValueError('Stale support evidence policy; reexport from saved per-object source scenes and support samples')
        if any(not gap_eligible(obj) for room in supports['rooms'] for obj in room['objects']):
            raise ValueError('Mounted target in support evidence; reexport using the current gap policy')
    # Box diagnostics are optional. Their absence must not block publications
    # that report only sampled mesh support; present diagnostics must be current.
    if boxes is not None:
        if (boxes.get('method') != METHOD
                or any(row.get('method') != METHOD for row in boxes['rooms'])
                or (box_summary is not None and box_summary.get('method') != METHOD)):
            raise ValueError('Stale box gap policy; reaggregate saved per-object distances with original native source scenes')

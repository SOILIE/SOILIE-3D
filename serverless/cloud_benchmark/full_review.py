"""Frozen, counterbalanced full rerun and descriptive four-bucket reporting.

Two independent judgments per pair/dimension see opposite sides. These are
paired measurements, not 4,800 independent room samples. Earlier answers may
be retained only after an exact delivered-input audit. No disagreement is
discarded, and no acceptance target is imposed.
"""
import argparse
from collections import Counter, defaultdict
from copy import deepcopy
import json
from pathlib import Path

from serverless.benchmark.functional_evidence import (metric_size_evidence, reference_catalog,
    spatial_facts, task_evidence)
from serverless.benchmark.geometry import room_geometry
from serverless.benchmark.review_annotations import (LEGACY_PRESENTATION_VERSION, ORDERED_REVIEW_VIEWS,
    PRESENTATION_VERSION, PREVIOUS_PRESENTATION_VERSION, DARK_PRESENTATION_VERSION)
from modules.neutral_background import BACKGROUND_HEX
from serverless.benchmark.stimuli import diagram
from serverless.cloud_benchmark.staged_pilot import (MODEL, EFFORT, SCHEMA, STRATA, SYSTEM,
    read, write_new, digest, load_frozen, delivery_prompt, validate_answer, validate_receipt)
from serverless.study import structured_rubric as v2
from serverless.study import functional_rubric_v3 as rubric
from serverless.study import functional_rubric_v4 as inventory_rubric
from serverless.study import functional_rubric_v5 as heading_rubric
from serverless.study import functional_rubric_v6 as modeled_front_rubric
from serverless.study import functional_rubric_v7 as five_dimension_rubric
from serverless.study import functional_rubric_v8 as metric_rubric
from serverless.study import functional_rubric_v9 as current_rubric

from serverless.cloud_benchmark.review_provider import (
    apply_review_config, select_review_config, validate_review_config, execution_artifact_audit,
    validate_execution_artifacts,
)

SEED = 'functional-use-v3-full-counterbalanced'
SUPPORTED_RUBRICS = (rubric.VERSION, inventory_rubric.VERSION, heading_rubric.VERSION,
                     modeled_front_rubric.VERSION, five_dimension_rubric.VERSION, metric_rubric.VERSION, current_rubric.VERSION)


def validate_review_floor(scene):
    """Require the complete native floor before an Infinigen room can enter a new packet."""
    if scene.get('model') in ('infinigen', 'infinigen_controlled'):
        room = scene['room']
        # The earlier coplanar export could lose a sloped triangle underneath
        # the furniture while still producing a valid, drawable polygon.
        if room.get('boundaryExtractionVersion') != 2:
            raise ValueError(f"Review scene {scene['id']} needs the all-triangle native floor export")
        room_geometry(room)


def make_assignments(cases):
    rows = []
    for dimension, profile in enumerate(rubric.PROFILES):
        for stratum in STRATA:
            group = sorted((c for c in cases if (c['baseline'], c['roomType']) == stratum),
                           key=lambda c: digest([SEED, profile, c['pairId']]))
            for index, case in enumerate(group):
                pair = []
                for stream in (0, 1):
                    reviewer = f'reviewer-{dimension*2+stream+1:02}'
                    swap = (index + stream) % 2
                    # Slot IDs are part of the original randomization. Revised
                    # presentations have a separate protocol hash and vault.
                    row = {'assignmentId': digest([rubric.VERSION, reviewer, case['pairId']])[:24],
                           'reviewerId': reviewer, 'profile': profile, 'pairId': case['pairId'],
                           'baseline': case['baseline'], 'roomType': case['roomType'], 'title': case['title'],
                           'leftCondition': case['baseline'] if swap else 'soilie',
                           'rightCondition': 'soilie' if swap else case['baseline'],
                           'leftSource': case['comparisonImage'] if swap else case['relationImage'],
                           'rightSource': case['relationImage'] if swap else case['comparisonImage'],
                           'repeatOf': None, 'presentation': stream + 1}
                    pair.append(row)
                pair[0]['pairedWith'], pair[1]['pairedWith'] = pair[1]['assignmentId'], pair[0]['assignmentId']
                rows.extend(pair)
    # Mix dimensions and presentations; every task is still an isolated process.
    return sorted(rows, key=lambda r: digest([SEED, 'delivery-order', r['assignmentId']]))


def metric_scale_evidence(scenes, metric_scales):
    """Validate pixel-scene scale bindings and return their frozen protocol map.

    Input is a mapping from pixel scene ID to the four metadata fields recorded
    by the scale audit. Metric scenes are implicit at 1 metre per scene unit.
    """
    import math
    required = {'sceneSha256', 'metresPerPixel', 'sourceRoomId', 'metadataSha256'}
    by_id = {}
    for scene in scenes:
        identity = scene.get('id')
        if not isinstance(identity, str) or not identity or identity in by_id:
            raise ValueError('Source scene IDs must be unique nonempty strings')
        by_id[identity] = scene
    pixel_ids = {identity for identity, scene in by_id.items() if scene.get('units') == 'px'}
    unsupported = {identity for identity, scene in by_id.items() if scene.get('units') not in ('px', 'm')}
    if unsupported:
        raise ValueError('Metric size evidence requires source scenes in m or px')
    if metric_scales is None and not pixel_ids:
        return {}
    if not isinstance(metric_scales, dict):
        raise ValueError('A metric-scales JSON mapping is required for v8 pixel scenes')
    if set(metric_scales) != pixel_ids:
        missing, extra = sorted(pixel_ids - set(metric_scales)), sorted(set(metric_scales) - pixel_ids)
        raise ValueError(f'Metric scale mapping must exactly cover pixel scenes (missing={missing[:3]}, extra={extra[:3]})')
    result = {}
    for identity in sorted(pixel_ids):
        scene, binding = by_id[identity], metric_scales[identity]
        if not isinstance(binding, dict) or set(binding) != required:
            raise ValueError(f'Metric scale binding for {identity} has incorrect fields')
        scale = binding['metresPerPixel']
        if isinstance(scale, bool) or not isinstance(scale, (int, float)) or not math.isfinite(scale) or scale <= 0:
            raise ValueError(f'Metric scale binding for {identity} needs a positive finite metresPerPixel')
        if binding['sceneSha256'] != digest(scene):
            raise ValueError(f'Metric scale binding scene hash differs for {identity}')
        source_room_id = scene.get('provenance', {}).get('sourceRoomId')
        if (not isinstance(binding['sourceRoomId'], str) or not binding['sourceRoomId']
                or (source_room_id is not None and binding['sourceRoomId'] != source_room_id)):
            raise ValueError(f'Metric scale source room differs for {identity}')
        if any(not isinstance(binding[field], str) or len(binding[field]) != 64
               or any(char not in '0123456789abcdef' for char in binding[field].lower())
               for field in ('sceneSha256', 'metadataSha256')):
            raise ValueError(f'Metric scale binding hashes are invalid for {identity}')
        result[identity] = {**binding, 'metresPerPixel': float(scale)}
    return result


def prepare(source, output, catalog=None, expected_counts=None, review_config=None, rubric_version=None,
            metric_scales=None, dark_background=False):
    # Catalog-specific historical instructions remain explicitly reproducible.
    # New standard-catalog packages use uniform modeled fronts.
    if rubric_version is None:
        rubric_version = current_rubric.VERSION if catalog is None else inventory_rubric.VERSION
    if rubric_version not in SUPPORTED_RUBRICS:
        raise ValueError('Unknown full-review rubric')
    if (rubric_version == inventory_rubric.VERSION) != (catalog is not None):
        raise ValueError('The inventory review requires its audited expanded catalog')
    metric_v8 = rubric_version in (metric_rubric.VERSION, current_rubric.VERSION)
    if rubric_version == current_rubric.VERSION:
        dark_background = True
    if metric_v8 and catalog is not None:
        raise ValueError('The metric-size review does not use a reference catalog')
    if not metric_v8 and metric_scales is not None:
        raise ValueError('Metric scale evidence requires a metric-size review')
    modeled_fronts = rubric_version in (modeled_front_rubric.VERSION, five_dimension_rubric.VERSION, metric_rubric.VERSION, current_rubric.VERSION)
    opposite_obliques = modeled_fronts or rubric_version == heading_rubric.VERSION
    instructions = {heading_rubric.VERSION: heading_rubric,
                    modeled_front_rubric.VERSION: modeled_front_rubric,
                    five_dimension_rubric.VERSION: five_dimension_rubric,
                    metric_rubric.VERSION: metric_rubric,
                    current_rubric.VERSION: current_rubric}.get(rubric_version, rubric)
    if dark_background and not modeled_fronts:
        raise ValueError("Charcoal presentation requires the modeled-front rubric")
    if modeled_fronts:
        annotations = DARK_PRESENTATION_VERSION if dark_background else PRESENTATION_VERSION
    elif opposite_obliques:
        annotations = PREVIOUS_PRESENTATION_VERSION
    else:
        annotations = LEGACY_PRESENTATION_VERSION
    if review_config is not None:
        validate_review_config(review_config)
    source, output = Path(source).resolve(), Path(output).resolve()
    if output.exists():
        raise ValueError('A full campaign must use a new immutable directory')
    if not read(source / 'preflight.json')['passed']:
        raise ValueError('Source preflight failed')
    cases, provenance, source_hashes = [], {}, {}
    for name in ('set-a', 'set-b'):
        path = source / name / 'protocol.json'
        protocol = read(path)
        source_hashes[name] = digest(path.read_bytes())
        evidence = {row['caseId']: row for row in protocol['stimulusEvidence']}
        for case in protocol['cases']:
            case = {**case, 'pairId': name + ':' + case['id'], 'baseline': case['comparisonCondition'],
                    'roomType': case['balanceStratum']}
            case.pop('profileImages', None)
            cases.append(case)
            provenance[case['pairId']] = evidence[case['id']]
    expected_counts = {s:120 for s in STRATA} if expected_counts is None else expected_counts
    if set(expected_counts) != set(STRATA) or any(n <= 0 for n in expected_counts.values()):
        raise ValueError('Positive predetermined counts required in all four strata')
    if Counter((c['baseline'], c['roomType']) for c in cases) != Counter(expected_counts):
        raise ValueError('Pair counts differ from the audited cohort')
    scene_file = source / 'source-scenes.json'
    scene_rows = read(scene_file)['scenes']
    selected_scenes = {row[role + 'Scene'] for row in provenance.values() for role in ('soilie', 'baseline')}
    for scene in scene_rows:
        if scene['id'] in selected_scenes:
            validate_review_floor(scene)
    metric_bindings = metric_scale_evidence(scene_rows, metric_scales) if metric_v8 else None
    scenes = {s['id']: s for s in scene_rows}
    source_hashes['source-scenes.json'] = digest(scene_file.read_bytes())
    images, evidence_cache, scene_provenance = {}, {}, {}
    for case in cases:
        for role, field in (('soilie','relationImage'), ('baseline','comparisonImage')):
            expected = provenance[case['pairId']]
            scene = scenes[expected[role + 'Scene']]
            if digest(scene) != expected[role + 'Digest']:
                raise ValueError('Original geometry changed')
            raw = diagram(scene, numbered=True, clear_fronts=True, annotation_version=annotations).encode()
            url = '/benchmarks/stimuli/' + digest(raw)[:24] + '.svg'
            if url not in images:
                file = 'source-images/' + Path(url).name
                path = output / file
                path.parent.mkdir(parents=True, exist_ok=True)
                with path.open('xb') as stream:
                    stream.write(raw)
                images[url] = {'file': file, 'sha256': digest(raw)}
            cache_key = (url, scene['id']) if metric_v8 else url
            if cache_key not in evidence_cache:
                facts = spatial_facts(scene, annotation_version=annotations)
                evidence_cache[cache_key] = {
                    p: (metric_size_evidence(scene, metric_bindings.get(scene['id']) if scene['units'] == 'px' else None,
                                             annotation_version=annotations)
                        if metric_v8 and p == 'proportions' else
                        task_evidence(scene, p, facts, catalog, annotation_version=annotations))
                    for p in rubric.PROFILES}
            case[field] = url
            scene_provenance[case['pairId'] + ':' + role] = {
                'sceneId': scene['id'], 'sceneSha256': digest(scene), 'image': url}
    rows, reviewers = make_assignments(cases), []
    system = SYSTEM.replace('attached image only', 'attached image and supplied neutral case evidence only')
    for index, profile in enumerate(p for p in rubric.PROFILES for _ in range(2)):
        exact = instructions.prompt(profile)
        dimension_version = instructions.version(profile) if instructions in (metric_rubric,current_rubric) else instructions.VERSION
        if catalog is not None:
            exact = inventory_rubric.prompt(profile)
            dimension_version = inventory_rubric.version(profile)
        reviewers.append({'reviewerId': f'reviewer-{index+1:02}', 'profile': profile,
            'rubricVersion': dimension_version, 'reviewPrompt': exact, 'promptHash': digest(exact.encode()),
            'systemPrompt': system, 'systemPromptHash': digest(system.encode()), 'model': MODEL, 'reasoningEffort': EFFORT,
            'reportedModel': 'GPT-5.6 Sol', 'reportedReasoningEffort': 'Extra High',
            'collectionStatus': 'collect_missing_with_exact_input_retention', 'checklistInstructions': instructions.CHECKLIST,
            'responseSchema': v2.schema(SCHEMA), 'stimulusVersion': instructions.STIMULUS_VERSION,
            'evidenceInstruction': instructions.EVIDENCE_INSTRUCTION})
    # Historical calibration exposure is recorded, never secretly removed from
    # the fixed sample or passed off as a fresh held-out test.
    development = set(read(source / 'preflight.json').get('developmentPairIds', []))
    for directory in source.parent.glob('review-functional-use-pilot-v*'):
        if (directory / 'protocol.json').exists():
            prior = load_frozen(directory)
            development.update(prior['selectedPairs'])
            development.update(prior['excludedCalibrationPairs'])
    manifest = {'schemaVersion': 3, 'stage': 'full_counterbalanced', 'rubricVersion': rubric_version,
        'stimulusVersion': instructions.STIMULUS_VERSION, 'seed': SEED, 'sourceRoot': str(source),
        'sourceProtocolHashes': source_hashes, 'sceneProvenance': scene_provenance,
        'fullPairIds': sorted(c['pairId'] for c in cases), 'fullPairSetSha256': digest(sorted(c['pairId'] for c in cases)),
        'developmentPairIds': sorted(development), 'reviewers': reviewers, 'assignments': rows,
        'sourceImages': images, 'model': MODEL, 'reasoningEffort': EFFORT, 'outputSchema': v2.schema(SCHEMA),
        'evidenceInstruction': instructions.EVIDENCE_INSTRUCTION, 'expectedMainJudgements': len(rows), 'expectedControls': 0,
        'expectedPairedComparisons': len(rows)//2, 'fullCampaignAuthorized': True, 'releaseEligible': False,
        'retainedRoomFunctionSha256': digest([]),
        'aggregation': {'unit': 'room pair within dimension', 'buckets': ['model_a','model_b','tie','disagreement'],
            'model_a': 'soilie', 'model_b': 'the named baseline',
            'rule': 'A/A or A/tie -> A; B/B or B/tie -> B; tie/tie -> tie; A/B -> disagreement.',
            'reportSubtypes': ['win_win','win_tie'],
            'interpretation': 'Directional support, not calibrated confidence or accuracy. Preserve exact agreement and disagreements; neither ties nor reversals are discarded.'}}
    if opposite_obliques:
        manifest['annotationVersion'] = annotations
        if dark_background:
            manifest['background'] = {'sRGB': BACKGROUND_HEX, 'appliedTo': 'all model panels', 'geometryChanged': False}
        manifest['views'] = [{'id': key, 'label': label} for key, label in ORDERED_REVIEW_VIEWS]
        manifest['obliqueCamera'] = {'elevationDegrees': 30, 'azimuthSeparationDegrees': 180,
                                    'scale': 'shared within room'}
    if metric_v8:
        manifest['metricScaleEvidence'] = metric_bindings
        manifest['metricScaleEvidenceSha256'] = digest(metric_bindings)
    else:
        frozen_catalog = reference_catalog() if catalog is None else catalog
        manifest['referenceCatalog'] = frozen_catalog
        manifest['referenceCatalogSha256'] = digest(frozen_catalog)
    apply_review_config(manifest, review_config)
    for row in rows:
        side_evidence = {}
        for side in ('left', 'right'):
            if metric_v8:
                role = 'soilie' if row[side + 'Condition'] == 'soilie' else 'baseline'
                scene_id = scene_provenance[row['pairId'] + ':' + role]['sceneId']
                key = (row[side + 'Source'], scene_id)
            else:
                key = row[side + 'Source']
            side_evidence[side] = deepcopy(evidence_cache[key][row['profile']])
        row['evidence'] = side_evidence
        row['evidence']['requiredObservations'] = [{'side': side, 'objects': list(ids)}
            for side, ids in v2.checklist_keys(row['evidence'], row['profile'])]
        row['evidenceSha256'] = digest(row['evidence'])
        row['deliveryPromptHash'] = digest(delivery_prompt(manifest, row).encode())
    write_new(output / 'private/retained-room-function.json', [])
    write_new(output / 'protocol.json', manifest)
    write_new(output / 'protocol-sha256.json', {'sha256': digest(manifest)})
    return {'assignments': len(rows), 'pairs': len(cases), 'sourceImages': len(images), 'protocolSha256': digest(manifest)}


def bucket(first, second):
    if first not in ('model_a','model_b','tie') or second not in ('model_a','model_b','tie'):
        raise ValueError('Unknown physical-room preference')
    if first == second:
        return (first, 'same_tie' if first == 'tie' else 'win_win')
    if 'tie' in (first, second):
        return (second if first == 'tie' else first, 'win_tie')
    return ('disagreement', 'opposite_winner')


def results(root):
    root = Path(root)
    protocol = load_frozen(root)
    assignments = {r['assignmentId']: r for r in protocol['assignments']}
    reviewers = {r['reviewerId']: r for r in protocol['reviewers']}
    packets = read(root / 'packets/index.json')
    answers, threads = {}, set()
    execution_audit = None
    for path in (root / 'responses').glob('*.json'):
        row = read(path)
        key = row['assignmentId']
        if key not in assignments or key in answers or any(row.get(k) != v for k,v in assignments[key].items()):
            raise ValueError('Unknown or altered response assignment')
        validate_answer({k: row[k] for k in protocol['outputSchema']['required']}, protocol['rubricVersion'], row['evidence'], row['profile'])
        validate_receipt(row['receipt'], protocol, reviewers[row['reviewerId']], packets[key], row)
        if execution_audit is None:
            execution_audit = execution_artifact_audit(root, protocol, packets)
        validate_execution_artifacts(root, protocol, row, reviewers[row['reviewerId']], packets[key],
                                     row['receipt'], {k: row[k] for k in protocol['outputSchema']['required']},
                                     audit=execution_audit)
        thread = row['receipt']['threadId']
        if thread in threads:
            raise ValueError('Judgment context was reused')
        threads.add(thread)
        answers[key] = row
    paired = []
    for key, row in answers.items():
        other = row['pairedWith']
        if key > other or other not in answers:
            continue
        def physical(r):
            return 'tie' if r['judgement'] == 'tie' else 'model_a' if r[r['judgement']+'Condition'] == 'soilie' else 'model_b'
        first, second = physical(row), physical(answers[other])
        category, subtype = bucket(first, second)
        paired.append({k: row[k] for k in ('pairId','profile','baseline','roomType')} | {
            'bucket': category, 'subtype': subtype, 'preferences': [first,second],
            'assignmentIds': [key,other], 'developmentPair': row['pairId'] in protocol['developmentPairIds']})
    def counts(rows):
        categories = Counter(r['bucket'] for r in rows)
        subtypes = Counter((r['bucket'],r['subtype']) for r in rows)
        return {'pairedComparisons': len(rows), 'buckets': {k: categories[k] for k in ('model_a','model_b','tie','disagreement')},
                'directionalSubtypes': {k:{t:subtypes[k,t] for t in ('win_win','win_tie')} for k in ('model_a','model_b')},
                'exactAgreements': sum(r['subtype'] in ('win_win','same_tie') for r in rows)}
    grouped = {}
    for row in paired:
        key = ':'.join(row[k] for k in ('profile','baseline','roomType'))
        grouped.setdefault(key, []).append(row)
    return {'rubricVersion': protocol['rubricVersion'], 'protocolSha256': digest(protocol), 'responses': len(answers),
        'expected': len(assignments), 'complete': len(answers)==len(assignments), 'releaseEligible': False,
        'remainingAssignmentIds': [k for k in assignments if k not in answers], 'overall': counts(paired),
        'byDimensionBaselineRoom': {k:counts(v) for k,v in grouped.items()},
        'nonDevelopmentPairs': counts([r for r in paired if not r['developmentPair']]), 'pairs': paired,
        'interpretation': protocol['aggregation']['interpretation']}


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--source', type=Path)
    parser.add_argument('--root', type=Path, required=True)
    parser.add_argument('--prepare', action='store_true')
    parser.add_argument('--dark-background', action='store_true', help='Use fixed charcoal in every panel of a new study')
    parser.add_argument('--catalog', type=Path, help='Explicit audited expanded catalog for a new inventory review')
    parser.add_argument('--metric-scales', type=Path,
                        help='For v8, JSON object keyed by pixel scene ID; each value has exactly sceneSha256, metresPerPixel, sourceRoomId, and metadataSha256')
    parser.add_argument('--rubric-version', choices=SUPPORTED_RUBRICS,
                        help='Select a frozen instruction set when reproducing a study')
    parser.add_argument("--provider", choices=("chatgpt", "codex-subagent"), help="Explicit provider for a new campaign only")
    parser.add_argument("--model", help="Requested family: GPT-6 Astra or GPT-6.2 Astra (backend alias is not inferred)")
    parser.add_argument("--effort", help="Explicit reasoning effort for a new campaign only")
    args = parser.parse_args()
    config = select_review_config(args.provider, args.model, args.effort)
    if (config is not None or args.dark_background) and not args.prepare:
        parser.error("Model selection is allowed only while preparing a new campaign")
    print(json.dumps(prepare(args.source, args.root, catalog=read(args.catalog) if args.catalog else None,
                             review_config=config, rubric_version=args.rubric_version,
                             metric_scales=read(args.metric_scales) if args.metric_scales else None,
                             dark_background=args.dark_background)
                     if args.prepare else results(args.root)))

"""Verify a linked final cohort without keeping the raw room corpus on disk.

The original artifacts stay at their frozen archive locations. Each is read once,
hash checked, validated and reduced to measurements plus an exact archive reference.
The complete manifest is written last; a failed run retains its partial evidence.
This module never invokes a generator, uploads data or publishes a review.
"""
from __future__ import annotations

import argparse
from collections import Counter, defaultdict, deque
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from datetime import UTC, datetime
import hashlib
from importlib import metadata
import json
import math
import os
from pathlib import Path
import re
import statistics
import sys
import time

from serverless.benchmark.geometry import canonical_label, measure
from serverless.cloud_benchmark import authoritative as a
from serverless.cloud_benchmark import evidence_store
from serverless.cloud_benchmark.evidence import validate_final


VERSION = 'bounded-cohort-export-v1'
MAX_WORKERS = 8
MAX_ARTIFACT_BYTES = 32 * 1024 * 1024
MAX_OUTPUT_BYTES = 256 * 1024 * 1024
CODE_FILES = ('serverless/cloud_benchmark/bounded_export.py',
              'serverless/cloud_benchmark/authoritative.py',
              'serverless/cloud_benchmark/evidence_store.py',
              'serverless/cloud_benchmark/evidence.py',
              'serverless/benchmark/geometry.py',
              'serverless/benchmark/support_policy.py',
              'serverless/benchmark/reobserve_contacts.py',
              'serverless/common/object_counts.py')


def native_recorded_path(value, *, windows):
    """Resolve a recorded WSL drive path without changing its immutable record."""
    text = os.fspath(value)
    match = re.fullmatch(r'/mnt/([a-zA-Z])(?:/(.*))?', text) if windows else None
    return match[1].upper() + ':/' + (match[2] or '') if match else text


def recorded_path(value='.', *parts):
    return Path(native_recorded_path(value, windows=os.name == 'nt'), *parts)


@contextmanager
def recorded_path_resolution():
    """Reuse the original validators on a Windows host after WSL retirement.

    The old validators construct Path objects from retained /mnt/c/... strings.
    Scope their path constructors to this read-only export process; all original
    checksums, source-bridge checks, allocations and ledger checks still run.
    No frozen document is rewritten, and no runtime qualification is inferred.
    The scope begins before worker threads and ends after they have joined.
    """
    if os.name != 'nt':
        yield
        return
    from serverless.cloud_benchmark import continuation, repair_continuation
    modules = (a, continuation, repair_continuation)
    original = {module: module.Path for module in modules}
    original_alternates = os.environ.get('GIT_ALTERNATE_OBJECT_DIRECTORIES')
    # Retained clones borrow these same objects through an old /mnt/c/... entry.
    # Supplying its native location keeps the original Git diff checks working
    # without editing those archived clones or replacing their source history.
    objects = Path(__file__).resolve().parents[2] / '.git' / 'objects'
    try:
        for module in modules:
            module.Path = recorded_path
        if objects.is_dir():
            os.environ['GIT_ALTERNATE_OBJECT_DIRECTORIES'] = os.pathsep.join(
                value for value in (original_alternates, str(objects)) if value)
        yield
    finally:
        for module, constructor in original.items():
            module.Path = constructor
        if original_alternates is None:
            os.environ.pop('GIT_ALTERNATE_OBJECT_DIRECTORIES', None)
        else:
            os.environ['GIT_ALTERNATE_OBJECT_DIRECTORIES'] = original_alternates


def packed(value):
    return json.dumps(value, sort_keys=True, separators=(',', ':'), allow_nan=False).encode('utf-8')


def linked_sources(root):
    """Follow only verified frozen links, retaining each distinct runtime segment."""
    root = Path(root).resolve()
    latest = a.load_plan(root, verify_runtime=False)
    if latest.get('phase') != 'authoritative':
        raise ValueError('Only an authoritative cohort can be finalized')
    if latest.get('kind') == 'lambda-repair-continuation-v1':
        original_root = recorded_path(latest['parent']['root'])
        original = a.load_plan(original_root, verify_runtime=False)
        local_root = recorded_path(original['parent']['root'])
        local = a.load_plan(local_root, verify_runtime=False)
        sources = [('local', local_root, local, 'local'),
                   ('lambda-original', original_root, original, 'lambda'),
                   ('lambda-repaired', root, latest, 'lambda')]
        expected = local['requests'] + original['requests']
    elif latest.get('kind') == 'lambda-continuation-v1':
        local_root = recorded_path(latest['parent']['root'])
        local = a.load_plan(local_root, verify_runtime=False)
        sources = [('local', local_root, local, 'local'), ('lambda-original', root, latest, 'lambda')]
        expected = local['requests'] + latest['requests']
    elif a.plan_platforms(latest) == ('local',):
        sources = [('local', root, latest, 'local')]
        expected = latest['requests']
    else:
        raise ValueError('Use the final local or linked continuation plan')
    return sources, expected


def inventory(sources, expected):
    """Check identity/coverage before reading any artifact or creating an export."""
    tasks = {(task['platform'], task['id']): task for task in expected}
    if len(tasks) != len(expected):
        raise ValueError('Duplicate frozen request identity')
    seeds = [task['request']['seed'] for task in expected]
    if len(set(seeds)) != len(seeds):
        raise ValueError('Frozen cohorts have overlapping seeds')
    jobs, successes, attempts = [], set(), set()
    for segment, root, plan, platform in sources:
        own_tasks = {task['id']: task for task in plan['requests'] if task['platform'] == platform}
        if len(own_tasks) != len(plan['requests']):
            raise ValueError('Unexpected platform or duplicate request in source segment')
        rows = a.attempt_rows(root, plan, platform)
        for row in rows:
            task = own_tasks.get(row.get('requestId'))
            key = (platform, row.get('requestId'))
            if (task is None or key not in tasks or row.get('request') != task['request']
                    or task != tasks[key] or row.get('planSha256', plan['planSha256']) != plan['planSha256']):
                raise ValueError('Attempt does not match its frozen source request')
            identity = (plan['planSha256'], row['requestId'], row.get('attempt'))
            if identity in attempts:
                raise ValueError('Duplicate attempt identity')
            attempts.add(identity)
            if row.get('status') not in ('complete', 'failed'):
                raise ValueError('An uncertain attempt must be reconciled before export')
            if row['status'] == 'complete':
                if key in successes:
                    raise ValueError('A request has more than one successful runtime segment')
                if not row.get('artifact') or not row.get('sha256'):
                    raise ValueError('A completed request lacks its original artifact')
                successes.add(key)
            jobs.append((segment, Path(root), plan, platform, task, row))
    if successes != set(tasks):
        raise ValueError('Every frozen request needs exactly one successful artifact')
    return jobs


class _LimitedBody:
    def __init__(self, body, limit):
        self.body, self.limit = body, limit

    def read(self):
        data = self.body.read(self.limit + 1)
        if len(data) > self.limit:
            raise ValueError('Archived artifact exceeds the configured memory bound')
        return data

    def close(self):
        self.body.close()


class _LimitedClient:
    def __init__(self, client, limit):
        self.client, self.limit = client, limit

    def get_object(self, **kwargs):
        response = self.client.get_object(**kwargs)
        body = response['Body']
        if response.get('ContentLength', 0) > self.limit:
            body.close()
            raise ValueError('Archived artifact exceeds the configured memory bound')
        return {**response, 'Body': _LimitedBody(body, self.limit)}


def artifact_reference(root, plan, row, limit):
    """Bind the saved receipt before downloading; never create a local raw cache."""
    if not row.get('artifact'):
        return None
    path = evidence_store._path(root, row)
    sidecar = path.with_name(path.name + '.remote.json')
    receipt = None
    if sidecar.exists():
        receipt = a.read(sidecar)['privateArtifact']
        config = evidence_store._configuration(plan)
        if (config is None or receipt.get('bucket') != config['bucket']
                or receipt.get('key') != evidence_store._private_key(plan, row)
                or receipt.get('sha256') != row.get('sha256')
                or type(receipt.get('bytes')) is not int or receipt['bytes'] <= 0):
            raise ValueError('Archive receipt differs from its frozen attempt')
        if receipt['bytes'] > limit:
            raise ValueError('Archived artifact exceeds the configured memory bound')
    if path.exists() and path.stat().st_size > limit:
        raise ValueError('Local artifact exceeds the configured memory bound')
    if not path.exists() and receipt is None:
        raise ValueError('Neither original artifact nor archive receipt exists')
    return {'artifact': row['artifact'], 'sha256': row['sha256'], 'archive': receipt,
            'readFrom': 'local' if path.exists() else 'verified-private-archive'}


def process_attempt(job, client, limit):
    segment, root, plan, platform, task, attempt = job
    reference = artifact_reference(root, plan, attempt, limit)
    # This checks the artifact hash and each retained invocation/log/receipt hash.
    # Passing the same client avoids constructing a fresh S3 session for every room.
    artifact = a.verify_attempt_evidence(root, attempt, plan, client=client)
    accounting = {'segment': segment, 'platform': platform, 'planSha256': plan['planSha256'],
                  'attempt': attempt, 'artifactReference': reference, 'evidenceVerified': True}
    if artifact is not None:
        a.validate_artifact(artifact, task, plan)
        if artifact['status'] != attempt['status']:
            raise ValueError('Artifact and ledger terminal states differ')
    if attempt['status'] != 'complete':
        return accounting, None
    if artifact is None:
        raise ValueError('A completed artifact could not be read')
    public = evidence_store.public_room(artifact, attempt, plan)
    quality_issue = None
    try:
        validate_final(artifact)
    except ValueError as error:
        # Preserve every room, including a failed quality check. It cannot pass
        # readiness, and it must not vanish from the cohort or its denominator.
        quality_issue = str(error)
    final = artifact['stages']['final']
    record = {'requestId': task['id'], 'platform': platform, 'segment': segment,
              'planSha256': plan['planSha256'], 'request': task['request'],
              'artifactReference': reference, 'implementation': artifact['implementation'],
              'sourceSceneId': artifact['id'], 'publicSceneId': public['scene']['id'],
              'finalSceneSha256': a.digest(final), 'publicSceneSha256': a.digest(public['scene']),
              'selectedObjects': artifact['selection'],
              'finalObjectLabels': [item['label'] for item in final['objects']],
              'selectedCategoryMultiset': sorted(canonical_label(label) for label in artifact['selection']),
              'finalCategoryMultiset': sorted(canonical_label(item['label']) for item in final['objects']),
              'finalObjectKinds': [item['kind'] for item in final['objects']],
              'generation': public['generation'],
              'timing': {key: artifact[key] for key in ('generationSeconds', 'wallSeconds', 'observationSeconds')},
              'metrics': measure(final), 'qualityPassed': quality_issue is None,
              'qualityIssue': quality_issue}
    # Materializing this one record also rejects nonfinite derived measurements.
    packed(record)
    return accounting, record


def bounded_map(function, items, workers):
    """Submit at most `workers` jobs, preserving deterministic source order."""
    items = iter(items)
    with ThreadPoolExecutor(max_workers=workers) as executor:
        pending = deque()
        for _ in range(workers):
            item = next(items, None)
            if item is not None:
                pending.append(executor.submit(function, item))
        while pending:
            result = pending.popleft().result()
            yield result
            item = next(items, None)
            if item is not None:
                pending.append(executor.submit(function, item))


def summary(values):
    ordered = sorted(values)
    return {'n': len(ordered), 'mean': statistics.fmean(ordered), 'median': statistics.median(ordered),
            'min': ordered[0], 'max': ordered[-1],
            'p95NearestRank': ordered[max(0, math.ceil(.95 * len(ordered)) - 1)]}


def input_files(sources):
    paths = set()
    for _, root, plan, platform in sources:
        paths.add(Path(root) / 'plan.json')
        if platform == 'local':
            paths.add(Path(root) / 'local-ledger.json')
        else:
            paths.add(recorded_path(plan['configuration']['budgetRoot']) / 'budget.json')
    return {str(path): {'sha256': a.file_digest(path), 'bytes': path.stat().st_size}
            for path in sorted(paths)}


def export(root, output, *, workers=4, max_artifact_bytes=MAX_ARTIFACT_BYTES,
           max_output_bytes=MAX_OUTPUT_BYTES):
    with recorded_path_resolution():
        return _export(root, output, workers=workers, max_artifact_bytes=max_artifact_bytes,
                       max_output_bytes=max_output_bytes)


def _export(root, output, *, workers, max_artifact_bytes, max_output_bytes):
    if type(workers) is not int or not 1 <= workers <= MAX_WORKERS:
        raise ValueError('Workers must be between 1 and 8')
    if min(max_artifact_bytes, max_output_bytes) <= 0:
        raise ValueError('Storage bounds must be positive')
    output = Path(output).resolve()
    if output.exists():
        raise ValueError('Use a new export directory; previous evidence is immutable')
    sources, expected = linked_sources(root)
    jobs = inventory(sources, expected)
    before = input_files(sources)
    repo = Path(__file__).resolve().parents[2]
    code_before = {name: a.file_digest(repo / name) for name in CODE_FILES}
    dependencies = {name: metadata.version(name) for name in ('boto3', 'botocore', 'numpy', 'shapely')}
    clients = {}
    for _, _, plan, _ in sources:
        config = plan['configuration']
        key = (config.get('profile'), config.get('region', 'ca-central-1'))
        if key not in clients:
            clients[key] = _LimitedClient(evidence_store._client(plan), max_artifact_bytes)
    output.mkdir(parents=True, exist_ok=False)
    started, clock_start = datetime.now(UTC).isoformat(), time.monotonic()
    counters, timings, quality_issues = Counter(), defaultdict(list), []
    byte_count = 0
    def write_line(handle, value):
        nonlocal byte_count
        raw = packed(value) + b'\n'
        if byte_count + len(raw) > max_output_bytes:
            raise ValueError('Compact export exceeds its configured disk bound')
        handle.write(raw)
        byte_count += len(raw)
    def process(job):
        config = job[2]['configuration']
        return process_attempt(job, clients[(config.get('profile'), config.get('region', 'ca-central-1'))],
                               max_artifact_bytes)
    try:
        with (output / 'attempts.partial.jsonl').open('xb') as attempts_file, \
                (output / 'rooms.partial.jsonl').open('xb') as rooms_file:
            for accounting, room in bounded_map(process, jobs, workers):
                write_line(attempts_file, accounting)
                counters['attempts'] += 1
                if room is None:
                    counters['failedAttemptsRetained'] += 1
                    continue
                write_line(rooms_file, room)
                counters['rooms'] += 1
                counters[room['segment'] + ':' + room['request']['roomType']] += 1
                if not room['qualityPassed']:
                    quality_issues.append({'requestId': room['requestId'], 'platform': room['platform'],
                                           'issue': room['qualityIssue']})
                # Separate runtime segments and room types; never report one mixed mean.
                for key, value in room['timing'].items():
                    timings[(room['segment'], room['request']['roomType'], key)].append(value)
                if counters['rooms'] % 100 == 0:
                    attempts_file.flush()
                    rooms_file.flush()
                    progress = {'complete': False, 'rooms': counters['rooms'], 'target': len(expected),
                                'attempts': counters['attempts'], 'qualityIssues': len(quality_issues),
                                'compactBytes': byte_count, 'elapsedSeconds': time.monotonic() - clock_start}
                    a.write_json(output / 'progress.json', progress)
                    print(json.dumps(progress), flush=True)
        if counters['rooms'] != len(expected) or input_files(sources) != before:
            raise ValueError('Source coverage or ledger bytes changed during export')
        if {name: a.file_digest(repo / name) for name in CODE_FILES} != code_before:
            raise ValueError('Measurement or validation code changed during export')
        (output / 'attempts.partial.jsonl').rename(output / 'attempts.jsonl')
        (output / 'rooms.partial.jsonl').rename(output / 'rooms.jsonl')
        files = {name: {'sha256': a.file_digest(output / name), 'bytes': (output / name).stat().st_size}
                 for name in ('attempts.jsonl', 'rooms.jsonl')}
        document = {'schemaVersion': 1, 'kind': VERSION, 'complete': True,
                    'qualityPassed': not quality_issues, 'qualityIssues': quality_issues,
                    'reviewApproved': False, 'startedAt': started, 'finishedAt': datetime.now(UTC).isoformat(),
                    'elapsedSeconds': time.monotonic() - clock_start, 'counts': dict(counters),
                    'inputFiles': before, 'files': files,
                    'sources': [{'segment': segment, 'platform': platform, 'root': str(source_root),
                                 'planSha256': plan['planSha256'], 'configuration': plan['configuration']}
                                for segment, source_root, plan, platform in sources],
                    'timingBySegmentAndRoom': [{'segment': segment, 'roomType': room, 'metric': metric,
                                              **summary(values)}
                                             for (segment, room, metric), values in sorted(timings.items())],
                    'timingPolicy': sources[-1][2]['timingPolicy'],
                    'storagePolicy': {'rawArtifactsPersisted': 0, 'maxInFlightArtifacts': workers,
                                      'maxArtifactBytes': max_artifact_bytes,
                                      'maxCompactOutputBytes': max_output_bytes, 'compactBytes': byte_count},
                    'codeSha256': code_before, 'dependencyVersions': dependencies,
                    'pythonVersion': sys.version,
                    'recordedPathResolution': ('WSL drive paths resolved on Windows; frozen records unchanged'
                                               if os.name == 'nt' else 'original filesystem paths'),
                    'interpretation': 'Complete cohort measurements with exact original archive references; '
                                      'runtime segments remain separate, and no room is excluded for quality.'}
        document['evidenceSha256'] = a.digest(document)
        if byte_count + len(packed(document)) > max_output_bytes:
            raise ValueError('Compact manifest exceeds the configured disk bound')
        a.write_json(output / 'manifest.json', document)
        a.write_json(output / 'progress.json', {'complete': True, 'rooms': counters['rooms'],
                                               'target': len(expected), 'qualityPassed': not quality_issues,
                                               'evidenceSha256': document['evidenceSha256']})
        return document
    except BaseException as error:
        a.write_json(output / 'failure.json', {'complete': False, 'at': datetime.now(UTC).isoformat(),
                                              'errorType': type(error).__name__, 'message': str(error),
                                              'counts': dict(counters), 'compactBytes': byte_count,
                                              'inputFiles': before})
        raise


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--root', type=Path, required=True, help='Final linked continuation directory')
    parser.add_argument('--output', type=Path, required=True, help='New compact export directory')
    parser.add_argument('--workers', type=int, default=4)
    parser.add_argument('--max-artifact-bytes', type=int, default=MAX_ARTIFACT_BYTES)
    parser.add_argument('--max-output-bytes', type=int, default=MAX_OUTPUT_BYTES)
    args = parser.parse_args()
    result = export(args.root, args.output, workers=args.workers,
                    max_artifact_bytes=args.max_artifact_bytes, max_output_bytes=args.max_output_bytes)
    print(json.dumps({key: result[key] for key in ('complete', 'qualityPassed', 'counts', 'evidenceSha256')}), flush=True)


if __name__ == '__main__':
    main()

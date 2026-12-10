"""Render the unique SOILIE members of the frozen review pairs, one room at a time."""
import argparse
from contextlib import contextmanager
from datetime import datetime, timezone
import itertools
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import time

from serverless.cloud_benchmark import render_publication as publication
from serverless.cloud_benchmark.research_storage import ENDPOINT, r2_client

ROOT = Path(__file__).resolve().parents[2]
STATE = ROOT / '.codex/publication-render-20261209'


def read(path):
    return json.loads(path.read_bytes())


def write(path, value):
    temporary = path.with_suffix('.tmp')
    temporary.write_text(json.dumps(value, sort_keys=True) + '\n', encoding='utf-8')
    temporary.replace(path)


@contextmanager
def controller_lock(state):
    # Children inherit this lock so a replacement controller cannot discard
    # their scratch directory if its parent terminal exits mid-render.
    import fcntl
    with (state / 'controller.lock').open('a+b') as handle:
        try:
            fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            raise RuntimeError('A publication render controller or its worker is already running') from None
        yield handle.fileno()


def status(state, selection, done, failures, phase, active=None):
    groups = {}
    for scene_id, row in selection.rooms.items():
        label = f"{row['platform']}/{row['roomType']}"
        group = groups.setdefault(label, {'done': 0, 'total': 0})
        group['total'] += 1
        group['done'] += int(scene_id in done)
    write(state / 'status.json', {
        'selectionSha256': selection.digest, 'rooms': len(selection.rooms),
        'pairs': sum(map(len, selection.pairs.values())), 'completed': sorted(done),
        'coveredPairs': sum(len(selection.pairs[sid]) for sid in done),
        'groups': groups, 'failed': failures, 'phase': phase, 'active': active,
        'updatedAt': datetime.now(timezone.utc).isoformat(),
    })


def runtime_key(row):
    return row['segment'] + ('/corrected' if row.get('correction') else '')


def interleaved_rooms(selection):
    """Exercise recorded platforms, corrections and room types throughout the run."""
    groups = {}
    for sid, row in sorted(selection.rooms.items()):
        groups.setdefault((runtime_key(row), row['roomType']), []).append(sid)
    return [sid for group in itertools.zip_longest(*groups.values()) for sid in group if sid]


def case_spec(room, native, correction):
    result = {'request': native['request'], 'selection': native['selection'], 'native': native}
    if correction is not None:
        replay = correction['result']
        result['correction'] = {'sha256': room['correction']['blobSha256'],
                                'rendererSha256': replay['rendererSha256']}
        # archivedStages describes the superseded room. corrected.stages was
        # produced after the authorized nearest-bed rule was applied.
        result['expectedStages'] = {stage: replay['corrected']['stages'][stage]
                                    for stage in ('beforeSeparation', 'afterSeparation', 'final')}
    return result


def remove_staging(folder, state, scene_id, selection_hash):
    """Remove a marked POSIX work directory. Runtime symlinks are only unlinked."""
    if (folder.is_symlink() or folder.resolve().parent != (state / 'staging').resolve()
            or folder.name != scene_id):
        raise ValueError('Unrecognized staging directory')
    if not folder.exists():
        return
    marker = folder / 'owner.json'
    if not any(folder.iterdir()):
        # The controller may have stopped between mkdir and writing its marker.
        folder.rmdir()
        return
    if (marker.is_symlink() or not marker.is_file()
            or read(marker) != {'sceneId': scene_id, 'selection': selection_hash}):
        raise ValueError('Unrecognized staging directory')
    shutil.rmtree(folder)


def cloud(operation):
    """Keep the one completed bundle available while a transient upload retries."""
    from botocore.exceptions import ClientError, ConnectionError, HTTPClientError
    for retry in itertools.count():
        try:
            return operation()
        except ClientError as exc:
            code = exc.response.get('ResponseMetadata', {}).get('HTTPStatusCode', 0)
            if code < 500 and code not in (408, 429):
                raise
        except (ConnectionError, HTTPClientError):
            pass
        time.sleep(min(60, 2 ** min(6, retry)))


def previously_published(client, selection):
    prefix = publication.PREFIX + 'render-verification/'
    lookup = {row['public']['roomId']: sid for sid, row in selection.rooms.items()}
    seen = set()
    for page in client.get_paginator('list_objects_v2').paginate(Bucket=publication.WORK, Prefix=prefix):
        for item in page.get('Contents', []):
            room_id = item['Key'][len(prefix):].partition('/')[0]
            if room_id in lookup:
                seen.add(lookup[room_id])
    return sorted(seen)


def run(state, config, threads):
    if os.name != 'posix' or state.resolve().parent != (ROOT / '.codex').resolve():
        raise ValueError('Use the Linux or WSL launcher with a state directory under .codex/')
    if not 1 <= threads <= 32:
        raise ValueError('Blender threads must be in the range 1–32')
    state.mkdir(parents=True, exist_ok=True)
    os.environ['SOILIE_R2_ENDPOINT'] = ENDPOINT
    with controller_lock(state) as lock:
        client = cloud(lambda: r2_client().client)
        selection = cloud(lambda: publication.load_selection(client))
        config = read(config)
        if set(runtime_key(row) for row in selection.rooms.values()) - set(config['runtimes']):
            raise ValueError('Runtime map does not cover every selected segment')
        stage_root = state / 'staging'
        stage_root.mkdir(exist_ok=True)
        if stage_root.is_symlink():
            raise ValueError('Staging root must be a private local directory')
        queue = interleaved_rooms(selection)
        pending = [p.name for p in stage_root.iterdir()]
        if len(pending) > 1 or any(sid not in selection.rooms for sid in pending):
            raise ValueError('Unexpected pending room in staging')
        first = list(dict.fromkeys(pending + cloud(lambda: previously_published(client, selection))))
        queue = first + [sid for sid in queue if sid not in first]
        done, failures = set(), {}
        consecutive_failures = 0
        for sid in queue:
            if not re.fullmatch(r'[a-z0-9_-]+', sid):
                raise ValueError('Unsafe scene ID')
            room = selection.rooms[sid]
            folder = stage_root / sid
            status(state, selection, done, failures, 'checking checkpoint', sid)
            existing = cloud(lambda: publication.completed_receipt(client, selection, sid, repair_catalog=True))
            if existing:
                remove_staging(folder, state, sid, selection.digest)
                done.add(sid)
                consecutive_failures = 0
                continue
            worker = folder / 'render'
            if not (worker / 'receipt.json').is_file():
                remove_staging(folder, state, sid, selection.digest)
                folder.mkdir()
                write(folder / 'owner.json', {'sceneId': sid, 'selection': selection.digest})
                native, correction = cloud(lambda: publication.load_source(client, room))
                write(folder / 'case.json', case_spec(room, native, correction))
                runtime = config['runtimes'][runtime_key(room)]
                cmd = [config['python'], '-B', '-m', 'serverless.benchmark.render_worker',
                       '--case', str(folder / 'case.json'), '--work', str(worker),
                       '--runtime', runtime['runtime'], '--receipt', runtime['receipt'],
                       '--receipt-sha256', runtime['receiptSha256'], '--preflight', runtime['preflight'],
                       '--preflight-sha256', runtime['preflightSha256'],
                       '--blender', config['blender'], '--blender-sha256', config['blenderSha256'],
                       '--threads', str(threads)]
                env = dict(os.environ, PYTHONHASHSEED='0', PYTHONDONTWRITEBYTECODE='1',
                           OMP_NUM_THREADS='1', OPENBLAS_NUM_THREADS='1', MKL_NUM_THREADS='1',
                           NUMEXPR_NUM_THREADS='1')
                env.pop('SOILIE_ROOM_REQUEST', None)
                status(state, selection, done, failures, 'rendering', sid)
                with (folder / 'worker.log').open('wb') as out:
                    result = subprocess.run(cmd, cwd=ROOT, env=env, pass_fds=(lock,),
                                            stdout=out, stderr=subprocess.STDOUT)
                if result.returncode:
                    # Keep only a short diagnostic. Invalid images cannot become a publication.
                    logs = []
                    for log in (worker / 'blender.log', folder / 'worker.log'):
                        if log.is_file():
                            with log.open('rb') as handle:
                                handle.seek(max(0, log.stat().st_size - 4096))
                                logs.append(handle.read().decode('utf8', errors='replace'))
                    failures[sid] = '\n'.join(logs)[-8192:]
                    remove_staging(folder, state, sid, selection.digest)
                    consecutive_failures += 1
                    if consecutive_failures >= 3:
                        status(state, selection, done, failures, 'requires attention')
                        raise RuntimeError('Three consecutive render failures. See the private status file.')
                    continue
            status(state, selection, done, failures, 'uploading and verifying', sid)
            receipt = read(worker / 'receipt.json')
            bundle = Path(receipt['output']).resolve()
            if bundle.parent != (worker / 'output').resolve():
                raise ValueError('Receipt names a directory outside this case')
            capture = read(worker / 'capture.json')
            cloud(lambda: publication.publish_room(client, selection, sid, bundle, capture, receipt))
            remove_staging(folder, state, sid, selection.digest)
            done.add(sid)
            consecutive_failures = 0
            status(state, selection, done, failures, 'verified', sid)
        status(state, selection, done, failures, 'requires attention' if failures else 'complete')
        return 1 if failures else 0


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--state', type=Path, default=STATE)
    parser.add_argument('--config', type=Path, default=STATE / 'runtimes.json')
    parser.add_argument('--threads', type=int, default=1)
    args = parser.parse_args()
    return run(args.state.resolve(), args.config, args.threads)


if __name__ == '__main__':
    sys.exit(main())

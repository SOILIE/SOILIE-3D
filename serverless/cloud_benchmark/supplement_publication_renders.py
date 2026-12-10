"""Bind corrected pairs to preserved renders and queue only their added room.

The original 385-room selection and its receipts remain immutable. The corrected
480 pairs reuse those exact scene renders and require one additional room. This
supervisor waits for the original campaign, inherits its lock into Blender, and
publishes a separate, fully verified linkage rather than rewriting old evidence.
"""
import argparse
from collections import Counter, defaultdict
from contextlib import contextmanager
import gzip
import json
import os
from pathlib import Path, PurePosixPath
import tempfile
import time

from serverless.cloud_benchmark import render_publication as publication
from serverless.cloud_benchmark import run_publication_renders as campaign
from serverless.cloud_benchmark.research_storage import ENDPOINT, r2_client

PROTOCOL = '97264c15393835e6cdedac5a9770c7f46b78ec7e8ef131351ffc41e6f19147e8'
SEALED = 'f22923725aac9f87a5cacddc7f492dc3645c4ea9cedd857f59634eb216a218c1'
SLOTS = '6625fc14ac0c53c3c3f2c5ea8b3f70b65b2d6f6361b508d85c44ad38d4f154ab'
SOURCE = '58208f08a9fabb2c89aba6e26673b06f74dbb46644ca75d65db90401bca16110'
EXTRA = 'soilie-local-common-targeted-0034'
ORIGINAL = campaign.STATE
STATE = campaign.ROOT / '.codex/publication-render-supplement-20261210'
PREFIX = publication.PREFIX + 'render-verification/supplements/' + PROTOCOL + '/'


def derive(original, all_rooms, slots, source):
    """Validate pair identities against canonical geometry, without any answers."""
    rooms = {row['sceneId']: row for row in all_rooms}
    scenes = {row['id']: row for row in source['scenes']}
    old_pairs = {row['pairId']: row for rows in original.pairs.values() for row in rows}
    if (len(rooms) != len(all_rooms) or len(scenes) != len(source['scenes'])
            or {row['oldPairId'] for row in slots} != set(old_pairs)
            or len(slots) != len(old_pairs)
            or len({row['newPairId'] for row in slots}) != len(slots)):
        raise ValueError('Corrected pair membership differs')
    grouped = defaultdict(list)
    used = set()
    for slot in slots:
        old = old_pairs[slot['oldPairId']]
        sid, bid = slot['soilieScene'], slot['baselineScene']
        a, b = scenes[sid], scenes[bid]
        row = rooms[sid]
        if (bid != old['baselineScene'] or a['model'] != 'soilie'
                or a['roomType'] != old['roomType'] or b['roomType'] != old['roomType']
                or b['model'] != old['baseline']
                or publication.scene_digest(a) != row['sceneSha256']
                or row['roomType'] != old['roomType']
                or slot['newPairId'] != slot['oldPairId'].split(':')[0] + ':'
                    + publication.sha(publication.encoded([a, b]))[:20]):
            raise ValueError('Corrected pair geometry or baseline differs')
        grouped[sid].append({**old, 'pairId': slot['newPairId'], 'soilieScene': sid,
                            'soilieDigest': row['sceneSha256'],
                            'baselineDigest': publication.scene_digest(b)})
        used.update((sid, bid))
    if used != set(scenes) or not set(original.rooms) <= set(grouped):
        raise ValueError('Corrected sources contain unselected scenes or remove original rooms')
    # Generation/native/timing provenance stays byte-for-byte the same. Only the
    # selected-pair annotation changes to describe the corrected pair set.
    selected = {sid: {**rooms[sid], 'selectedPairIds': sorted(x['pairId'] for x in grouped[sid])}
                for sid in sorted(grouped)}
    pairs = {sid: sorted(grouped[sid], key=lambda row: row['pairId']) for sid in sorted(grouped)}
    digest = publication.sha(publication.encoded({'rooms': selected, 'pairs': pairs}))
    return publication.Selection(original.manifest, selected, pairs, digest)


def load(client):
    original = publication.load_selection(client)
    sealed_raw = publication.get(client, publication.WORK, 'reviews/' + PROTOCOL + '/sealed.json')
    if publication.sha(sealed_raw) != SEALED:
        raise ValueError('Corrected sealed manifest changed')
    files = {row['path']: row for row in json.loads(sealed_raw)['files']}
    if files['protocol.json']['sha256'] != PROTOCOL:
        raise ValueError('Corrected protocol identity differs')
    def artifact(name, expected):
        row = files[name]
        if row['sha256'] != expected:
            raise ValueError('Corrected artifact identity differs')
        return json.loads(publication.pinned(client, {'bucket': publication.WORK,
            'key': 'reviews/' + PROTOCOL + '/artifacts/' + name,
            'bytes': row['bytes'], 'sha256': expected}))
    slots = artifact('source/pair-slots.json', SLOTS)
    source = artifact('source/source-scenes.json', SOURCE)
    raw_rooms = publication.pinned(client, original.manifest['indexes']['soilie/rooms.jsonl.gz'])
    all_rooms = [json.loads(line) for line in gzip.decompress(raw_rooms).splitlines()]
    current = derive(original, all_rooms, slots, source)
    strata = Counter((row['baseline'], row['roomType']) for rows in current.pairs.values() for row in rows)
    if (len(all_rooms) != 10000 or len(current.rooms) != 386 or len(slots) != 480
            or set(current.rooms) - set(original.rooms) != {EXTRA}
            or strata != {(b, r): 120 for b in ('layoutgpt', 'infinigen_controlled')
                          for r in ('bedroom', 'living_room')}):
        raise ValueError('Unexpected corrected publication scope')
    return original, current


def binding(original, current):
    rows = []
    for sid, pairs in current.pairs.items():
        room = current.rooms[sid]
        rows.append({'sceneId': sid, 'sceneSha256': room['sceneSha256'],
                     'group': room['platform'] + '/' + room['roomType'],
                     'pairIds': [row['pairId'] for row in pairs],
                     'receiptSelectionSha256': original.digest if sid in original.rooms else current.digest,
                     'receiptPrefix': publication.PREFIX + 'render-verification/' + room['public']['roomId'] + '/',
                     'renderFolder': str(PurePosixPath(room['public']['json']).parent) + '/render/'})
    return {'schemaVersion': 1, 'kind': 'corrected-publication-render-binding-v1',
            'protocolSha256': PROTOCOL, 'sealedManifestSha256': SEALED,
            'pairSlotsSha256': SLOTS, 'sourceScenesSha256': SOURCE,
            'originalSelectionSha256': original.digest, 'selectionSha256': current.digest,
            'rooms': rows, 'pairs': sum(len(row['pairIds']) for row in rows),
            'additionalRoomIds': sorted(set(current.rooms) - set(original.rooms)),
            'renderCompletionClaimed': False,
            'timingPolicy': 'Preserve generation, observation and archive evidence; visual backfill timing remains separate.'}


def publish_plan(client, original, current):
    data = publication.encoded({'rooms': current.rooms, 'pairs': current.pairs})
    publication.immutable(client, publication.WORK,
        publication.PREFIX + 'render-verification/selections/' + current.digest + '.json', data, 'application/json')
    record = publication.encoded(binding(original, current))
    publication.immutable(client, publication.WORK, PREFIX + 'binding.json', record, 'application/json')
    return {'bindingKey': PREFIX + 'binding.json', 'bindingSha256': publication.sha(record),
            'selectionSha256': current.digest, 'rooms': len(current.rooms),
            'pairs': sum(map(len, current.pairs.values())),
            'additionalRoomIds': sorted(set(current.rooms) - set(original.rooms))}


def inventory(client, selection):
    """Check immutable receipt identities cheaply before downloading all renders."""
    lookup = {row['public']['roomId']: sid for sid, row in selection.rooms.items()}
    result = {}
    prefix = publication.PREFIX + 'render-verification/'
    for page in client.get_paginator('list_objects_v2').paginate(Bucket=publication.WORK, Prefix=prefix):
        for item in page.get('Contents', []):
            room_id = item['Key'][len(prefix):].partition('/')[0]
            if room_id not in lookup:
                continue
            raw = publication.get(client, publication.WORK, item['Key'])
            receipt = json.loads(raw)
            if receipt.get('selectionSha256') != selection.digest:
                continue
            sid = lookup[room_id]
            if (not item['Key'].endswith('/' + publication.sha(raw) + '.json')
                    or receipt.get('sceneId') != sid
                    or receipt.get('sceneSha256') != selection.rooms[sid]['sceneSha256']):
                raise ValueError('Original render receipt identity differs')
            result[sid] = item['Key']
    return result


def publish_linkage(client, original, current):
    """Only final verified bytes may turn the initial plan into complete coverage."""
    rooms = []
    for sid, row in current.rooms.items():
        source = original if sid in original.rooms else current
        checked = publication.completed_receipt(client, source, sid, repair_catalog=True)
        if checked is None:
            raise ValueError('Corrected render coverage is incomplete: ' + sid)
        raw = publication.get(client, publication.WORK, checked['receiptKey'])
        receipt = json.loads(raw)
        # This is an explicit geometry-equivalence link, not an altered original
        # receipt: corrected baseline floors never change the SOILIE geometry.
        if receipt['sceneSha256'] != row['sceneSha256']:
            raise ValueError('Reused render geometry differs')
        rooms.append({'sceneId': sid, 'sceneSha256': row['sceneSha256'],
                      'pairIds': [pair['pairId'] for pair in current.pairs[sid]],
                      'receiptKey': checked['receiptKey'], 'receiptSha256': publication.sha(raw),
                      'receiptSelectionSha256': source.digest, 'renderFiles': checked['files']})
    record = publication.encoded({'schemaVersion': 1, 'kind': 'verified-corrected-publication-render-linkage-v1',
        'bindingSha256': publication.sha(publication.encoded(binding(original, current))),
        'protocolSha256': PROTOCOL, 'selectionSha256': current.digest,
        'verifiedRooms': len(rooms), 'verifiedPairs': sum(len(row['pairIds']) for row in rooms), 'rooms': rooms})
    publication.immutable(client, publication.WORK, PREFIX + 'verified-linkage.json', record, 'application/json')
    return {'linkageKey': PREFIX + 'verified-linkage.json', 'linkageSha256': publication.sha(record),
            'verifiedRooms': len(rooms), 'verifiedPairs': sum(len(row['pairIds']) for row in rooms)}


def notice(state, **value):
    # A Windows progress reader must never kill the durable Linux supervisor.
    for attempt in range(5):
        try:
            campaign.write(state / 'supervisor.json', value)
            return
        except PermissionError:
            time.sleep(.1 * (attempt + 1))
    print('Supplement progress display is locked; supervisor continues.', flush=True)


def save_binding(state, original, current):
    """Install the exact canonical R2 bytes, without exposing a partial binding."""
    raw = publication.encoded(binding(original, current))
    target = state / 'binding.json'
    if target.is_file():
        if target.read_bytes() != raw:
            raise ValueError('Local corrected binding changed')
        return
    with tempfile.NamedTemporaryFile(dir=state, prefix='.binding-', suffix='.pending', delete=False) as handle:
        pending = Path(handle.name)
        handle.write(raw)
    try:
        pending.replace(target)
    finally:
        pending.unlink(missing_ok=True)



@contextmanager
def supervisor_lock(state):
    import fcntl
    with (state / 'supervisor.lock').open('a+b') as handle:
        try:
            fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            raise RuntimeError('A supplemental supervisor is already running') from None
        yield


def supervise(state, config, threads, poll_seconds=30):
    if (os.name != 'posix' or state.resolve().parent != (campaign.ROOT / '.codex').resolve()
            or state.resolve() == ORIGINAL.resolve()):
        raise ValueError('Use Linux/WSL and a private state directly under .codex')
    if not 1 <= threads <= 32:
        raise ValueError('Blender threads must be in the range 1–32')
    state.mkdir(exist_ok=True)
    os.environ['SOILIE_R2_ENDPOINT'] = ENDPOINT
    with supervisor_lock(state):
        client = campaign.cloud(lambda: r2_client().client)
        original, current = campaign.cloud(lambda: load(client))
        plan = campaign.cloud(lambda: publish_plan(client, original, current))
        notice(state, phase='waiting for original campaign', pid=os.getpid(), **plan)
        save_binding(state, original, current)
        while True:
            # Never wait while holding the original lock, and never run Blender
            # beside the original controller or an orphaned inherited worker.
            try:
                with campaign.controller_lock(ORIGINAL) as original_lock:
                    ready = campaign.cloud(lambda: inventory(client, original))
                    if set(ready) == set(original.rooms):
                        notice(state, phase='rendering additional room', pid=os.getpid(), **plan)
                        result = campaign.run(state, config, threads,
                            selection_loader=lambda _: current, room_ids=[EXTRA], inherited_locks=(original_lock,))
                        if result:
                            raise RuntimeError('Additional room render failed; inspect supplemental status')
                        notice(state, phase='verifying corrected coverage', pid=os.getpid(), **plan)
                        final = campaign.cloud(lambda: publish_linkage(client, original, current))
                        notice(state, phase='complete', pid=os.getpid(), **plan, **final)
                        return 0
            except RuntimeError as exc:
                if str(exc) != 'A publication render controller or its worker is already running':
                    raise
            time.sleep(poll_seconds)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    action = parser.add_mutually_exclusive_group(required=True)
    action.add_argument('--publish-plan', action='store_true')
    action.add_argument('--run', action='store_true')
    parser.add_argument('--state', type=Path, default=STATE)
    parser.add_argument('--config', type=Path, default=ORIGINAL / 'runtimes.json')
    parser.add_argument('--threads', type=int, default=1)
    args = parser.parse_args()
    os.environ['SOILIE_R2_ENDPOINT'] = ENDPOINT
    if args.publish_plan:
        client = r2_client().client
        original, current = load(client)
        plan = publish_plan(client, original, current)
        args.state.mkdir(exist_ok=True)
        if not (args.state / 'supervisor.json').is_file():
            notice(args.state, phase='plan published; supervisor not started', **plan)
        save_binding(args.state, original, current)
        print(json.dumps(plan, sort_keys=True))
        return 0
    try:
        return supervise(args.state.resolve(), args.config.resolve(), args.threads)
    except Exception as exc:
        path = args.state / 'supervisor.json'
        if path.is_file():
            previous = json.loads(path.read_bytes())
            notice(args.state, **{**previous, 'phase': 'requires attention', 'errorType': type(exc).__name__})
        raise


if __name__ == '__main__':
    raise SystemExit(main())

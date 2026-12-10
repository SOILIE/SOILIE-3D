"""Watch the publication render campaign's local status without changing it."""
from __future__ import annotations

import argparse
import json
import os
import re
import shutil
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
DEFAULT_STATUS = ROOT / '.codex' / 'publication-render-20261209' / 'status.json'
GROUPS = ('local/bedroom', 'local/living_room', 'lambda/bedroom', 'lambda/living_room')


def bar(done, total, width=24):
    if not isinstance(done, int) or not isinstance(total, int) or total < 0 or not 0 <= done <= total:
        raise ValueError('Invalid progress counts')
    filled = round(width * done / total) if total else 0
    percent = 100 * done / total if total else 0
    return f"[{'#' * filled}{'-' * (width - filled)}] {done}/{total} ({percent:.1f}%)"


def render(status, columns=100):
    completed = status['completed']
    failed = status['failed']
    if not isinstance(completed, list) or len(set(completed)) != len(completed) or not isinstance(failed, dict):
        raise ValueError('Invalid completed or failed entries')
    width = max(5, min(24, columns - 42))
    rows = ['SOILIE publication renders',
            f"Distinct SOILIE rooms {bar(len(completed), status['rooms'], width)}",
            f"Review pairs covered  {bar(status['coveredPairs'], status['pairs'], width)}"]
    if status.get('pairConditions'):
        rows.append('Review pairs covered by comparison')
        for label, item in status['pairConditions'].items():
            rows.append(f"{label:<22} {bar(item['done'], item['total'], width)}")
    rows.append('Distinct SOILIE rooms by generation platform')
    for group in GROUPS:
        item = status['groups'][group]
        rows.append(f"{group:<19} {bar(item['done'], item['total'], width)}")
    rows.extend([f"Phase: {status['phase']}", f"Active: {status.get('active') or '-'}"])
    if 'sourceFrames' in status:
        frames, total = status['sourceFrames']
        rows.append(f"Source frames       {bar(frames, total, width)}")
    rows.extend([f"Failed: {len(failed)}", f"Phase updated: {status['updatedAt']}"])
    if 'reverifiedRooms' in status:
        rows.append(f"Reverified this run: {status['reverifiedRooms']} rooms")
    if 'supplementPhase' in status:
        rows.append(f"Supplement: {status['supplementPhase']}")
    if failed:
        rows.extend(f"  {name}: {reason}" for name, reason in sorted(failed.items()))
    return '\n'.join(row[:max(1, columns - 1)] for row in rows)


def read_status(path):
    # Release the Windows file handle before decoding or parsing so WSL can
    # replace the display snapshot while this refresh processes its contents.
    status = json.loads(path.read_bytes().decode('utf-8-sig'))
    for name in ('confirmed-receipts.json', 'archived-progress.json'):
        confirmed = path.parent / name
        if confirmed.is_file():
            status = confirmed_progress(status, json.loads(confirmed.read_bytes()))
    # Corrected pair coverage joins unique archived room IDs against the sealed
    # current membership, including the separately supervised additional room.
    from serverless.cloud_benchmark.publication_render_progress import corrected_progress
    status = corrected_progress(path, status)
    active = status.get('active')
    if status.get('phase') != 'rendering' or not re.fullmatch(r'[a-z0-9_-]+', active or ''):
        return status
    # Room progress advances only after R2 verifies every file. While Blender
    # is busy, show the numbered source frames already written for this room.
    folder = Path(status.get('stagingRoot', path.parent / 'staging')) / active
    try:
        case = json.loads((folder / 'case.json').read_bytes())
        stages = case.get('expectedStages') or case['native']['stages']
        # Count rendered instances, including any windows added after selection.
        expected = 4 * len(stages['final']['objects'])
        count = sum(bool(re.search(r'_\d{4}\.png$', p.name))
                    for p in (folder / 'render' / 'output').glob('[0-9]*/*.png'))
        if 0 <= count <= expected:
            status['sourceFrames'] = (count, expected)
    except (OSError, ValueError, KeyError):
        pass  # The controller can retire the work directory during a refresh.
    return status


def confirmed_progress(status, evidence):
    """Retain previously archived progress while a resumed run rechecks R2.

    This optional display evidence is never read by the render controller. Its
    room metadata comes from the pinned selection. Evidence retains immutable
    R2 receipt references or a previous verified controller display snapshot.
    """
    if evidence.get('selectionSha256') != status['selectionSha256']:
        return status
    if evidence.get('schemaVersion') != 1 or not isinstance(evidence.get('rooms'), dict):
        raise ValueError('Invalid confirmed render receipts')
    completed = set(status['completed'])
    result = dict(status, groups={k: dict(v) for k, v in status['groups'].items()},
                  reverifiedRooms=status.get('reverifiedRooms', len(completed)))
    for scene_id, row in evidence['rooms'].items():
        receipt = (bool(re.fullmatch(r'[0-9a-f]{64}', row.get('receiptSha256', '')))
                   and row.get('receiptKey', '').endswith('/' + row['receiptSha256'] + '.json'))
        archived = (evidence.get('displayOnly') is True
                    and bool(re.fullmatch(r'[0-9a-f]{64}', row.get('sourceSnapshotSha256', ''))))
        if (not re.fullmatch(r'[a-z0-9_-]+', scene_id)
                or row.get('group') not in GROUPS
                or type(row.get('pairCount')) is not int or row['pairCount'] < 1
                or not (receipt or archived)):
            raise ValueError('Invalid confirmed room evidence')
        if scene_id in completed:
            continue
        completed.add(scene_id)
        result['coveredPairs'] += row['pairCount']
        result['groups'][row['group']]['done'] += 1
    result['completed'] = sorted(completed)
    # Reuse all count checks before presenting independently retained progress.
    render(result)
    return result


def color_bars(message):
    lines = message.splitlines()
    for index, line in enumerate(lines):
        start, end = line.find('['), line.find(']')
        if start >= 0 and end > start:
            color = 36
            if line.startswith(('Review', 'LayoutGPT', 'Infinigen')):
                color = 35
            elif line.startswith('local/'):
                color = 32
            elif line.startswith('lambda/'):
                color = 34
            lines[index] = f'{line[:start]}\x1b[{color}m{line[start:end + 1]}\x1b[0m{line[end + 1:]}'
    return '\n'.join(lines)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--status', type=Path, default=DEFAULT_STATUS)
    parser.add_argument('--once', action='store_true')
    args = parser.parse_args(argv)
    if args.once or not sys.stdout.isatty():
        try:
            print(render(read_status(args.status), shutil.get_terminal_size((100, 24)).columns))
        except (OSError, ValueError, KeyError, TypeError) as exc:
            print(f'Cannot read render status: {exc}', file=sys.stderr)
            return 1
        return 0
    # An alternate screen prevents refreshes from filling terminal scrollback.
    # Restore the terminal on Ctrl+C or any unexpected exception.
    last = None
    try:
        sys.stdout.write('\x1b[?1049h\x1b[?25l')
        while True:
            try:
                last = render(read_status(args.status), shutil.get_terminal_size((100, 24)).columns)
                message = last if 'NO_COLOR' in os.environ else color_bars(last)
            except (OSError, ValueError, KeyError, TypeError) as exc:
                message = (last + '\n\n' if last else '') + f'Waiting for valid status: {exc}'
            lines = shutil.get_terminal_size((100, 24)).lines
            sys.stdout.write('\x1b[H\x1b[2J' + '\n'.join(message.splitlines()[:max(1, lines - 1)]))
            sys.stdout.flush()
            time.sleep(2)
    except KeyboardInterrupt:
        return 0
    finally:
        sys.stdout.write('\x1b[?25h\x1b[?1049l')
        sys.stdout.flush()


if __name__ == '__main__':
    raise SystemExit(main())

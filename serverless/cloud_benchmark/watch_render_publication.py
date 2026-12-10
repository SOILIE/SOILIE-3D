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
            f"Rooms   {bar(len(completed), status['rooms'], width)}",
            f"Pairs   {bar(status['coveredPairs'], status['pairs'], width)}"]
    for group in GROUPS:
        item = status['groups'][group]
        rows.append(f"{group:<19} {bar(item['done'], item['total'], width)}")
    rows.extend([f"Phase: {status['phase']}", f"Active: {status.get('active') or '-'}",
                 f"Failed: {len(failed)}", f"Updated: {status['updatedAt']}"])
    if 'sourceFrames' in status:
        frames, total = status['sourceFrames']
        rows.insert(9, f"Source frames       {bar(frames, total, width)}")
    if failed:
        rows.extend(f"  {name}: {reason}" for name, reason in sorted(failed.items()))
    return '\n'.join(row[:max(1, columns - 1)] for row in rows)


def read_status(path):
    with path.open(encoding='utf-8-sig') as stream:
        status = json.load(stream)
    active = status.get('active')
    if status.get('phase') != 'rendering' or not re.fullmatch(r'[a-z0-9_-]+', active or ''):
        return status
    # Room progress advances only after R2 verifies every file. While Blender
    # is busy, show the numbered source frames already written for this room.
    folder = path.parent / 'staging' / active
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


def color_bars(message):
    colors = (36, 35, 32, 32, 34, 34)
    lines = message.splitlines()
    for index, color in enumerate(colors, start=1):
        if index >= len(lines):
            break
        line = lines[index]
        start, end = line.find('['), line.find(']')
        if start >= 0 and end > start:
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

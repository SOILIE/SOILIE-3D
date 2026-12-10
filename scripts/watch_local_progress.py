"""Read-only local relay dashboards, usable without PowerShell on Linux.

The private-R2 campaign uses Watch-Reviews instead. These monitors read only
an existing progress.json; they never start workers, write results or use APIs.
"""
from __future__ import annotations

import argparse
from datetime import datetime, timezone
import json
from pathlib import Path
import shutil
import sys
import time

DIMENSIONS = {'relationships': 'Object relationships', 'orientation': 'Orientation',
              'access': 'Access and circulation', 'proportions': 'Size', 'room_function': 'Room function'}


def eta(seconds):
    if seconds is None:
        return 'estimating'
    minutes, seconds = divmod(max(0, int(seconds)), 60)
    hours, minutes = divmod(minutes, 60)
    return f'{hours}h {minutes:02d}m' if hours else f'{minutes}m {seconds:02d}s'


def bar(label, done, expected, width):
    done, expected = int(done or 0), int(expected or 0)
    fraction = max(0, min(1, done / max(1, expected)))
    length = max(8, width - 2)
    filled = int(fraction * length)
    return [f'{label}   {done:,}/{expected:,}  {100 * fraction:.1f}%',
            '[' + '#' * filled + '.' * (length - filled) + ']']


def frame(kind, state, width):
    title = 'AI REVIEW CAMPAIGN' if kind == 'reviews' else 'ROOM GENERATION'
    lines = [f'SOILIE-3D / {title}']
    if not state:
        return lines + ['Waiting for the local relay status...']
    lines += [str(state.get('state', 'unknown')).upper().replace('_', ' ')]
    lines += bar('OVERALL', state.get('completed'), state.get('expected'), width)
    lines += ['ETA ' + eta(state.get('etaSeconds'))]
    groups = state.get('dimensions', []) if kind == 'reviews' else state.get('groups', [])
    indexed = {group['key']: group for group in groups}
    for key in DIMENSIONS if kind == 'reviews' else indexed:
        group = indexed.get(key, {})
        label = DIMENSIONS[key] if kind == 'reviews' else key.upper()
        lines += bar(label, group.get('completed'), group.get('expected'), width)
        lines += [f"{group.get('active', 0)} active | ETA {eta(group.get('etaSeconds'))}"]
        if kind == 'rooms':
            rooms = group.get('rooms', {})
            lines += [f"Bedrooms {rooms.get('bedroom', 0)} | Living rooms {rooms.get('living_room', 0)}",
                      f"{group.get('failed', 0)} need attention | {group.get('delivered', 0)} files delivered | "
                      f"{group.get('retained', 0)} retained pairs"]
            if 'archived' in group:
                lines += [f"{group['archived']}/{group.get('expected', 0)} rooms archived"]
    if kind == 'rooms':
        lines += [f"OpenAI accounted: US${state.get('apiAccountedUsd', 0):.2f} / "
                  f"US${state.get('apiCapUsd', 0):.2f} cap"]
    updated = state.get('updatedAt')
    if updated:
        age = (datetime.now(timezone.utc) - datetime.fromisoformat(updated.replace('Z', '+00:00'))).total_seconds()
        if age > (30 if kind == 'reviews' else 90) and state.get('state') != 'complete':
            lines += ['Heartbeat stale; counts may be outdated.']
    if state.get('error') or state.get('warning'):
        lines += [str(state.get('error') or state.get('warning'))]
    return lines


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('kind', choices=('reviews', 'rooms'))
    parser.add_argument('--root', type=Path, help='Local relay folder containing progress.json')
    parser.add_argument('--once', action='store_true')
    parser.add_argument('--width', type=int, default=0)
    args = parser.parse_args(argv)
    if args.root is None:
        args.root = Path(__file__).resolve().parents[1] / '.codex/remote-inventory'
        if args.kind == 'reviews':
            args.root /= 'review-functional-use-v4-audited'
    if not 0 <= args.width <= 240:
        parser.error('--width must be between 0 and 240')
    interactive = sys.stdout.isatty() and not args.once
    state = None
    try:
        if interactive:
            sys.stdout.write('\x1b[?1049h\x1b[?25l')
        while True:
            warning = None
            try:
                # Collector snapshots are atomically replaced; read a fresh file
                # each iteration and retain the last complete frame on a race.
                candidate = json.loads((args.root / 'progress.json').read_bytes())
                if not isinstance(candidate, dict):
                    raise ValueError('Progress must be an object')
                state = candidate
            except (OSError, ValueError):
                if state:
                    warning = 'Status temporarily unreadable; retaining the last snapshot.'
            width = max(24, min(116, (args.width or shutil.get_terminal_size((96, 30)).columns) - 4))
            lines = frame(args.kind, state, width)
            if warning:
                lines += [warning]
            lines += ['Refresh 1s | Ctrl+C closes this monitor, not the workers.']
            if interactive:
                sys.stdout.write('\x1b[H' + '\x1b[K\n'.join(lines) + '\x1b[K\x1b[J')
            else:
                print('\n'.join(lines))
            sys.stdout.flush()
            if args.once or not interactive or (state and state.get('state') == 'complete'):
                return 0
            time.sleep(1)
    except KeyboardInterrupt:
        return 0
    finally:
        if interactive:
            sys.stdout.write('\x1b[0m\x1b[?25h\x1b[?1049l')
            sys.stdout.flush()


if __name__ == '__main__':
    raise SystemExit(main())

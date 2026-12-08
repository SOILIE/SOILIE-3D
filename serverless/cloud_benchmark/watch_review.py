"""Read-only private-R2 progress monitor; never dispatches or scores a review.

The separately pinned compact index is loaded once. Refreshes list marker keys,
not responses or a large protocol. Bars describe checkpoint marker coverage;
they are deliberately not a substitute for the final answer/provenance audit.
Q or Ctrl+C closes the interactive monitor and restores the normal terminal.
"""
from __future__ import annotations

import argparse
from collections import Counter, defaultdict
from dataclasses import dataclass, field
from datetime import datetime, timezone
import json
import os
import re
import shutil
import sys
import time

from serverless.cloud_benchmark.review_r2 import BUCKET, Vault, sha

PROFILES = ('relationships', 'orientation', 'access', 'proportions', 'room_function')
PROFILE_LABELS = dict(zip(PROFILES, ('Relationships', 'Orientation', 'Access / circulation', 'Relative size', 'Room function')))
STRATA = tuple((base, room) for base in ('layoutgpt', 'infinigen_controlled') for room in ('bedroom', 'living_room'))
STRATUM_LABELS = {('layoutgpt', 'bedroom'): 'LayoutGPT bedroom', ('layoutgpt', 'living_room'): 'LayoutGPT living',
                  ('infinigen_controlled', 'bedroom'): 'Infinigen bedroom', ('infinigen_controlled', 'living_room'): 'Infinigen living'}
ANSI = re.compile(r'\x1b\[[0-9;?]*[A-Za-z]')


class WatchIndex:
    """Small frozen routing-only metadata; held in RAM for the entire monitor."""
    def __init__(self, document, protocol_sha):
        if (set(document) != {'schemaVersion', 'kind', 'protocolSha256', 'pairCount', 'assignmentCount', 'assignments'}
                or type(document['schemaVersion']) is not int or document['schemaVersion'] != 1
                or document['kind'] != 'soilie-review-watch-index' or document['protocolSha256'] != protocol_sha
                or type(document['pairCount']) is not int or document['pairCount'] <= 0
                or type(document['assignmentCount']) is not int
                or document['assignmentCount'] != document['pairCount'] * 10
                or not isinstance(document['assignments'], list)
                or len(document['assignments']) != document['assignmentCount']):
            raise ValueError('Pinned watch index header differs from the frozen campaign')
        self.protocol_sha = protocol_sha
        self.rows = {}
        self.pairs = defaultdict(list)
        self.dimensions = defaultdict(set)
        self.strata = defaultdict(set)
        self.orientation_pairs = {}
        allowed = {'assignmentId', 'pairId', 'profile', 'baseline', 'roomType', 'pairedWith', 'presentation', 'reviewerId'}
        for row in document['assignments']:
            if (not isinstance(row, dict) or set(row) != allowed
                    or not isinstance(row['assignmentId'], str)
                    or not re.fullmatch(r'[A-Za-z0-9_-]{1,128}', row['assignmentId'])
                    or row['assignmentId'] in self.rows
                    or row['profile'] not in PROFILES or (row['baseline'], row['roomType']) not in STRATA
                    or type(row['presentation']) is not int or row['presentation'] not in (1, 2)
                    or not isinstance(row['pairId'], str) or not row['pairId']
                    or not isinstance(row['reviewerId'], str) or not row['reviewerId']):
                raise ValueError('Invalid or duplicate watch assignment')
            key = row['assignmentId']
            self.rows[key] = row
            self.pairs[row['pairId']].append(key)
            self.dimensions[row['profile']].add(key)
            self.strata[row['baseline'], row['roomType']].add(key)
        if len(self.pairs) != document['pairCount']:
            raise ValueError('Watch pair count differs')
        for pair, keys in self.pairs.items():
            rows = [self.rows[key] for key in keys]
            if (len(rows) != 10 or Counter((r['profile'], r['presentation']) for r in rows)
                    != Counter((profile, presentation) for profile in PROFILES for presentation in (1, 2))
                    or len({(r['baseline'], r['roomType']) for r in rows}) != 1):
                raise ValueError('Each watch pair requires five dimensions and two presentations')
            for row in rows:
                other = self.rows.get(row['pairedWith'])
                if (other is None or other['pairedWith'] != row['assignmentId'] or other['pairId'] != pair
                        or other['profile'] != row['profile'] or other['presentation'] == row['presentation']):
                    raise ValueError('Watch orientations are not reciprocal')
                if row['presentation'] == 1:
                    self.orientation_pairs[pair, row['profile']] = {row['assignmentId'], row['pairedWith']}


def load_index(vault, key, pinned_sha):
    if not key.startswith(vault.prefix) or '..' in key.split('/'):
        raise ValueError('Watch index escaped the frozen private review prefix')
    raw = vault.get(key)
    if sha(raw) != pinned_sha:
        raise ValueError('Watch index checksum differs from launcher pin')
    return WatchIndex(json.loads(raw), vault.prefix.split('/')[1])


@dataclass
class Snapshot:
    checkpoints: set = field(default_factory=set)
    reservations: set = field(default_factory=set)
    captures: set = field(default_factory=set)
    failures: set = field(default_factory=set)
    reserved_at: dict = field(default_factory=dict)
    unexpected: int = 0
    observed_at: datetime | None = None

    @property
    def pending(self):
        return self.reservations - self.checkpoints - self.failures

    @property
    def captures_waiting(self):
        return self.captures - self.checkpoints - self.failures


def read_snapshot(vault, index, now=None):
    """Publish an all-or-nothing snapshot after exactly three prefix scans."""
    result = Snapshot()
    paginator = vault.client.get_paginator('list_objects_v2')
    for category in ('agent-dispatches/', 'acquisitions/', 'checkpoints/'):
        for page in paginator.paginate(Bucket=BUCKET, Prefix=vault.prefix + category):
            for item in page.get('Contents', []):
                relative = item['Key'].removeprefix(vault.prefix + category)
                parts = relative.split('/')
                key = parts[0].removesuffix('.json') if category == 'checkpoints/' else parts[0]
                if key not in index.rows:
                    result.unexpected += 1
                    continue
                if category == 'checkpoints/' and len(parts) == 1 and relative == key + '.json':
                    result.checkpoints.add(key)
                elif category == 'acquisitions/' and len(parts) == 2 and re.fullmatch(r'[a-f0-9]{64}\.json', parts[1]):
                    result.captures.add(key)
                elif category == 'agent-dispatches/' and len(parts) == 2:
                    if parts[1] == 'reservation.json':
                        result.reservations.add(key)
                        result.reserved_at[key] = item.get('LastModified')
                    elif parts[1] == 'terminal.json':
                        result.failures.add(key)
                    elif parts[1] != 'failure-response.bin':
                        result.unexpected += 1
                else:
                    result.unexpected += 1
    # Both flags remain visible. Do not silently count a contradictory terminal
    # marker as proof of a successful independently revalidated answer.
    result.unexpected += len(result.checkpoints & result.failures) + len(result.failures - result.reservations)
    result.observed_at = now or datetime.now(timezone.utc)
    return result


def clean(text):
    """Only printable ASCII reaches this terminal (no control data from R2)."""
    return ''.join(char if ' ' <= char <= '~' else '?' for char in str(text))


def color(text, code, enabled):
    return '\x1b[' + code + 'm' + text + '\x1b[0m' if enabled else text


def bar(label, done, total, width, colored):
    count = f'{done:,}/{total:,}'
    percent = f' {100 * done / total:5.1f}%' if total and width >= 66 else ''
    label_width = min(25, max(3, width // 3))
    available = width - label_width - len(count) - len(percent) - 5
    if available < 2:
        return (clean(label)[:max(1, width - len(count) - 1)] + ' ' + count)[:width]
    filled = min(available, int(available * done / total)) if total else 0
    painted = color('#' * filled, '32' if done == total else '36', colored) + '.' * (available - filled)
    return f'{clean(label)[:label_width]:<{label_width}} [{painted}] {count}{percent}'


def age(value, now):
    if value is None:
        return '--'
    if isinstance(value, str):
        try:
            value = datetime.fromisoformat(value.replace('Z', '+00:00'))
        except ValueError:
            return '--'
    if not isinstance(value, datetime):
        return '--'
    if value.tzinfo is None:
        value = value.replace(tzinfo=timezone.utc)
    elapsed = max(0, int((now - value).total_seconds()))
    return f'{elapsed // 3600}h{elapsed % 3600 // 60:02}m' if elapsed >= 3600 else f'{elapsed // 60}m{elapsed % 60:02}s'


def frame(index, snapshot, width=100, height=30, colored=False, poll=15, error=None, now=None):
    """Fit a complete repaint inside the screen, leaving one spare column/row."""
    width, limit = max(1, width - 1), max(1, height - 1)
    now = now or datetime.now(timezone.utc)
    done = snapshot.checkpoints
    fully = {pair for pair, keys in index.pairs.items() if set(keys) <= done}
    orientations = sum(keys <= done for keys in index.orientation_pairs.values())
    presentations = Counter(index.rows[key]['presentation'] for key in done)
    rows = [color('SOILIE REVIEW PROGRESS | read-only', '1;36', colored),
            f'{index.protocol_sha[:12]} | poll {poll:g}s | ' +
            ('awaiting first R2 scan' if snapshot.observed_at is None else snapshot.observed_at.strftime('updated %H:%M:%SZ')),
            bar('Judgments saved*', len(done), len(index.rows), width, colored),
            bar('Both orientations*', orientations, len(index.orientation_pairs), width, colored),
            bar('Fully judged pairs*', len(fully), len(index.pairs), width, colored),
            f'A presentations {presentations[1]:,}/{len(index.rows)//2:,} | B {presentations[2]:,}/{len(index.rows)//2:,}',
            color('CONDITION / ROOM - saved judgments', '1', colored)]
    for stratum in STRATA:
        keys = index.strata[stratum]
        rows.append(bar(STRATUM_LABELS[stratum], len(keys & done), len(keys), width, colored))
    rows.append(color('DIMENSIONS - saved judgments', '1', colored))
    for profile in PROFILES:
        keys = index.dimensions[profile]
        rows.append(bar(PROFILE_LABELS[profile], len(keys & done), len(keys), width, colored))
    rows += [f'Reserved ever {len(snapshot.reservations):,} | pending {len(snapshot.pending):,}',
             f'Captures waiting {len(snapshot.captures_waiting):,} | terminal unscored {len(snapshot.failures):,}']
    footer = ['*Saved judgment checkpoints require the final answer audit.',
              (f'R2 read error ({clean(error)}); retaining last good scan.' if error else
               f'Unexpected/conflicting markers: {snapshot.unexpected}' if snapshot.unexpected else
               'No study dispatch observed.' if not (snapshot.reservations or snapshot.captures or done or snapshot.failures) else
               'Pending reservations may be interrupted; no live-status claim.'),
              'Q / Ctrl+C close monitor | no review calls or storage writes']
    pending = sorted(snapshot.pending, key=lambda key: (str(snapshot.reserved_at.get(key) or ''), key))
    room_short = {'bedroom': 'bed', 'living_room': 'living'}
    # Pending rows consume only genuinely spare lines. A reservation is not a
    # heartbeat; its age must never be described as model thinking progress.
    for key in pending[:max(0, min(3, limit - len(rows) - len(footer)))]:
        row = index.rows[key]
        group = 'LGPT' if row['baseline'] == 'layoutgpt' else 'INF'
        rows.append(f'Pending {key[:8]} {group}/{room_short[row["roomType"]]} {PROFILE_LABELS[row["profile"]]} | reserved {age(snapshot.reserved_at.get(key), now)}')
    if len(rows) + len(footer) > limit:
        # Small terminals get the highest priority counters and an explicit
        # resize hint, rather than wrapping or scrolling partially hidden bars.
        rows = rows[:max(0, limit - len(footer))]
        footer[-1] = 'Resize to 26+ rows for all groups and pending details.'
    rows = (rows + footer)[:limit]
    # Clip before styling where possible; these rows can contain ANSI color.
    return [clip_ansi(row, width) for row in rows]


def clip_ansi(text, width):
    out, visible, position = [], 0, 0
    for match in ANSI.finditer(text):
        chunk = text[position:match.start()]
        take = max(0, width - visible)
        out.append(chunk[:take])
        visible += min(len(chunk), take)
        out.append(match.group())
        position = match.end()
    out.append(text[position:position + max(0, width - visible)])
    if '\x1b[' in text:
        out.append('\x1b[0m')
    return ''.join(out)


class TerminalScreen:
    """Alternate-screen repaint: no appended frames, bottom newline or wrap."""
    def __init__(self, stream):
        self.stream = stream
        self.restore_mode = None

    def __enter__(self):
        if os.name == 'nt':
            # Windows PowerShell and VS Code's ConPTY need VT processing.
            import ctypes
            from ctypes import wintypes
            kernel = ctypes.windll.kernel32
            kernel.GetStdHandle.argtypes = [wintypes.DWORD]
            kernel.GetStdHandle.restype = wintypes.HANDLE
            kernel.GetConsoleMode.argtypes = [wintypes.HANDLE, ctypes.POINTER(wintypes.DWORD)]
            kernel.SetConsoleMode.argtypes = [wintypes.HANDLE, wintypes.DWORD]
            handle = kernel.GetStdHandle(-11)
            mode = ctypes.c_ulong()
            if kernel.GetConsoleMode(handle, ctypes.byref(mode)):
                self.restore_mode = (kernel, handle, mode.value)
                kernel.SetConsoleMode(handle, mode.value | 0x0004)
        self.stream.write('\x1b[?1049h\x1b[?25l\x1b[2J\x1b[H')
        self.stream.flush()
        return self

    def draw(self, lines):
        self.stream.write('\x1b[H' + '\r\n'.join('\x1b[2K' + row for row in lines) + '\x1b[J')
        self.stream.flush()

    def __exit__(self, *error):
        self.stream.write('\x1b[0m\x1b[?25h\x1b[?1049l')
        self.stream.flush()
        if self.restore_mode:
            kernel, handle, mode = self.restore_mode
            kernel.SetConsoleMode(handle, mode)


class QuitKeys:
    """Nonblocking Q/raw-ETX input; normal Ctrl+C signals remain supported."""
    def __init__(self, enabled=True):
        self.enabled, self.saved_mode = enabled, None

    def __enter__(self):
        if self.enabled and os.name != 'nt' and sys.stdin.isatty():
            import termios
            import tty
            self.saved_mode = termios.tcgetattr(sys.stdin.fileno())
            tty.setcbreak(sys.stdin.fileno())
        return self

    def requested(self):
        if not self.enabled:
            return False
        if os.name == 'nt':
            import msvcrt
            while msvcrt.kbhit():
                char = msvcrt.getwch()
                if char in ('\x00', '\xe0'):
                    if msvcrt.kbhit():
                        msvcrt.getwch()  # Ignore an extended-key scan code.
                elif char in ('q', 'Q', '\x03'):
                    return True
        elif sys.stdin.isatty():
            import select
            if select.select([sys.stdin], [], [], 0)[0]:
                return any(char in b'qQ\x03' for char in os.read(sys.stdin.fileno(), 32))
        return False

    def __exit__(self, *error):
        if self.saved_mode is not None:
            import termios
            termios.tcsetattr(sys.stdin.fileno(), termios.TCSADRAIN, self.saved_mode)


def wait_for_quit(seconds, requested, *, sleep=time.sleep, clock=time.monotonic):
    """Keep keyboard latency low without increasing the R2 polling rate."""
    deadline = clock() + seconds
    while True:
        if requested():
            return True
        remaining = deadline - clock()
        if remaining <= 0:
            return False
        sleep(min(.1, remaining))


def watch(vault, index, *, once=False, poll=15, stream=None, size=None, sleep=time.sleep,
          key_reader=None, clock=time.monotonic):
    stream = stream or sys.stdout
    size = size or (lambda: shutil.get_terminal_size((100, 30)))
    if once or not stream.isatty():
        snapshot = retry_read(lambda: read_snapshot(vault, index), sleep=sleep)
        columns, lines = size()
        stream.write('\n'.join(frame(index, snapshot, columns, max(lines, 30), poll=poll)) + '\n')
        stream.flush()
        return snapshot
    last_good = Snapshot()
    error = None
    with TerminalScreen(stream) as screen, QuitKeys(enabled=stream is sys.stdout) as keys:
        try:
            while True:
                columns, lines = size()
                screen.draw(frame(index, last_good, columns, lines, colored=True, poll=poll, error=error))
                try:
                    last_good = read_snapshot(vault, index)
                    error = None
                except Exception as failure:
                    # No exception text: service URLs, credential paths and
                    # response payloads do not belong in a status monitor.
                    error = type(failure).__name__
                columns, lines = size()
                screen.draw(frame(index, last_good, columns, lines, colored=True, poll=poll, error=error))
                if wait_for_quit(poll, key_reader or keys.requested, sleep=sleep, clock=clock):
                    break
        except KeyboardInterrupt:
            pass
    return last_good


def retry_read(read, *, sleep=time.sleep):
    """Bounded silent startup/one-shot retries; interactive polls keep last good."""
    for attempt in range(3):
        try:
            return read()
        except Exception:
            if attempt == 2:
                raise
            sleep(2 * (attempt + 1))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--credentials', required=True, help='Existing private R2 credential file; never displayed')
    parser.add_argument('--owner', required=True)
    parser.add_argument('--protocol-sha256', required=True)
    parser.add_argument('--index-key', required=True)
    parser.add_argument('--index-sha256', required=True)
    parser.add_argument('--poll-seconds', type=float, default=15)
    parser.add_argument('--once', action='store_true', help='Print one plain snapshot; automatic for non-TTY output')
    args = parser.parse_args()
    if not 10 <= args.poll_seconds <= 300:
        parser.error('Use a polling interval from 10 to 300 seconds')
    from serverless.cloud_benchmark.research_storage import ENDPOINT, r2_client
    os.environ['SOILIE_R2_CREDENTIAL_FILE'] = args.credentials
    os.environ['SOILIE_R2_ENDPOINT'] = ENDPOINT
    try:
        vault = Vault(r2_client().client, args.protocol_sha256, args.owner)
        retry_read(vault.check_owner)
        index = retry_read(lambda: load_index(vault, args.index_key, args.index_sha256))
        watch(vault, index, once=args.once, poll=args.poll_seconds)
    except KeyboardInterrupt:
        return 0
    except Exception as failure:
        print('Review monitor unavailable (' + type(failure).__name__ + '); no state changed.', file=sys.stderr)
        return 1
    return 0


if __name__ == '__main__':
    raise SystemExit(main())

"""Operator dashboard for the review campaign. All cloud operations are reads."""
from __future__ import annotations

import argparse
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
import os
from pathlib import Path
from queue import Empty, Queue
import shutil
import sys
from threading import Thread
import time

from scripts.review_controls import SHA256, load_receipt
from serverless.cloud_benchmark.review_progress_health import apply_checkpoint_health, read_health
from serverless.cloud_benchmark.review_progress_rates import (
    CheckpointTimes, ProgressRates, calculate_rates, read_campaign_start, read_checkpoint_times,
)
from serverless.cloud_benchmark.watch_review import (
    PROFILE_LABELS, PROFILES, STRATA, STRATUM_LABELS, QuitKeys, TerminalScreen, WatchIndex,
    age, bar, clean, clip_ansi, color, load_index, retry_read, wait_for_quit,
)

ROOT = Path(__file__).resolve().parents[2]


@dataclass
class Progress:
    index: WatchIndex
    checkpoints: CheckpointTimes
    rates: ProgressRates
    started: datetime | None
    observed: datetime

    @property
    def last_save(self):
        return max((t for t in self.checkpoints.saved_at.values() if t is not None), default=None)


class CloudProgress:
    """Cache the verified index and run start across refreshes and reconnects."""
    def __init__(self, args):
        self.args = args
        self.vault = None
        self.index = None
        self.started = None

    def __call__(self):
        from serverless.cloud_benchmark.research_storage import r2_client
        from serverless.cloud_benchmark.review_r2 import Vault
        if self.index is None:
            vault = Vault(r2_client().client, self.args.protocol_sha256, self.args.owner)
            vault.check_owner()
            self.index = load_index(vault, self.args.index_key, self.args.index_sha256)
            self.vault = vault
        if self.started is None:
            self.started = read_campaign_start(self.vault, self.index.rows)
        checkpoints = read_checkpoint_times(self.vault, self.index.rows)
        observed = datetime.now(timezone.utc)
        rates = calculate_rates(checkpoints.saved_at, self.started, observed)
        return Progress(self.index, checkpoints, rates, self.started, observed)


def rate_rows(rates, width):
    values = [(label, None if rates is None else rates.rolling[hours * 3600])
              for hours, label in ((1, '1h'), (6, '6h'), (24, '24h'))]
    values.append(('All time', None if rates is None else rates.all_time))
    cells = [f"{label} {value:.1f}" if value is not None else f'{label} --' for label, value in values]
    label = 'Judgments/hour'
    combined = label + '   ' + '  |  '.join(cells)
    if len(combined) <= width:
        return [combined]
    return [label, '  |  '.join(cells[:2]), '  |  '.join(cells[2:])]


def finish_rows(progress):
    if progress is None:
        return ['Finish (last 1h)  --', 'Finish (all time)  --']
    remaining = len(progress.index.rows) - len(progress.checkpoints.saved_at)
    if remaining == 0:
        return ['Review complete']

    rows = []
    for label, rate in (('last 1h', progress.rates.rolling[3600]), ('all time', progress.rates.all_time)):
        estimate = '--'
        if rate is not None and rate > 0:
            # Both estimates use the count and timestamp from the same successful scan.
            finish = progress.observed + timedelta(hours=remaining / rate)
            estimate = finish.astimezone().strftime('%Y-%m-%d %H:%M %z')
        rows.append(f'Finish ({label})  {estimate}')
    return rows


def frame(progress, health, columns, lines, *, colored=False, error=None, delayed=False, now=None, poll=15):
    width, height = max(1, columns - 1), max(1, lines - 1)
    now = now or datetime.now(timezone.utc)
    if progress and not (error or delayed) and progress.rates.unknown_timestamps == 0:
        health = apply_checkpoint_health(health, progress.last_save, scan_observed_at=progress.observed,
                                         campaign_started=progress.started, now=now,
                                         freshness_seconds=max(60, poll + 30))
    style = {'running': '1;32', 'complete': '1;32', 'stopped': '1;31', 'failed': '1;31'}.get(health.status, '1;33')
    status = color(health.status.replace('_', ' ').upper(), style, colored)
    health_line = status + '  ' + clean(health.summary)
    if height == 1:
        return [clip_ansi(health_line, width)]
    rows = [color('SOILIE REVIEW PROGRESS', '1;36', colored), health_line]
    if error or delayed:
        warning = ('Cloudflare read failed' if error else 'Cloudflare read delayed')
        warning += (' | last update ' + progress.observed.strftime('%H:%M:%SZ')) if progress else ' | awaiting data'
        rows.append(color(warning, '1;33', colored))
    elif progress is None:
        rows.append('Reading Cloudflare...')
    if progress and progress.checkpoints.unexpected:
        rows.append(color('CHECK DATA  Unrecognized checkpoint records', '1;33', colored))
    rows.extend(rate_rows(progress.rates if progress else None, width))
    rows.extend(finish_rows(progress))
    if progress is not None:
        index = progress.index
        done = set(progress.checkpoints.saved_at)
        if progress.last_save is not None:
            rows.append('Last judgment saved ' + age(progress.last_save, now) + ' ago')
        def add_bar(label, count, total):
            rows.append(bar(label, count, total, width, colored))
        add_bar('Judgments saved', len(done), len(index.rows))
        add_bar('Both orientations', sum(pair <= done for pair in index.orientation_pairs.values()),
                len(index.orientation_pairs))
        add_bar('Fully judged pairs', sum(all(sid in done for sid in ids) for ids in index.pairs.values()),
                len(index.pairs))
        rows.append(color('CONDITION / ROOM', '1', colored))
        for group in STRATA:
            assignments = index.strata[group]
            add_bar(STRATUM_LABELS[group], len(assignments & done), len(assignments))
        rows.append(color('DIMENSIONS', '1', colored))
        for profile in PROFILES:
            assignments = index.dimensions[profile]
            add_bar(PROFILE_LABELS[profile], len(assignments & done), len(assignments))
    return [clip_ansi(row, width) for row in rows[:height]]


def watch(scan, health_reader, *, once=False, poll=15, stream=None, size=None, key_reader=None):
    stream = stream or sys.stdout
    size = size or (lambda: shutil.get_terminal_size((100, 30)))
    if once or not stream.isatty():
        try:
            progress = retry_read(scan)
        except Exception:
            progress = None  # Never include private R2 URLs, paths or exception text.
        columns, lines = size()
        rows = frame(progress, health_reader(None), columns, max(30, lines), error=progress is None)
        stream.write('\n'.join(rows) + '\n')
        return 0 if progress else 1

    # A slow R2 request must not hide a local crash or freeze Q / Ctrl+C.
    # Only one read is ever in flight. The daemon exits with the monitor.
    results = Queue(maxsize=1)
    def refresh():
        try:
            results.put((scan(), False))
        except Exception:
            results.put((None, True))

    progress = health = error = inflight = None
    next_scan = next_health = 0.0
    previous = None
    with TerminalScreen(stream) as screen, QuitKeys(enabled=stream is sys.stdout) as keys:
        while True:
            now = time.monotonic()
            try:
                updated, error = results.get_nowait()
            except Empty:
                pass
            else:
                if updated is not None:
                    progress = updated
                inflight = None
                next_scan = now + poll
            if inflight is None and now >= next_scan:
                inflight = now
                Thread(target=refresh, daemon=True).start()
            if now >= next_health:
                health = health_reader(health)
                next_health = now + 5
            rows = frame(progress, health, *size(), colored='NO_COLOR' not in os.environ, poll=poll,
                         error=error, delayed=inflight is not None and now - inflight >= 30)
            if rows != previous:
                screen.draw(rows)
                previous = rows
            if wait_for_quit(1, key_reader or keys.requested):
                return 0


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--selector', type=Path, help='Pinned active review receipt selector')
    parser.add_argument('--credentials', default=os.environ.get('SOILIE_R2_CREDENTIAL_FILE'))
    for option in ('owner', 'protocol-sha256', 'index-key', 'index-sha256'):
        parser.add_argument('--' + option)
    parser.add_argument('--poll-seconds', type=float, default=15)
    parser.add_argument('--once', action='store_true')
    parser.add_argument('--check', action='store_true', help='Check local launch settings and exit')
    args = parser.parse_args(argv)
    if not 10 <= args.poll_seconds <= 300:
        parser.error('Use a polling interval from 10 to 300 seconds')
    try:
        direct = (args.owner, args.protocol_sha256, args.index_key, args.index_sha256)
        if not any(direct):
            _, receipt = load_receipt(args.selector or ROOT / '.codex/active-review-controls.json')
            args.owner, args.protocol_sha256 = receipt['owner'], receipt['protocolSha256']
            args.index_key, args.index_sha256 = receipt['watchIndex']['key'], receipt['watchIndex']['sha256']
        elif args.selector or not all(direct):
            raise ValueError('Inconsistent launch settings')
        if (not args.owner or not SHA256.fullmatch(args.protocol_sha256)
                or not SHA256.fullmatch(args.index_sha256) or not isinstance(args.index_key, str)
                or not args.index_key.startswith(f'reviews/{args.protocol_sha256}/')
                or '..' in args.index_key.split('/')):
            raise ValueError('Invalid watch index reference')
        if args.check:
            if not args.credentials or not Path(args.credentials).is_file():
                raise ValueError('Missing credentials')
            print('Local review dashboard inputs verified.')
            return 0
    except (OSError, ValueError, TypeError, KeyError):
        print('Review dashboard configuration unavailable. Check the selector and credentials.', file=sys.stderr)
        return 1
    from serverless.cloud_benchmark.research_storage import ENDPOINT
    if args.credentials:
        os.environ['SOILIE_R2_CREDENTIAL_FILE'] = args.credentials
    os.environ['SOILIE_R2_ENDPOINT'] = ENDPOINT
    try:
        return watch(CloudProgress(args),
                     lambda previous: read_health(ROOT, args.protocol_sha256, previous=previous),
                     once=args.once, poll=args.poll_seconds)
    except KeyboardInterrupt:
        return 0


if __name__ == '__main__':
    raise SystemExit(main())

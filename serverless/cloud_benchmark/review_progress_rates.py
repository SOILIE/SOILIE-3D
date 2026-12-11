"""Read-only checkpoint timing and wall-clock throughput for one frozen run.

R2 checkpoint LastModified is the durable saved event, not a model response
timestamp. No response payloads are downloaded. Callers must not substitute a
copied checkpoint's migration time for its original event time.
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
import math

from serverless.cloud_benchmark.review_r2 import BUCKET

WINDOWS = (3600, 21600, 86400)


def utc_timestamp(value):
    """Reject ambiguous naive times rather than guessing the host timezone."""
    if isinstance(value, str):
        try:
            value = datetime.fromisoformat(value.replace('Z', '+00:00'))
        except ValueError:
            return None
    if not isinstance(value, datetime) or value.tzinfo is None or value.utcoffset() is None:
        return None
    return value.astimezone(timezone.utc)


@dataclass(frozen=True)
class CheckpointTimes:
    saved_at: dict
    unexpected: int = 0


def read_checkpoint_times(vault, assignment_ids):
    """One paginated LIST per refresh, no HEAD/GET per accepted judgment."""
    known, saved, unexpected = set(assignment_ids), {}, 0
    prefix = vault.prefix + 'checkpoints/'
    pages = vault.client.get_paginator('list_objects_v2').paginate(Bucket=BUCKET, Prefix=prefix)
    for page in pages:
        for item in page.get('Contents', []):
            key = item['Key']
            name = key[len(prefix):].removesuffix('.json')
            if not key.startswith(prefix) or name not in known or key != prefix + name + '.json':
                unexpected += 1
                continue
            stamp = utc_timestamp(item.get('LastModified'))
            if name in saved:
                # A duplicate page entry cannot count a judgment twice; if its
                # metadata disagrees, preserve the count and withhold the rate.
                if saved[name] != stamp:
                    saved[name] = None
            else:
                saved[name] = stamp
    return CheckpointTimes(saved, unexpected)


def read_campaign_start(vault, assignment_ids):
    """Earliest immutable first-dispatch reservation in this protocol only.

    This one-time paginated LIST includes failed/interrupted first attempts,
    so the all-time denominator includes waiting and interruptions. It never
    uses the first completed judgment or a restarted controller's start time.
    Missing/ambiguous reservation metadata leaves start unknown. Protocols
    importing older accepted results need their original timing provenance
    supplied by the caller instead of this active-protocol-only helper.
    """
    known, stamps = set(assignment_ids), []
    prefix = vault.prefix + 'agent-dispatches/'
    pages = vault.client.get_paginator('list_objects_v2').paginate(Bucket=BUCKET, Prefix=prefix)
    for page in pages:
        for item in page.get('Contents', []):
            key = item['Key']
            parts = key[len(prefix):].split('/')
            if key.startswith(prefix) and len(parts) == 2 and parts[0] in known and parts[1] == 'reservation.json':
                stamp = utc_timestamp(item.get('LastModified'))
                if stamp is None:
                    return None
                stamps.append(stamp)
    return min(stamps) if stamps else None


@dataclass(frozen=True)
class ProgressRates:
    all_time: float | None
    rolling: dict
    counts: dict
    elapsed_seconds: float | None
    unknown_timestamps: int


def calculate_rates(saved_at, campaign_started_at, observed_at, windows=WINDOWS):
    """Judgments/hour over (window start, scan time], including idle time.

    Rolling windows always use their full duration, even for a younger run.
    All-time alone divides by actual elapsed time since the first dispatch.
    Each assignment appears once in saved_at. Unknown, future or pre-start
    accepted timestamps withhold rates rather than quietly biasing them.
    observed_at should be the successful scan time; retaining an old snapshot
    on read failure must retain its rates too.
    """
    windows = tuple(windows)
    if any(isinstance(size, bool) or not isinstance(size, (int, float))
           or not math.isfinite(size) or size <= 0 for size in windows):
        raise ValueError('Rate windows must be positive finite seconds')
    now, started = utc_timestamp(observed_at), utc_timestamp(campaign_started_at)
    stamps = [utc_timestamp(stamp) for stamp in saved_at.values()]
    unknown = sum(stamp is None for stamp in stamps)
    unavailable = dict.fromkeys(windows)
    if now is None or started is None or now <= started:
        return ProgressRates(None, unavailable, dict.fromkeys(windows), None, unknown)
    elapsed = (now - started).total_seconds()
    unknown += sum(stamp is not None and (stamp < started or stamp > now) for stamp in stamps)
    if unknown:
        return ProgressRates(None, unavailable, dict.fromkeys(windows), elapsed, unknown)
    counts = {size: sum(stamp > now - timedelta(seconds=size) for stamp in stamps) for size in windows}
    rolling = {size: counts[size] * 3600 / size for size in windows}
    return ProgressRates(len(stamps) * 3600 / elapsed, rolling, counts, elapsed, 0)

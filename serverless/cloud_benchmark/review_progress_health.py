"""Bounded, read-only local review diagnostics, independent of R2 availability.

Reservations are not heartbeats. A quiet controller can be waiting for a valid
long model turn, and a missing process does not reveal why it exited. Only small
local control records and native metadata are inspected; response contents,
credentials and cloud services are never opened by this module.
"""
from __future__ import annotations

from dataclasses import dataclass, field, replace
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import socket
import sys

MAX_RECORD_BYTES = 65536
STALL_SECONDS = 35 * 60  # Qualified wave timeout is 30 minutes; allow cleanup.
DISCOVERY_SECONDS = 60
ACTIVE_PHASES = {'preflight', 'preparing', 'reserving', 'reviewing',
                 'saving_judgments', 'publishing_index', 'collecting'}


@dataclass(frozen=True)
class ProcessObservation:
    alive: bool | None
    identity_verified: bool = False


@dataclass
class Health:
    status: str
    phase: str
    summary: str
    detail: str
    observed_at: datetime
    phase_age_seconds: int | None = None
    activity_age_seconds: int | None = None
    wave: int | None = None
    # Private cache fields never belong in terminal text or public JSON.
    state_dir: Path | None = field(default=None, repr=False)
    selected_at: datetime | None = field(default=None, repr=False)
    protocol_sha: str | None = field(default=None, repr=False)
    controller_started_at: datetime | None = field(default=None, repr=False)


def _record(path):
    with path.open('rb') as stream:
        raw = stream.read(MAX_RECORD_BYTES + 1)
    if len(raw) > MAX_RECORD_BYTES:
        raise ValueError('Oversized local control record')
    value = json.loads(raw)
    if not isinstance(value, dict):
        raise ValueError('Invalid local control record')
    return value


def _time(value):
    if not isinstance(value, str):
        return None
    try:
        parsed = datetime.fromisoformat(value.replace('Z', '+00:00'))
        return parsed.replace(tzinfo=timezone.utc) if parsed.tzinfo is None else parsed
    except ValueError:
        return None


def _age(value, now):
    return max(0, int((now - value).total_seconds())) if value else None


def _phase_summary(phase, wave, held=False):
    labels = {'preflight': 'Checking launch', 'preparing': 'Preparing packets',
              'reserving': 'Reserving wave', 'reviewing': 'Reviewing',
              'saving_judgments': 'Saving judgments', 'publishing_index': 'Publishing index',
              'collecting': 'Collecting judgments', 'checkpointed': 'Between waves'}
    text = labels.get(phase, 'Controller')
    if wave is not None:
        text += f' | wave {wave}'
    if held:
        text += ' | hold queued'
    return text


def apply_checkpoint_health(health, latest_checkpoint=None, *, scan_observed_at=None,
                            campaign_started=None, now=None, stall_seconds=STALL_SECONDS,
                            freshness_seconds=60):
    """Add a cloud progress warning without treating native log writes as work.

    Call only with the observation time of a successful current marker scan.
    An outage or retained scan cannot promote health. A fresh controller launch
    receives a full grace interval even if the previous checkpoint is old. If
    the launch is unavailable, local identity alone cannot establish this grace
    and no cloud-based stall claim is made. This function performs no I/O.
    """
    now = now or datetime.now(timezone.utc)
    def parsed(value):
        if isinstance(value, datetime):
            return value.replace(tzinfo=timezone.utc) if value.tzinfo is None else value
        return _time(value)
    scan = parsed(scan_observed_at)
    launched = parsed(health.controller_started_at)
    if health.status != 'running' or scan is None or launched is None:
        return health
    # Future observations indicate a bad clock, not a trustworthy fresh scan.
    if not 0 <= (now - scan).total_seconds() <= freshness_seconds:
        return health
    if not 0 <= (now - health.observed_at).total_seconds() <= freshness_seconds:
        return health
    progress = [launched]
    progress += [value for value in (parsed(latest_checkpoint), parsed(campaign_started)) if value]
    quiet = _age(max(progress), now)
    if quiet <= stall_seconds:
        return health
    summary = health.summary + f' | no judgments >{int(stall_seconds // 60)}m'
    return replace(health, status='possibly_stalled', summary=summary,
                   detail='Fresh marker scan shows no new judgments beyond the wave timeout plus grace. '
                          'Native activity continues; possible stall, not proof of failure.')


def probe_process(record):
    """Check existence and creation identity without signalling any process.

    Windows receipts use .NET UTC creation ticks. They cannot identify a Linux
    PID, so another platform reports unknown instead of trusting a coincidentally
    matching local PID. Linux receipts may supply processStartUnixSeconds.
    """
    pid = record.get('pid')
    if type(pid) is not int or pid <= 0:
        return ProcessObservation(None)
    host = record.get('hostname', record.get('computerName'))
    if host and str(host).casefold() != socket.gethostname().casefold():
        return ProcessObservation(None)
    if os.name == 'nt':
        import ctypes
        from ctypes import wintypes
        kernel = ctypes.WinDLL('kernel32', use_last_error=True)
        kernel.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
        kernel.OpenProcess.restype = wintypes.HANDLE
        kernel.GetProcessTimes.argtypes = [wintypes.HANDLE] + [ctypes.POINTER(wintypes.FILETIME)] * 4
        kernel.GetExitCodeProcess.argtypes = [wintypes.HANDLE, ctypes.POINTER(wintypes.DWORD)]
        kernel.CloseHandle.argtypes = [wintypes.HANDLE]
        handle = kernel.OpenProcess(0x1000, False, pid)
        if not handle:
            return ProcessObservation(False if ctypes.get_last_error() == 87 else None)
        try:
            code = wintypes.DWORD()
            if not kernel.GetExitCodeProcess(handle, ctypes.byref(code)):
                return ProcessObservation(None)
            if code.value != 259:
                return ProcessObservation(False, True)
            times = [wintypes.FILETIME() for _ in range(4)]
            if not kernel.GetProcessTimes(handle, *(ctypes.byref(t) for t in times)):
                return ProcessObservation(True)
            ticks = (times[0].dwHighDateTime << 32) + times[0].dwLowDateTime + 504911232000000000
            expected = record.get('processStartTicks')
            if type(expected) is not int:
                return ProcessObservation(True)
            return ProcessObservation(ticks == expected, ticks == expected)
        finally:
            kernel.CloseHandle(handle)
    if sys.platform == 'linux':
        # A Windows process receipt is remote/unsupported here, not a dead PID.
        expected = record.get('processStartUnixSeconds')
        if not isinstance(expected, (int, float)) or isinstance(expected, bool):
            return ProcessObservation(None)
        try:
            stat = Path('/proc', str(pid), 'stat').read_text()
            values = stat[stat.rindex(')') + 2:].split()
            if values[0] == 'Z':
                return ProcessObservation(False, True)
            boot = next(line.split()[1] for line in Path('/proc/stat').read_text().splitlines()
                        if line.startswith('btime '))
            created = int(boot) + int(values[19]) / os.sysconf('SC_CLK_TCK')
            matches = abs(created - expected) < 1
            return ProcessObservation(matches, matches)
        except FileNotFoundError:
            return ProcessObservation(False)
        except (OSError, ValueError, IndexError, StopIteration):
            return ProcessObservation(None)
    return ProcessObservation(None)


def _bound_state(path, private, protocol):
    path = path.resolve()
    if not path.is_relative_to(private) or path == private:
        raise ValueError('State escaped private folder')
    controller = _record(path / 'controller.json')
    if controller.get('protocol', controller.get('protocolSha256')) != protocol:
        raise ValueError('Controller protocol differs')
    try:
        process = _record(path / 'process.json')
    except FileNotFoundError:
        process = {}
    if process and process.get('protocolSha256') != protocol:
        raise ValueError('Process protocol differs')
    return path, controller, process


def _select(private, protocol):
    """One level only; neither environment trees nor old waves are traversed."""
    candidates = []
    for child in private.iterdir():
        if not child.is_dir() or child.is_symlink():
            continue
        try:
            path, controller, process = _bound_state(child, private, protocol)
            # Newest launch takes precedence over an intentionally held predecessor.
            launched = _time(process.get('startedAt'))
            rank = launched.timestamp() if launched else (path / 'controller.json').stat().st_mtime
            candidates.append((rank, str(path), (path, controller, process)))
        except (OSError, ValueError, TypeError):
            continue
    return max(candidates)[2] if candidates else None


def _activity(path, controller):
    """Stat a fixed set of live-wave files, never read events or model output."""
    times = [_time(controller.get(name)) for name in ('updated', 'started', 'verified')]
    paths = [path / 'controller.json']
    wave = controller.get('wave')
    if type(wave) is int and 0 < wave <= 99999999:
        transport = path / ('collect-%04d' % wave) / 'transport'
        paths += [transport / name for name in ('events.jsonl', 'stdout.jsonl',
                                               'completion-proof.json', 'transport-result.json')]
        # WAL writes continue even while the parent waits for a long child turn.
        paths += [transport / 'private-home' / name for name in ('state_5.sqlite-wal', 'logs_2.sqlite-wal')]
    for candidate in paths:
        try:
            if candidate.resolve().is_relative_to(path):
                times.append(datetime.fromtimestamp(candidate.stat().st_mtime, timezone.utc))
        except OSError:
            pass
    return max((value for value in times if value), default=None)


def read_health(root, protocol_sha, *, state_dir=None, previous=None, now=None,
                process_probe=probe_process, stall_seconds=STALL_SECONDS):
    """Return safe display text even when local files or R2 are unavailable.

    Pass the previous result to cache discovery. An explicit state_dir is useful
    for a pinned launcher; both paths enforce the project's private boundary.
    """
    now = now or datetime.now(timezone.utc)
    selected_at = now
    path = None
    def result(status, summary, detail, phase='unknown', **values):
        return Health(status, phase, summary, detail, now, state_dir=path,
                      selected_at=selected_at, protocol_sha=protocol_sha, **values)
    try:
        private = (Path(root) / '.codex').resolve()
        cached = (previous and previous.protocol_sha == protocol_sha and
                  previous.selected_at and _age(previous.selected_at, now) < DISCOVERY_SECONDS)
        if state_dir is not None:
            selected = _bound_state(Path(state_dir), private, protocol_sha)
        elif cached:
            selected_at = previous.selected_at
            try:
                selected = (_bound_state(previous.state_dir, private, protocol_sha)
                            if previous.state_dir else None)
            except (OSError, ValueError, TypeError):
                # A selected controller was replaced or removed. Rebind only to
                # records for this protocol, without waiting for the cache TTL.
                selected, selected_at = _select(private, protocol_sha), now
        else:
            selected = _select(private, protocol_sha)
        if selected is None:
            return result('unknown', 'Local controller unknown',
                          'No matching local control record; remote review health is unknown.')
        path, controller, process = selected
        phase = controller.get('phase')
        if not isinstance(phase, str):
            raise ValueError('Controller phase missing')
        # Only allowlisted phase names are rendered, never arbitrary local text.
        phase = phase if phase in ACTIVE_PHASES | {'checkpointed', 'complete', 'failed', 'error', 'stopped'} else 'unknown'
        values = dict(phase=phase, wave=controller.get('wave') if type(controller.get('wave')) is int else None,
                      controller_started_at=_time(process.get('startedAt')),
                      phase_age_seconds=_age(_time(controller.get('updated')) or _time(controller.get('started'))
                                             or _time(controller.get('verified')), now),
                      activity_age_seconds=_age(_activity(path, controller), now))
        if phase == 'complete':
            return result('complete', 'Local collection complete', 'Final answer/provenance audit still required.', **values)
        if phase in {'failed', 'error'}:
            return result('failed', 'Controller recorded failure', 'Inspect private controller records before resuming.', **values)
        held = False
        try:
            hold = _record(path / 'operator-hold.json')
            stop_after = hold.get('stopAfterWave', 0)
            if (not isinstance(hold.get('reason'), str) or not hold['reason'].strip()
                    or type(stop_after) is not int or stop_after < 0):
                raise ValueError('Invalid operator hold')
            held = type(controller.get('wave')) is int and controller['wave'] + 1 > stop_after
        except FileNotFoundError:
            pass
        if held and phase in {'checkpointed', 'stopped'}:
            return result('paused', 'Operator hold at wave boundary', 'No next wave is authorized by the local hold.', **values)
        observed = process_probe(process)
        if observed.alive is False:
            return result('stopped', 'Controller process absent',
                          'Recorded process exited or PID was reused; interruption cause is unknown.', **values)
        if observed.alive is not True or not observed.identity_verified:
            return result('unknown', 'Controller identity unverified',
                          'Native identity unavailable or remote; no live/stopped claim.', **values)
        if phase == 'stopped':
            return result('stopped', 'Controller recorded stop', 'Native process exists; collection is recorded stopped.', **values)
        if phase == 'unknown':
            return result('unknown', 'Controller phase unknown', 'Native process exists; collection state is unrecognized.', **values)
        quiet = values['activity_age_seconds']
        if quiet is not None and quiet > stall_seconds:
            return result('possibly_stalled', _phase_summary(phase, values['wave'], held) + ' | no local activity',
                          'No local activity beyond the wave timeout plus grace; this is suspicion, not proof.', **values)
        detail = ('Hold queued for next boundary. ' if held else '')
        detail += ('Waiting for model turns can be quiet for up to 30 minutes.' if phase == 'reviewing' else
                   'Saving/publishing can take time; checkpoint counts may stay unchanged.' if phase in {'saving_judgments', 'publishing_index'} else
                   'Native controller identity verified; progress markers are not heartbeats.')
        return result('running', _phase_summary(phase, values['wave'], held), detail, **values)
    except (OSError, ValueError, TypeError, AttributeError):
        # Error strings can contain private paths or control-record contents.
        return result('unknown', 'Local health unavailable', 'Local control records are unreadable or inconsistent.')

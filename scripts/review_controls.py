"""Launch read-only review controls from a private, checksum-pinned selector.

Run through Browse-ReviewPackets or Watch-Reviews, or invoke this portable CLI
directly. Campaign identifiers and credential locations stay outside Git.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
from pathlib import Path
import re
import subprocess
import sys

ROOT = Path(__file__).resolve().parents[1]
SHA256 = re.compile(r"[a-fA-F0-9]{64}")


def load_receipt(selector_path: Path, root: Path = ROOT):
    """Resolve symlinks before enforcing the repository's private boundary."""
    private = (root / '.codex').resolve()
    selector_path = selector_path.resolve()
    if not selector_path.is_relative_to(private):
        raise ValueError('Review selector must stay inside this repository .codex folder')
    selector = json.loads(selector_path.read_bytes())
    if (not isinstance(selector, dict) or type(selector.get('schemaVersion')) is not int
            or selector['schemaVersion'] != 1 or not isinstance(selector.get('receiptPath'), str)
            or not SHA256.fullmatch(str(selector.get('receiptSha256', '')))):
        raise ValueError('Active review selector is invalid')
    # Selectors use repository-relative POSIX paths, usable on both platforms.
    relative = selector['receiptPath']
    if '\\' in relative or Path(relative).is_absolute():
        raise ValueError('Receipt path must be a repository-relative POSIX path')
    path = (root / relative).resolve()
    if not path.is_relative_to(private):
        raise ValueError('Active review receipt must stay inside .codex')
    raw = path.read_bytes()
    if hashlib.sha256(raw).hexdigest() != selector['receiptSha256'].lower():
        raise ValueError('Active review receipt checksum differs from the selector')
    receipt = json.loads(raw)
    if (not isinstance(receipt, dict) or not isinstance(receipt.get('owner'), str)
            or not receipt['owner'] or not SHA256.fullmatch(str(receipt.get('protocolSha256', '')))):
        raise ValueError('Active review receipt lacks a valid owner or protocol checksum')
    return path, receipt


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('control', choices=('browse', 'watch'))
    parser.add_argument('--selector', type=Path, default=ROOT / '.codex/active-review-controls.json')
    parser.add_argument('--credentials', type=Path, help='Or set SOILIE_R2_CREDENTIAL_FILE')
    parser.add_argument('--check', action='store_true', help='Validate local inputs only; no R2 reads or server')
    parser.add_argument('--no-open', action='store_true', help='Browse: print URL without opening a browser')
    parser.add_argument('--once', action='store_true', help='Watch: one snapshot')
    parser.add_argument('--poll-seconds', type=float, default=15)
    args = parser.parse_args(argv)
    if not 10 <= args.poll_seconds <= 300:
        parser.error('Polling interval must be from 10 to 300 seconds')
    if (args.control == 'watch' and args.no_open) or (args.control == 'browse' and args.once):
        parser.error('--no-open applies to browse; --once applies to watch')
    try:
        receipt_path, receipt = load_receipt(args.selector)
        credential = args.credentials or os.environ.get('SOILIE_R2_CREDENTIAL_FILE')
        if not credential or not Path(credential).is_file():
            raise ValueError('Set SOILIE_R2_CREDENTIAL_FILE or --credentials to an existing private file')
        command = [sys.executable, '-B', '-m', 'serverless.cloud_benchmark.']
        if args.control == 'browse':
            command[-1] += 'review_gallery'
            command += ['--receipt', str(receipt_path)]
            if args.no_open:
                command += ['--no-open']
        else:
            index = receipt.get('watchIndex', {})
            if (not isinstance(index, dict) or not isinstance(index.get('key'), str)
                    or not index['key'] or not SHA256.fullmatch(str(index.get('sha256', '')))):
                raise ValueError('Active review receipt has no valid pinned watch index')
            command[-1] += 'watch_review'
            command += ['--owner', receipt['owner'], '--protocol-sha256', receipt['protocolSha256'],
                        '--index-key', index['key'], '--index-sha256', index['sha256'],
                        '--poll-seconds', str(args.poll_seconds)]
            if args.once:
                command += ['--once']
        command += ['--credentials', str(Path(credential).resolve())]
        if args.check:
            print('Local review control inputs verified; no network access performed.')
            return 0
        return subprocess.call(command, cwd=ROOT)
    except (OSError, ValueError, TypeError, KeyError):
        # Do not expose private identifiers, credential paths or receipt text.
        print('Review control inputs unavailable or invalid; check the private selector, receipt and credentials.',
              file=sys.stderr)
        return 1
    except KeyboardInterrupt:
        return 0


if __name__ == '__main__':
    raise SystemExit(main())

"""Prepare pinned private SOILIE publication runtimes without rendering."""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import shutil
import tempfile
from pathlib import Path
import subprocess

ROOT = Path(__file__).resolve().parents[2]
ORIGINAL_SHA = '361430a0520182981f3bdcd29e815710188444cde7ca6221336e2bc51cfca929'
CORRECTED_SHA = '122c9302577fe9c6c04c16f897882d36b53a4626b6c25ca0d0e30f5fe781fcad'
EXPORT_SHA = '8ccd6fcc75b1fc172b888eb81827fcaab9dbe3d80c79330af487968701d7e345'
BLENDER_SHA = 'b2e55515b04b8c445191f07069371ec11790106756c8b7a2c70fe12fd6cd140c'


def sha(path):
    digest = hashlib.sha256()
    with Path(path).open('rb') as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b''):
            digest.update(chunk)
    return digest.hexdigest()


def identity(path):
    stat = Path(path).stat()
    return [stat.st_dev, stat.st_ino, stat.st_size, stat.st_mtime_ns, stat.st_ctime_ns]


def build(root, state, base, export, blender, python, corrected, distro,
          *, export_sha=EXPORT_SHA, corrected_sha=CORRECTED_SHA,
          original_sha=ORIGINAL_SHA, blender_sha=BLENDER_SHA):
    root, state, base, export, blender, corrected = (
        Path(p).resolve() for p in (root, state, base, export, blender, corrected))
    # Preserve the venv executable's symlink path: resolving it would bypass
    # pyvenv.cfg and start the system interpreter without campaign packages.
    python = Path(python).absolute()
    map_path = state / 'runtimes.json'
    if map_path.exists():
        raise FileExistsError('Runtime map already exists; leave it unchanged: ' + str(map_path))
    if (sha(export) != export_sha or sha(corrected) != corrected_sha
            or sha(blender) != blender_sha):
        raise ValueError('Frozen manifest, corrected renderer or Blender checksum differs')
    if not python.is_file():
        raise ValueError('Campaign Python does not exist')
    source_rows = json.loads(export.read_text())['sources']
    sources = {item['segment']: item['configuration']['runtimeSnapshot'] for item in source_rows}
    if len(sources) != 3 or set(sources) != {'local', 'lambda-original', 'lambda-repaired'}:
        raise ValueError('Unexpected historical runtime segments')
    # Replacement generation used the same frozen local provenance.
    replacement_receipt = base / '.codex/runtime/model-provenance.json'
    if sha(replacement_receipt) != sources['local']['provenanceSha256']:
        raise ValueError('Replacement runtime provenance differs from local')
    sources['local-replacement'] = sources['local']
    state.mkdir(parents=True, exist_ok=True)
    owned_root = Path(tempfile.mkdtemp(prefix="runtimes-", dir=state))
    published = False
    try:
        result = _build_overlays(root, owned_root, map_path, base, blender, python, corrected, distro,
                                 sources, export_sha, corrected_sha, original_sha, blender_sha)
        published = True
        return result
    finally:
        # A successful map points into the owned directory. A failed build only
        # removes this invocation's fresh directory; other runs are untouched.
        draft = owned_root / 'runtime-map.json'
        installed = map_path.exists() and draft.exists() and os.path.samefile(map_path, draft)
        if not published and not installed and owned_root.exists():
            shutil.rmtree(owned_root)


def _build_overlays(root, owned_root, map_path, base, blender, python, corrected, distro,
                    sources, export_sha, corrected_sha, original_sha, blender_sha):
    cache, configs = {}, {}
    for segment, source in sources.items():
        files = source['files']
        expected_assets = {name for name in files if name.startswith('assets/') and name.endswith('.obj')}
        actual_assets = {'assets/' + p.name for p in (base / 'assets').glob('*.obj')}
        if not expected_assets or actual_assets != expected_assets:
            raise ValueError('Asset selection inventory differs: ' + segment)
        for changed in (False, True):
            label = segment + ('/corrected' if changed else '')
            target = owned_root / (segment + ('-corrected' if changed else '-original'))
            target.mkdir(parents=True, exist_ok=False)
            (target / 'modules').mkdir()
            for name in ('assets', 'data', 'suggested_setup.blend'):
                (target / name).symlink_to(base / name, target_is_directory=name != 'suggested_setup.blend')
            entries = {}
            for name, expected in files.items():
                rel = Path(name)
                if rel.is_absolute() or '..' in rel.parts:
                    raise ValueError('Unsafe manifest path: ' + name)
                expected = expected['sha256'] if isinstance(expected, dict) else expected
                path = base / rel
                if name.startswith('modules/'):
                    if name == 'modules/render.py' and changed:
                        data, expected = corrected.read_bytes(), corrected_sha
                    elif path.is_file() and sha(path) == expected:
                        data = path.read_bytes()
                    else:
                        data = subprocess.run(['git', 'show', source['sourceCommit'] + ':' + name],
                                              cwd=root, check=True, capture_output=True).stdout
                    if hashlib.sha256(data).hexdigest() != expected:
                        raise ValueError('Historical source differs: ' + name)
                    path = target / rel
                    path.parent.mkdir(parents=True, exist_ok=True)
                    path.write_bytes(data)
                resolved = path.resolve()
                if resolved not in cache:
                    cache[resolved] = sha(resolved)
                if cache[resolved] != expected:
                    raise ValueError('Historical runtime differs: ' + name)
                entries[name] = {'sha256': expected, 'bytes': path.stat().st_size}
            if entries['modules/render.py']['sha256'] != (corrected_sha if changed else original_sha):
                raise ValueError('Unexpected renderer')
            receipt = {'schemaVersion': 1, 'version': source['version'], 'files': entries,
                       'historicalSnapshotProvenanceSha256': source['provenanceSha256'],
                       'historicalSourceCommit': source['sourceCommit'],
                       'renderer': 'corrected' if changed else 'original'}
            receipt_path = target / 'publication-runtime-receipt.json'
            receipt_path.write_text(json.dumps(receipt, sort_keys=True, separators=(',', ':')))
            receipt_sha = sha(receipt_path)
            preflight = {'schemaVersion': 1, 'receiptSha256': receipt_sha,
                         'blenderSha256': blender_sha, 'blenderIdentity': identity(blender),
                         'files': {name: identity(target / name) for name in entries}}
            preflight_path = target / 'publication-runtime-preflight.json'
            preflight_path.write_text(json.dumps(preflight, sort_keys=True, separators=(',', ':')))
            configs[label] = {'runtime': str(target), 'receipt': str(receipt_path),
                              'receiptSha256': receipt_sha, 'preflight': str(preflight_path),
                              'preflightSha256': sha(preflight_path)}
            print('verified ' + label, flush=True)
    config = {'runtimes': configs, 'blender': str(blender), 'blenderSha256': blender_sha,
              'python': str(python), 'repository': str(root), 'wslDistribution': distro,
              'provenance': {'cohortManifestSha256': export_sha, 'correctedRendererSha256': corrected_sha,
                             'historicalRendererSha256': original_sha,
                             'preflightMethod': 'Full SHA-256 at preparation; relevant SHA-256 and identities per case'}}
    draft = owned_root / 'runtime-map.json'
    draft.write_text(json.dumps(config, indent=2), encoding='utf-8')
    # A hard link installs a complete map atomically and refuses replacement.
    os.link(draft, map_path)
    return config


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--root', type=Path, default=ROOT, help='Repository checkout')
    parser.add_argument('--state', type=Path, help='Private output directory')
    parser.add_argument('--base-runtime', type=Path, help='Frozen replacement runtime root')
    parser.add_argument('--cohort-manifest', type=Path, help='Frozen historical cohort manifest')
    parser.add_argument('--corrected-renderer', type=Path, help='Pinned corrected render.py')
    parser.add_argument('--blender', type=Path, help='Pinned Linux Blender executable')
    parser.add_argument('--python', type=Path, help='Campaign Linux Python interpreter')
    parser.add_argument('--wsl-distribution', default='SOILIE-Review-20261206')
    args = parser.parse_args()
    root = args.root.resolve()
    build(root, args.state or root / '.codex/publication-render-20261209',
          args.base_runtime or root / '.codex/cohort-replacement-20261206/generation/runtime',
          args.cohort_manifest or root / '.codex/lead-developer-20261118T232713Z/export/cohort/manifest.json',
          args.blender or root / '.codex/tools/blender-3.6.23-linux-x64/blender',
          args.python or root / '.codex/campaign-env-20261023/bin/python',
          args.corrected_renderer or root / 'modules/render.py', args.wsl_distribution)
    return 0


if __name__ == '__main__':
    raise SystemExit(main())

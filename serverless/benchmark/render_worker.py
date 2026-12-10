"""Render and validate one frozen SOILIE member in a new private work directory.

The caller supplies a trusted, already verified case JSON. For corrected rooms,
``expectedStages`` must include the corrected final snapshot and may include
other corrected stages; ``correction`` identifies its separately verified
source. An optional ``inputs`` is the exact prepared Blender input, not a
replacement generated from a fresh random selection. The worker does not fetch,
publish, or alter frozen source artifacts.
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
import time

from serverless.benchmark.render_bundle import validate_render_bundle
from serverless.common.model_runtime import (
    animate_model_output, generate_model_inputs_with_diagnostics,
)
from serverless.common.object_counts import validate_selection

STAGES = {'beforeSeparation', 'afterSeparation', 'final'}


def sha256(path):
    digest = hashlib.sha256()
    with Path(path).open('rb') as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b''):
            digest.update(block)
    return digest.hexdigest()


def verify_runtime(runtime, receipt_path, receipt_sha, blender, blender_sha):
    runtime, receipt_path, blender = map(Path, (runtime, receipt_path, blender))
    if sha256(receipt_path) != receipt_sha or sha256(blender) != blender_sha:
        raise ValueError('Runtime receipt or Blender binary checksum differs')
    receipt = json.loads(receipt_path.read_text(encoding='utf-8'))
    files = receipt['files']
    if not files or 'modules/render.py' not in files:
        raise ValueError('Incomplete runtime receipt')
    for relative, expected in files.items():
        relative_path = Path(relative)
        if relative_path.is_absolute() or '..' in relative_path.parts:
            raise ValueError('Invalid runtime file: ' + relative)
        path = runtime / relative_path
        if not path.is_file():
            raise ValueError('Invalid runtime file: ' + relative)
        if path.stat().st_size != expected['bytes'] or sha256(path) != expected['sha256']:
            raise ValueError('Runtime file checksum differs: ' + relative)
    return receipt


def file_identity(path):
    stat = Path(path).stat()
    return [stat.st_dev, stat.st_ino, stat.st_size, stat.st_mtime_ns, stat.st_ctime_ns]


def verify_preflight(runtime, receipt_path, receipt_sha, blender, blender_sha, preflight_path,
                     preflight_sha=None, selected_assets=()):
    """Recheck executable inputs and selected meshes after full corpus preflight."""
    if preflight_sha is not None and sha256(preflight_path) != preflight_sha:
        raise ValueError('Preflight checksum differs')
    state = json.loads(Path(preflight_path).read_text(encoding='utf-8'))
    receipt = json.loads(Path(receipt_path).read_text(encoding='utf-8'))
    if (sha256(receipt_path) != receipt_sha or state['receiptSha256'] != receipt_sha
            or state['blenderSha256'] != blender_sha
            or state['blenderIdentity'] != file_identity(blender)
            or sha256(blender) != blender_sha):
        raise ValueError('Preflight receipt or Blender identity differs')
    if set(state['files']) != set(receipt['files']):
        raise ValueError('Preflight file set differs')
    required_assets = {'assets/' + re.sub(r'\.\d+$', '', name) + '.obj'
                       for name in selected_assets}
    if not required_assets <= state['files'].keys():
        raise ValueError('Selected mesh missing from runtime receipt')
    for name, identity in state['files'].items():
        relative = Path(name)
        if relative.is_absolute() or '..' in relative.parts:
            raise ValueError('Invalid runtime file: ' + name)
        if file_identity(Path(runtime) / relative) != identity:
            raise ValueError('Runtime changed after preflight: ' + name)
        if (not name.startswith('assets/') or not name.endswith('.obj') or name in required_assets):
            if sha256(Path(runtime) / relative) != receipt['files'][name]['sha256']:
                raise ValueError('Runtime checksum changed after preflight: ' + name)
    return receipt


def prepare_case(case):
    native = case['native']
    request, selection = case['request'], case['selection']
    if native['request'] != request or native['selection'] != selection or native['status'] != 'complete':
        raise ValueError('Request or selected objects differ from frozen native artifact')
    corrected = case.get('correction')
    if corrected:
        expected = case['expectedStages']
        if not isinstance(corrected, dict) or not corrected.get('sha256'):
            raise ValueError('Corrected run needs its frozen source checksum')
        if 'final' not in expected or set(expected) - STAGES:
            raise ValueError('Corrected run needs a final snapshot and valid stage names')
    else:
        if 'expectedStages' in case or 'inputs' in case:
            raise ValueError('Explicit stages or inputs require identified correction')
        expected = native['stages']
        if set(expected) != STAGES:
            raise ValueError('Native artifact lacks placement stages')
    return expected


def parse_render_result(log):
    records = []
    for line in log.splitlines():
        if line.startswith('{"status":'):
            records.append(json.loads(line))
    if len(records) != 1 or records[0].get('status') != 'success':
        raise ValueError('Expected one successful native render result')
    return records[0]


def run_blender(command, work, log, *, publication_lock_fds=()):
    """Keep explicitly supplied publication ownership locks alive in Blender.

    A surviving Blender must still exclude replacement publication controllers
    if its Python worker exits. Other callers retain the usual subprocess FD
    isolation; only descriptors named by the publication controller are passed.
    """
    options = {}
    if publication_lock_fds:
        fds = tuple(publication_lock_fds)
        if (os.name != 'posix' or len(set(fds)) != len(fds)
                or any(type(fd) is not int or fd < 3 for fd in fds)):
            raise ValueError('Expected unique POSIX publication lock descriptors')
        for fd in fds:
            os.fstat(fd)  # Reject a missing inherited lock before starting Blender.
        options['pass_fds'] = fds
    return subprocess.run(command, cwd=work, stdout=log, stderr=subprocess.STDOUT,
                          check=False, **options)


def run(case, runtime, receipt, receipt_sha, blender, blender_sha, work, *, threads=1,
        preflight=None, preflight_sha=None, publication_lock_fds=()):
    if os.environ.get('PYTHONHASHSEED') != '0':
        raise ValueError('Start worker with PYTHONHASHSEED=0')
    if os.environ.get('SOILIE_ROOM_REQUEST'):
        raise ValueError('Room-fit extension must be disabled')
    if threads < 1:
        raise ValueError('Expected positive Blender thread count')
    runtime, blender, work = Path(runtime).resolve(), Path(blender).resolve(), Path(work).resolve()
    expected = prepare_case(case)
    if preflight and not preflight_sha:
        raise ValueError('Preflight must have a pinned checksum')
    selected_assets = [row['asset'] for row in expected['final']['objects']]
    provenance = (verify_preflight(runtime, receipt, receipt_sha, blender, blender_sha,
                                   preflight, preflight_sha, selected_assets)
                  if preflight else verify_runtime(runtime, receipt, receipt_sha, blender, blender_sha))
    renderer_sha = provenance['files']['modules/render.py']['sha256']
    if case.get('correction') and case['correction']['rendererSha256'] != renderer_sha:
        raise ValueError('Correction identifies a different renderer')
    work.mkdir(parents=False, exist_ok=False)
    started = time.perf_counter()
    selection = case['selection']
    validate_selection(case['request'], selection)
    if 'inputs' in case:
        inputs, diagnostics = case['inputs'], []
        input_source = 'frozen-correction'
    else:
        inputs, diagnostics = generate_model_inputs_with_diagnostics(runtime, selection, case['request']['seed'])
        input_source = 'regenerated-once'
    input_seconds = time.perf_counter() - started
    (work / 'input.json').write_text(json.dumps(inputs), encoding='utf-8')
    (work / 'expected.json').write_text(json.dumps(expected), encoding='utf-8')
    for name in ('assets', 'modules', 'data', 'suggested_setup.blend'):
        (work / name).symlink_to(runtime / name, target_is_directory=name != 'suggested_setup.blend')
    (work / 'output').mkdir()
    helper = Path(__file__).with_name('render_worker_blender.py').resolve()
    command = [str(blender), '--background', 'suggested_setup.blend', '--threads', str(threads),
               '--python-exit-code', '2', '--python', str(helper), '--',
               '--input', str(work / 'input.json'), '--expected', str(work / 'expected.json'),
               '--capture', str(work / 'capture.json'), '--seed', str(case['request']['seed'])]
    began = time.perf_counter()
    with (work / 'blender.log').open('w', encoding='utf-8') as log:
        result = run_blender(command, work, log, publication_lock_fds=publication_lock_fds)
    blender_seconds = time.perf_counter() - began
    if result.returncode:
        raise RuntimeError(f'Blender exited {result.returncode}; see private blender.log')
    capture = json.loads((work / 'capture.json').read_text(encoding='utf-8'))
    render = parse_render_result((work / 'blender.log').read_text(encoding='utf-8', errors='replace'))
    output = Path(render['path']).resolve()
    if not output.is_relative_to((work / 'output').resolve()) or not output.is_dir():
        raise ValueError('Renderer output path is outside the isolated work directory')
    stem = render['filename']
    if Path(stem).name != stem:
        raise ValueError('Invalid renderer filename')
    import pandas as pd
    began = time.perf_counter()
    pd.DataFrame.from_dict(render['data']).to_csv(output / (stem + '.csv'), index=False)
    animate_model_output(runtime, stem, output)
    export_seconds = time.perf_counter() - began
    validation = validate_render_bundle(output, expected['final'], geometry_proof=capture['stages']['final'])
    if preflight:
        verify_preflight(runtime, receipt, receipt_sha, blender, blender_sha, preflight,
                         preflight_sha, selected_assets)
    receipt_document = {
        'schemaVersion': 1, 'request': case['request'], 'selection': selection,
        'inputSource': input_source, 'correction': case.get('correction'),
        'runtimeReceiptSha256': receipt_sha, 'blenderSha256': blender_sha,
        'runtimeVerification': 'pinned-preflight-and-selected-input-sha256' if preflight else 'full-sha256',
        'preflightSha256': preflight_sha, 'rendererSha256': renderer_sha,
        'captureObserverSha256': sha256(Path(__file__).with_name('capture_model.py')),
        'runtimeVersion': provenance.get('version'), 'helperSha256': sha256(helper),
        'inputSha256': sha256(work / 'input.json'), 'expectedSha256': sha256(work / 'expected.json'),
        'captureSha256': sha256(work / 'capture.json'), 'output': str(output),
        'comparedStages': capture['comparedStages'], 'validation': validation,
        'timingSeconds': {'input': input_seconds, 'blender': blender_seconds,
                          'preRender': capture['preRenderSeconds'], 'csvAndGif': export_seconds},
        'alignmentDiagnostics': diagnostics,
    }
    (work / 'receipt.json').write_text(json.dumps(receipt_document, indent=2), encoding='utf-8')
    return receipt_document


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for arg in ('case', 'runtime', 'receipt', 'blender', 'work'):
        parser.add_argument('--' + arg, type=Path, required=True)
    parser.add_argument('--receipt-sha256', required=True)
    parser.add_argument('--blender-sha256', required=True)
    parser.add_argument('--threads', type=int, default=1)
    parser.add_argument('--preflight', type=Path, help='Trusted SHA-verified runtime preflight')
    parser.add_argument('--preflight-sha256', help='Pinned preflight checksum')
    parser.add_argument('--publication-lock-fd', type=int, action='append', default=[],
                        help='Explicit inherited publication ownership lock; repeat for each controller')
    args = parser.parse_args()
    case = json.loads(args.case.read_text(encoding='utf-8'))
    result = run(case, args.runtime, args.receipt, args.receipt_sha256,
                 args.blender, args.blender_sha256, args.work,
                 threads=args.threads, preflight=args.preflight, preflight_sha=args.preflight_sha256,
                 publication_lock_fds=tuple(args.publication_lock_fd))
    print(json.dumps(result))


if __name__ == '__main__':
    main()

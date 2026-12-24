"""Private, placement-only Lambda adapter for the unchanged benchmark worker.

No queue, public API or model fallback. A finite client-owned request manifest
controls invocation count; artifacts go to a private temporary bucket.
"""
from __future__ import annotations

from datetime import datetime, UTC
from functools import lru_cache
import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import time


def request_document(event):
    if set(event) != {'seed', 'objectCount', 'roomType'}:
        raise ValueError('Expected roomType, seed and requested object count')
    if event['roomType'] not in ('bedroom', 'living_room'):
        raise ValueError('Only bedroom and living_room are in this campaign')
    if type(event['seed']) is not int or not 0 <= event['seed'] < 2**32:
        raise ValueError('Invalid seed')
    if type(event['objectCount']) is not int or not 3 <= event['objectCount'] <= 8:
        raise ValueError('Invalid requested object count')
    return {'mode': 'room_type', 'roomType': event['roomType'], 'seed': event['seed'],
            'objectCount': event['objectCount'], 'allowDuplicates': True,
            'sameObjectsAcrossScenes': True}


def corrected_benchmark_manifest(base, provenance):
    """Bind the sole replaced inherited asset while preserving every other row."""
    required = {'data/object_colors.csv', 'data/object_colors.npz',
                'data/object_colors.receipt.json',
                'assets/entrance/hotel-corridor-door-wall.glb',
                'assets/entrance/interior-door-wall-2-m.glb',
                'assets/entrance/wooden-interior-door.glb', 'assets/entrance/sources.json'}
    if not required <= provenance['files'].keys():
        raise RuntimeError('Corrected research inputs missing from runtime provenance')
    rows = [dict(row) for row in base['files']]
    rgb_rows = [row for row in rows if row['path'] == 'data/object_colors.csv']
    if len(rgb_rows) != 1:
        raise RuntimeError('Expected exactly one base RGB manifest entry')
    current = provenance['files']['data/object_colors.csv']
    rgb_rows[0].update(bytes=current['bytes'], sha256=current['sha256'])
    return {**base, 'files': rows}


@lru_cache(maxsize=1)
def verify_build_inputs():
    """Check every inherited asset and copied model input in the derived image."""
    from serverless.compiler.runtime_assets import verify, checksum
    runtime = Path(os.environ['SOILIE_RUNTIME_DIR'])
    manifest = Path('/var/task/serverless/runtime-assets.json')
    provenance = json.loads((runtime/'model-provenance.json').read_text())
    # The original hydration manifest describes the immutable base. Its old
    # RGB CSV is the one intentionally replaced input; every other inherited
    # manifest row retains its original byte checks.
    verify(runtime, corrected_benchmark_manifest(json.loads(manifest.read_text()), provenance))
    from modules.color_sampling import compact_palette_if_present
    if compact_palette_if_present(runtime/'data/object_colors.npz') is None:
        raise RuntimeError('Corrected compact RGB distribution is missing')
    for relative, expected in provenance['files'].items():
        path = runtime/relative
        if not path.resolve().is_relative_to(runtime.resolve()) or checksum(path) != expected['sha256']:
            raise RuntimeError('Pinned runtime differs: '+relative)
    return provenance


@lru_cache(maxsize=1)
def verified_provenance():
    # Lambda mounts the digest-pinned image read-only. Rehashing 2 GiB of assets
    # in every cold environment forces unnecessary remote image-page reads.
    # The Docker build validates every byte; here verify its small attestation.
    raw = (Path(os.environ['SOILIE_RUNTIME_DIR'])/'model-provenance.json').read_bytes()
    expected = Path('/var/task/benchmark-inputs.sha256').read_text().strip()
    if hashlib.sha256(raw).hexdigest() != expected:
        raise RuntimeError('Immutable image input attestation differs')
    return json.loads(raw)



def archive_checkpoint(work,upload,request,allowed_host):
    """Archive the actual placed native scene, not a planned rerender."""
    import zipfile
    from serverless.cloud_benchmark.r2_direct_contract import upload_exact
    required=('placed-scene.blend','placed-scene.json','request.json','selection.json','input.json','capture.json','worker.json','process.log')
    if (work/'checkpoint-restore.json').is_file():required+=('checkpoint-restore.json','checkpoint-restore.log')
    files=[work/name for name in required]
    if not all(p.is_file() and not p.is_symlink() and p.stat().st_size>0 for p in files):
        raise RuntimeError('Incomplete actual native placed-scene checkpoint')
    manifest=[]; archive=work/'placed-scene-checkpoint.zip'
    with zipfile.ZipFile(archive,'w',compression=zipfile.ZIP_DEFLATED,compresslevel=3) as z:
        for path in files:
            rel=path.relative_to(work).as_posix(); digest=hashlib.sha256()
            with path.open('rb') as f:
                for chunk in iter(lambda:f.read(1024*1024),b''):digest.update(chunk)
            manifest.append({'file':rel,'sha256':digest.hexdigest(),'bytes':path.stat().st_size}); z.write(path,rel)
        z.writestr('bundle-manifest.json',json.dumps(manifest,separators=(',',':')))
    # Read the bounded archive into memory; no durable local workstation storage.
    raw=archive.read_bytes(); key=upload_exact(upload,request,raw,allowed_host=allowed_host,kind='render')
    return {'key':key,'sha256':hashlib.sha256(raw).hexdigest(),'bytes':len(raw),'files':manifest}

def lambda_handler(event, context):
    import boto3
    direct=os.environ.get('BENCHMARK_DIRECT_R2')=='1'
    if direct and 'visualShard' in event:
        from serverless.cloud_benchmark.visual_shard import run_visual_shard
        verified_provenance()
        return run_visual_shard(event,context,os.environ['SOILIE_RUNTIME_DIR'],os.environ['BENCHMARK_R2_HOST'])
    upload=None; render_upload=None; qualification=None
    if direct:
        if set(event) not in ({'seed','roomType','objectCount','upload'},{'seed','roomType','objectCount','upload','qualificationMode'},{'seed','roomType','objectCount','upload','qualificationMode','renderUpload'},{'seed','roomType','objectCount','upload','renderUpload','expectedInventory','renderCriteria'}):raise ValueError('Direct benchmark requires scoped result upload')
        qualification=event.get('qualificationMode')
        if qualification not in (None,'observer-layout','observer-checkpoint'):raise ValueError('Invalid qualification mode')
        request=request_document({k:event[k] for k in ('seed','roomType','objectCount')})
        upload=event['upload']
        from serverless.cloud_benchmark.r2_direct_contract import validate_upload
        validate_upload(upload,request,os.environ['BENCHMARK_R2_HOST'])
        render_upload=event.get('renderUpload')
        if render_upload is not None:
            validate_upload(render_upload,request,os.environ['BENCHMARK_R2_HOST'],kind='render')
            if render_upload['key']!=upload['key'].removesuffix('.json')+'.zip':raise ValueError('Render archive must bind the same attempt')
            if qualification!='observer-checkpoint':
                from serverless.benchmark.review_render_candidates import validate
                criteria=validate(event['renderCriteria'])
                if criteria['roomType']!=request['roomType']:raise ValueError('Render criteria room mismatch')
                expected=event.get('expectedInventory')
                if not isinstance(expected,list) or not expected or any(not isinstance(x,str) for x in expected):raise ValueError('Frozen exact render candidate inventory required')
        if qualification=='observer-checkpoint' and render_upload is None:raise ValueError('Checkpoint qualifier requires scoped native output')
    else:
        request = request_document(event)
    provenance = verified_provenance()
    runtime = Path(os.environ['SOILIE_RUNTIME_DIR'])
    identity = 'soilie-'+request['roomType']+'-'+str(request['seed'])
    # Bind even a watchdog failure to its exact request before creating scene
    # files; recovery must not guess which concurrent invocation a REPORT names.
    print(json.dumps({'scene': identity, 'stage': 'placing',
                      'awsRequestId': context.aws_request_id,
                      'functionVersion': context.function_version,
                      'request': {key: event[key] for key in ('seed', 'roomType', 'objectCount')}}),
          flush=True)
    row = {'id': identity, 'request': request, 'status': 'failed',
           'startedAt': datetime.now(UTC).isoformat(),
           'implementation': {'modelVersion': provenance['version'],
                              'sourceCommit': provenance['baselineCommit'],
                              'renderSha256': provenance['files']['modules/render.py']['sha256']},
           'execution': {'platform': 'AWS Lambda x86_64', 'memoryMB': context.memory_limit_in_mb,
                         'blenderThreads': 1, 'pythonVersion': sys.version.split()[0],
                         'timingScope': 'cloud placement; not local serial timing'}}
    scratch = Path('/tmp/.codex')
    scratch.mkdir(exist_ok=True)
    with tempfile.TemporaryDirectory(dir=scratch, prefix='room-') as directory:
        work = Path(directory)
        (work/'request.json').write_text(json.dumps(request))
        command = [sys.executable, '-m', 'serverless.cloud_benchmark.worker', '--worker',
                   '--work', str(work), '--runtime', str(runtime),
                   '--blender', os.environ['BLENDER_PATH'], '--blender-threads', '1',
                   '--support', '--solid-mesh-overlap']
        if render_upload is not None: command.append('--full')
        environment = os.environ.copy()
        environment.pop('SOILIE_ROOM_REQUEST', None)
        environment['PYTHONHASHSEED'] = '0'
        environment.pop('SOILIE_REVIEW_RENDER_CRITERIA',None)
        environment.pop('SOILIE_CAPTURE_CHECKPOINT',None)
        if render_upload is not None:
            environment['SOILIE_CAPTURE_CHECKPOINT']='1'
            if qualification!='observer-checkpoint':environment['SOILIE_REVIEW_RENDER_CRITERIA']=json.dumps(criteria,separators=(',',':'))
        # Blender also consults PWD when resolving its startup .blend. Lambda
        # inherits /var/task even for a subprocess with a different cwd.
        environment['PWD'] = str(work)
        # Observer helpers import the tracked model package as well as the
        # adapter. These have separate roots in the image, unlike a checkout.
        environment['PYTHONPATH'] = os.pathsep.join(('/var/task',str(runtime)))
        started = time.perf_counter()
        if direct: environment['SOILIE_BENCHMARK_START_NS']=str(time.perf_counter_ns())
        with (work/'process.log').open('wb') as output:
            process = subprocess.Popen(command, cwd=work, env=environment,
                                       stdout=output, stderr=subprocess.STDOUT, start_new_session=True)
            try:
                # Leave time to persist a failed attempt before Lambda's watchdog.
                limit=max(1, min(900, context.get_remaining_time_in_millis()/1000-20))
                if os.environ.get('SOILIE_NATIVE_STAGE_DIAGNOSTIC')=='1':
                    deadline=time.monotonic()+limit
                    position=0
                    with (work/'process.log').open('rb') as trace:
                        while True:
                            trace.seek(position)
                            for line in trace:
                                if not line.endswith(b'\n'):break
                                position=trace.tell()
                                if line.startswith(b'SOILIE_NATIVE_STAGE '):
                                    print(line.decode(errors='replace').strip(),flush=True)
                            if process.poll() is not None:break
                            if time.monotonic()>=deadline:raise subprocess.TimeoutExpired(command,limit)
                            time.sleep(.25)
                else:
                    process.wait(timeout=limit)
                if process.returncode:
                    row['errorCode'] = 'GENERATION_FAILED'
                elif not all((work/name).is_file() for name in ('capture.json','worker.json')):
                    row['errorCode'] = 'MISSING_NATIVE_CAPTURE'
                else:
                    row.update(json.loads((work/'capture.json').read_text()))
                    row.update(json.loads((work/'worker.json').read_text()))
                    row['status'] = 'complete'
                    for stage in row['stages'].values():
                        stage.update(id=identity, model='soilie', roomType=request['roomType'])
            except subprocess.TimeoutExpired:
                from serverless.benchmark.run_batch import terminate_tree
                terminate_tree(process)
                row['errorCode'] = 'TIMEOUT'
            finally:
                if process.poll() is None:
                    from serverless.benchmark.run_batch import terminate_tree
                    terminate_tree(process)
        total_worker_wall = time.perf_counter()-started
        row['wallSeconds'] = total_worker_wall
        row['generationSeconds'] = row['wallSeconds']-row.get('observationSeconds', 0)
        if direct and row['status']=='complete':
            row['workerWallSeconds']=total_worker_wall
            row['wallSeconds']=row['generationBoundaryWallSeconds']
            row['generationSeconds']=row['generationBoundarySeconds']
            if row['generationSeconds']<0 or row['wallSeconds']>total_worker_wall+.1:raise RuntimeError('Invalid placement boundary')
        from serverless.benchmark.run_batch import retain_execution_log
        row['executionLog'] = retain_execution_log(work/'process.log')
        logs = (work/'process.log').read_text(errors='replace')
        row['collisionRecoveryActivated'] = 'Object-aware collision recovery activated' in logs
        row['collisionRecoveryMoves'] = logs.count('---| Object-aware move')
        row['boundaryContainmentActivated'] = 'Room containment repair activated' in logs
        if (work/'selection.json').exists():
            row['selection'] = json.loads((work/'selection.json').read_text())['objects']
        if direct and render_upload is not None and row['status']=='complete':
            if qualification=='observer-checkpoint':
                # Qualify actual reload independently in Lambda; no rendering and
                # no model placement. The generation timer already stopped.
                restore_command=[os.environ['BLENDER_PATH'],'--background',str(work/'placed-scene.blend'),
                                 '--threads','1','--python-exit-code','2','--python',
                                 str(Path('/var/task/serverless/benchmark/render_checkpoint.py')),
                                 '--','--checkpoint-dir',str(work),'--verify-only']
                try:
                    with (work/'checkpoint-restore.log').open('wb') as log:
                        subprocess.run(restore_command,cwd=work,env=environment,stdout=log,stderr=subprocess.STDOUT,
                                       timeout=max(1,min(120,context.get_remaining_time_in_millis()/1000-20)),check=True)
                    restore=json.loads((work/'checkpoint-restore.json').read_bytes())
                    if restore.get('exactNativeGeometryRestored') is not True:raise RuntimeError('Native checkpoint restore failed')
                except (subprocess.CalledProcessError,subprocess.TimeoutExpired,RuntimeError,ValueError,OSError) as error:
                    # Preserve the real placed scene even if its independent
                    # readback failed. The qualification gate still refuses it.
                    restore={'exactNativeGeometryRestored':False,'errorType':type(error).__name__,
                             'diagnosticTail':(work/'checkpoint-restore.log').read_text(errors='replace')[-1800:]}
                    (work/'checkpoint-restore.json').write_text(json.dumps(restore,separators=(',',':')))
                row['checkpointRestore']=restore
                row['renderCheckpoint']=archive_checkpoint(work,render_upload,request,os.environ['BENCHMARK_R2_HOST'])
            else:
                if row.get('selection')!=event['expectedInventory']:raise RuntimeError('Selected render inventory changed from frozen preflight')
                from serverless.benchmark.review_render_candidates import eligible,decisions_equivalent
                decision=eligible(row['stages']['final'],criteria)
                observed=row.get('reviewRenderDecision')
                if not decisions_equivalent(observed,decision):
                    print(json.dumps({'candidateDecisionDisagreement':{'capture':observed,'host':decision}},separators=(',',':')),flush=True)
                    raise RuntimeError('Candidate matching decision differs')
                if decision['eligible']:row['renderCheckpoint']=archive_checkpoint(work,render_upload,request,os.environ['BENCHMARK_R2_HOST'])
        if row['status'] != 'complete':
            trace = logs.find('Traceback')
            row['errorTrace'] = logs[trace:trace+2400] if trace >= 0 else ''
            row['errorTail'] = logs[-1200:]
    if direct:
        row['awsRequestId']=context.aws_request_id
        row['functionVersion']=context.function_version
        row['qualificationMode']=qualification
    raw = json.dumps(row, separators=(',', ':')).encode()
    digest = hashlib.sha256(raw).hexdigest()
    if direct:
        from serverless.cloud_benchmark.r2_direct_contract import upload_exact
        key=upload_exact(upload,request,raw,allowed_host=os.environ['BENCHMARK_R2_HOST'])
    else:
        # Historical S3 protocol remains available only to its original stacks.
        key = 'attempts/'+identity+'/'+context.aws_request_id+'.json'
        boto3.client('s3').put_object(Bucket=os.environ['RESULT_BUCKET'], Key=key,
                                    Body=raw, ContentType='application/json', ServerSideEncryption='AES256',
                                    Metadata={'sha256': digest})
    print(json.dumps({'scene': identity, 'status': row['status'],
                      'generationSeconds': row['generationSeconds'], 'errorCode': row.get('errorCode')}))
    return {'key': key, 'sha256': digest, 'status': row['status'],
            'generationSeconds': row['generationSeconds'], 'wallSeconds': row['wallSeconds']}

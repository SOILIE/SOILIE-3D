"""Regenerate only missing native doorway cases using the pinned original solver.

Candidate acceptance is predeclared: exact room type and comparable semantic
inventory, nonempty native door-cutter membership, and saved cutter positions.
No review scores, object overlap scores or doorway quality select candidates.
Original seed is tried first; later candidate seeds are disjoint deterministic
retries. Each attempt is retained; previous study scenes are never overwritten.
"""
import argparse, concurrent.futures, hashlib, json, os, subprocess, sys
from pathlib import Path
from serverless.benchmark.infinigen_task import COMMIT
from serverless.cloud_benchmark.front_infinigen_native import BlendObjects
from serverless.benchmark.entrance_evidence import match_native_cutters
from serverless.benchmark.stimuli import semantic_signature


def file_sha(path):
    h=hashlib.sha256()
    with path.open('rb') as f:
        for block in iter(lambda:f.read(1024*1024),b''):h.update(block)
    return h.hexdigest()


def write(path,value):
    temp=path.with_suffix('.partial');temp.write_text(json.dumps(value,sort_keys=True,indent=2),encoding='utf-8');temp.replace(path)


def run_case(row,args,ordinal):
    root=args.output/row['originalSceneId'];root.mkdir(parents=True,exist_ok=True)
    final=root/'verified-replacement.json'
    if final.exists():return json.loads(final.read_bytes())
    room=row['roomType']; offset_flag='--bedroom-seed-offset' if room=='bedroom' else '--living-room-seed-offset'
    for attempt in range(args.max_candidates):
        seed=row['seed'] if attempt==0 else 0x40000000+ordinal*1000+attempt
        work=root/f'attempt-{attempt:03d}'; work.mkdir(exist_ok=True)
        checkpoint=work/f'attempt-{room}-000.json'; native_dir=work/f'scene-{room}-000'; rejection=work/'door-replacement-rejection.json'
        if rejection.exists():continue
        command=[sys.executable,'-m','serverless.benchmark.run_infinigen','--repository',str(args.infinigen),'--site-packages',str(args.site_packages),'--blender',str(args.blender),'--output',str(work),'--per-room','1','--room-types',room,'--profile','controlled-six-fast','--object-count','6','--max-attempts','1','--blender-threads',str(args.threads),'--timeout',str(args.timeout),offset_flag,str(seed if room=='bedroom' else seed-100)]
        if not checkpoint.exists():
            with (work/'controller.log').open('wb') as log:
                result=subprocess.run(command,cwd=args.repository,stdout=log,stderr=subprocess.STDOUT)
            if result.returncode:raise RuntimeError(f'{row["originalSceneId"]}: generation runner failed, see {work}')
        record=json.loads(checkpoint.read_bytes())
        if record.get('status')!='complete':
            log_path=native_dir/'process.log'
            detail=log_path.read_text(encoding='utf-8',errors='replace') if log_path.exists() else ''
            if any(marker in detail for marker in ('which is not supported. Please use', 'ModuleNotFoundError:', 'error while loading shared libraries:', 'ImportError: lib', 'No space left on device')):
                raise RuntimeError(f'{row["originalSceneId"]}: infrastructure failure; original candidate is not rejected: {log_path}')
            write(rejection,{'seed':seed,'reason':'native controlled inventory or generation unsuccessful','nativeStatus':record.get('errorCode')});continue
        state_path=native_dir/'solve_state.json';blend_path=native_dir/'scene.blend'
        scene_path=work/'export.json';new_id=f'controlled-infinigen-{room}-native-door-{seed:x}'
        if not scene_path.exists():
            env=os.environ.copy();env.update(PYTHONPATH=str(args.site_packages)+os.pathsep+str(args.infinigen)+os.pathsep+str(args.repository),PYTHONHASHSEED='0')
            export=[str(args.blender),'--background',str(blend_path),'--threads',str(args.threads),'--python-use-system-env','--python-exit-code','2','--python',str(args.repository/'serverless/benchmark/export_infinigen.py'),'--','--state',str(state_path),'--room-type',room,'--id',new_id,'--output',str(scene_path)]
            with (work/'export.log').open('wb') as log: result=subprocess.run(export,cwd=args.infinigen,env=env,stdout=log,stderr=subprocess.STDOUT,timeout=args.timeout)
            if result.returncode:raise RuntimeError(f'{row["originalSceneId"]}: native export error, see {work}')
        scene=json.loads(scene_path.read_bytes());scene['model']='infinigen_controlled';scene['provenance'].update(commit=COMMIT,blendSha256=file_sha(blend_path),controlledObjectCount=6)
        if dict(semantic_signature(scene))!=row['originalSemanticSignature']:
            write(rejection,{'seed':seed,'reason':'comparison inventory differs','observedSignature':dict(semantic_signature(scene))});continue
        state=json.loads(state_path.read_bytes())['objs'];native=BlendObjects(blend_path.read_bytes());doors=match_native_cutters(scene,state,native.objects())
        all_doors=doors['matched']+doors['unmatchedNative']
        if not all_doors or any('nativeCenterM' not in door for door in all_doors):
            write(rejection,{'seed':seed,'reason':'native doorway location not fully captured'});continue
        native_record={'status':'verified-native','sceneId':new_id,'roomId':scene['provenance']['roomId'],'stateSha256':file_sha(state_path),'blendSha256':file_sha(blend_path),**doors}
        result={'status':'verified','originalSceneId':row['originalSceneId'],'pairId':row['pairId'],'soilieScene':row['soilieScene'],'newSceneId':new_id,'seed':seed,'attempt':attempt,'scene':scene,'nativeEntranceEvidence':native_record,'nativeSource':{'blend':str(blend_path),'state':str(state_path)},'generationSeconds':record['generationSeconds']}
        write(final,result);print(row['originalSceneId'],'verified replacement',new_id,'doors',len(all_doors),flush=True);return result
    raise RuntimeError(f'{row["originalSceneId"]}: deterministic candidate limit reached; preserve attempts')


def main():
    p=argparse.ArgumentParser(description=__doc__);p.add_argument('--plan',type=Path,required=True);p.add_argument('--repository',type=Path,required=True);p.add_argument('--infinigen',type=Path,required=True);p.add_argument('--site-packages',type=Path,required=True);p.add_argument('--blender',type=Path,required=True);p.add_argument('--output',type=Path,required=True);p.add_argument('--workers',type=int,default=2);p.add_argument('--threads',type=int,default=3);p.add_argument('--timeout',type=int,default=1800);p.add_argument('--max-candidates',type=int,default=8);args=p.parse_args()
    version=subprocess.run([str(args.blender),'--version'],capture_output=True,text=True,check=True).stdout.splitlines()[0]
    if version.strip()!='Blender 3.6.0':raise RuntimeError(f'Pinned Infinigen requires Blender 3.6.0, got {version}')
    rows=json.loads(args.plan.read_bytes())['rows'];assert len(rows)==13 and len({x['originalSceneId'] for x in rows})==13
    if args.workers<1 or args.threads<1 or args.max_candidates<1:raise ValueError('Positive bounded resources required')
    args.output.mkdir(parents=True,exist_ok=True); lock=args.output/'controller.lock'
    with lock.open('x') as f:f.write(str(os.getpid()))
    errors=[]
    try:
        with concurrent.futures.ThreadPoolExecutor(max_workers=args.workers) as pool:
            futures={pool.submit(run_case,row,args,i):row for i,row in enumerate(rows)}
            for future in concurrent.futures.as_completed(futures):
                try:future.result()
                except Exception as e:errors.append(str(e));print(str(e),flush=True)
    finally:lock.unlink()
    if errors:raise SystemExit('Some native cases need repair: '+str(errors))
    print('All 13 native replacements verified',flush=True)

if __name__=='__main__':main()

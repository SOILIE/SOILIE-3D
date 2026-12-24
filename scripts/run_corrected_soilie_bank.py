"""Generate the corrected SOILIE source bank from frozen requests, not old poses.

Persistent input preparation preserves the exact model RNG contract while
reusing only the immutable source palette cache. Each native Blender attempt is
independent and records all actual placement stages. Original inventory and
source seed are checked before any placement, and a missing doorway fails rather
than being scored as a completed room.
"""
import argparse,hashlib,json,os,subprocess,sys,time
from pathlib import Path
from serverless.common.model_runtime import select_model_objects,generate_model_inputs_with_diagnostics
from modules.color_sampling import compact_palette_if_present


def file_sha(p):
    h=hashlib.sha256()
    with p.open('rb') as f:
        for block in iter(lambda:f.read(1024*1024),b''):h.update(block)
    return h.hexdigest()


def write(path,obj):
    tmp=path.with_suffix('.partial');tmp.write_text(json.dumps(obj,sort_keys=True,separators=(',',':')),encoding='utf-8');tmp.replace(path)


def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('--repository',type=Path,required=True);p.add_argument('--source-map',type=Path,required=True)
    p.add_argument('--blender',type=Path,required=True);p.add_argument('--output',type=Path,required=True)
    p.add_argument('--start',type=int,default=0);p.add_argument('--stop',type=int,default=10000);p.add_argument('--stride',type=int,default=1)
    p.add_argument('--threads',type=int,default=2);p.add_argument('--timeout',type=int,default=1800)
    args=p.parse_args();repo=args.repository.resolve(); output=args.output.resolve(); output.mkdir(parents=True,exist_ok=True)
    if not 0<=args.start<args.stop<=10000 or args.stride<1:raise ValueError('Invalid finite source-bank shard')
    mapping=json.loads(args.source_map.read_bytes()); rows=mapping['rows'];assert len(rows)==10000
    receipt=json.loads((repo/'data/object_colors.receipt.json').read_bytes());assert receipt['frameCount']==864 and receipt['pixels']==159758540
    assert compact_palette_if_present(repo/'data/object_colors.npz') is not None
    source_map_sha=file_sha(args.source_map); commit=subprocess.check_output(['git','-C',str(repo),'rev-parse','HEAD'],text=True).strip()
    render_sha=file_sha(repo/'modules/render.py')
    meta={'schemaVersion':1,'sourceMapSha256':source_map_sha,'paletteSha256':receipt['sha256'],'packedPaletteSha256':receipt['packedSha256'],'sourceCommit':commit,'renderSha256':render_sha,'start':args.start,'stop':args.stop,'stride':args.stride}
    marker=output/'source-binding.json'
    if marker.exists():
        previous=json.loads(marker.read_bytes());assert previous==meta,'Research shard source changed; do not mix runs'
    else:write(marker,meta)
    lock=output/'generation.lock'
    with lock.open('x') as f:f.write(str(os.getpid()))
    env=os.environ.copy();env.pop('SOILIE_ROOM_REQUEST',None);env.update(PYTHONHASHSEED='0',OMP_NUM_THREADS='1',OPENBLAS_NUM_THREADS='1',MKL_NUM_THREADS='1',NUMEXPR_NUM_THREADS='1')
    try:
        for i in range(args.start,args.stop,args.stride):
            row=rows[i];assert row['attempt']==i; work=output/f'row-{i:05d}';work.mkdir(exist_ok=True); final=work/'result.json'
            if final.exists():continue
            started=time.perf_counter()
            try:
                request=row['request'];selection=select_model_objects(repo,request,0)
                if selection!=row['expectedSelection']:raise ValueError('Selected original inventory differs from frozen request')
                inputs,diagnostics=generate_model_inputs_with_diagnostics(repo,selection,row['seed']); input_path=work/'input.json';write(input_path,inputs)
                capture=work/'capture.json'; command=[str(args.blender),'--background',str(repo/'suggested_setup.blend'),'--threads',str(args.threads),'--python-exit-code','2','--python',str(repo/'serverless/benchmark/capture_model.py'),'--','--input',str(input_path),'--output',str(capture),'--seed',str(row['seed']),'--support','--solid-mesh-overlap']
                with (work/'generation.log').open('wb') as log:
                    proc=subprocess.run(command,cwd=repo,env=env,stdout=log,stderr=subprocess.STDOUT,timeout=args.timeout)
                if proc.returncode or not capture.exists():raise RuntimeError('Native Blender placement failed')
                doc=json.loads(capture.read_bytes());scene=doc['stages']['final'];
                if not scene['room'].get('entrances'):raise ValueError('No actual generated entrance captured')
                for stage in doc['stages'].values():stage.update(id=row['sourceSceneId'],model='soilie',roomType=row['roomType'])
                result={'status':'complete','attempt':i,'sourceSceneId':row['sourceSceneId'],'seed':row['seed'],'request':request,'selection':selection,'sourceBinding':meta,'capture':doc,'alignmentDiagnostics':diagnostics,'wallSeconds':time.perf_counter()-started}
                write(final,result);print(row['sourceSceneId'],'completed actual placement',i,flush=True)
            except Exception as exc:
                write(work/'failure.json',{'attempt':i,'sourceSceneId':row['sourceSceneId'],'reason':str(exc),'seed':row['seed']});print(row['sourceSceneId'],'failed',str(exc),flush=True)
    finally:lock.unlink()

if __name__=='__main__':main()

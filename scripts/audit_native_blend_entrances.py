"""Recover native door/entrance object positions from exact historical Blender saves.

The saved object names are established by Infinigen's cutter implementation.
Without archived solver relations room membership is explicitly geometric, not a
recovered semantic relation. Missing room membership is never invented.
"""
import argparse,gzip,io,json,os,re,struct
from pathlib import Path
import numpy as np
from shapely.geometry import Point
from serverless.benchmark.entrance_evidence import native_threshold_candidates
from serverless.benchmark.geometry import room_geometry
from serverless.cloud_benchmark.front_infinigen_native import BlendObjects
from serverless.cloud_benchmark.render_publication import pinned,sha,get
from serverless.cloud_benchmark.research_storage import ENDPOINT,r2_client

RECOVERY='private/retired-comparisons/20261022T230000Z/manifests/baseline-recovery.json'
BUCKET='soilie3d-private-staging'


def recover(scene,objects):
    geom=room_geometry(scene['room']); candidates=native_threshold_candidates(scene)
    out=[]
    for name,obj in sorted(objects.items()):
        if not re.fullmatch(r'(door|entrance)(\.\d+)?',name):continue
        center=np.asarray(obj['matrix'])[:3,3]
        point=Point(center[:2]);distance=geom.boundary.distance(point)
        if distance>.151:continue
        matches=[]
        for item in candidates:
            midpoint=np.asarray(item['threshold']).mean(0)-np.asarray(item['inwardNormal'])*item['halfWallDepthM']
            if np.linalg.norm(center[:2]-midpoint)<=.001:matches.append(item)
        result={'nativeObject':name,'kind':name.split('.')[0],'nativeCenterM':center.tolist(),
                'perimeterDistanceM':distance,'roomAssociation':'exact original cutter name and transform near original room perimeter; semantic relation not retained'}
        if len(matches)==1:
            result.update(threshold=matches[0]['threshold'],widthM=matches[0]['widthM'],
                          roomAssociation='exact saved cutter transform matches original room threshold; semantic relation not retained')
        out.append(result)
    return out


def main():
    p=argparse.ArgumentParser(description=__doc__);p.add_argument('--credentials',required=True);p.add_argument('--source-receipt',type=Path,required=True);p.add_argument('--output',type=Path,required=True);p.add_argument('--limit',type=int,default=240);a=p.parse_args()
    os.environ.update(SOILIE_R2_ENDPOINT=ENDPOINT,SOILIE_R2_CREDENTIAL_FILE=a.credentials)
    c=r2_client().client; source=json.loads(a.source_receipt.read_bytes())['source']; scenes={s['id']:s for s in json.loads(pinned(c,source))['scenes'] if s['model']=='infinigen_controlled'}
    manifest=json.loads(get(c,BUCKET,RECOVERY))['collections']; refs={x['id']:x['artifacts']['blenderScene']['privateRecovery'] for x in manifest['quantitativeRooms'] if x['id'] in scenes and 'blenderScene' in x['artifacts']}
    existing=json.loads(a.output.read_bytes()) if a.output.exists() else {}; n=0
    for scene_id,ref in sorted(refs.items()):
        if scene_id in existing:continue
        if n>=a.limit:break
        n+=1; expected=scenes[scene_id]['provenance']['blendSha256']; data=raw=None
        try:
            if ref['bytes']>128*1024**2:raise ValueError('compressed file exceeds bounded RAM limit')
            data=pinned(c,{'bucket':BUCKET,**ref})
            with gzip.GzipFile(fileobj=io.BytesIO(data)) as stream: raw=stream.read(512*1024**2+1)
            if len(raw)>512*1024**2:raise ValueError('native file exceeds bounded RAM limit')
            if sha(raw)!=expected:raise ValueError('archive is not the exact original native Blender file')
            findings=recover(scenes[scene_id],BlendObjects(raw).objects())
            existing[scene_id]={'status':'exact-native-blend','blendSha256':expected,'archiveSha256':ref['sha256'],'entrances':findings}
            print(scene_id,'native room-associated door positions',len(findings),flush=True)
        except (ValueError,KeyError,StopIteration,struct.error,EOFError) as exc:
            existing[scene_id]={'status':'unverified','reason':str(exc)};print(scene_id,'unverified',str(exc),flush=True)
        finally:
            tmp=a.output.with_suffix('.tmp');tmp.write_text(json.dumps(existing,sort_keys=True,indent=2),encoding='utf-8');tmp.replace(a.output)
        del data,raw
    print('Exact original Blender rooms:',sum(x['status']=='exact-native-blend' for x in existing.values()),'of',len(refs),flush=True)

if __name__=='__main__':main()

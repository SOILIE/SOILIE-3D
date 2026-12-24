"""Recover actual Infinigen semantic entrances from frozen native archive receipts.

Original generator state and saved Blender object transforms are joined to the
exact selected room. No synthetic entrances, score changes, or cloud writes.
Only small checksum-bound evidence is saved locally; originals remain in R2.
"""
import argparse, gzip, io, json, os, struct, tarfile
from pathlib import Path
from serverless.benchmark.entrance_evidence import match_native_cutters
from serverless.cloud_benchmark.front_infinigen_native import BlendObjects
from serverless.cloud_benchmark.render_publication import WORK, PREFIX, MANIFEST_SHA256, get, sha, pinned
from serverless.cloud_benchmark.research_storage import ENDPOINT, r2_client


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--credentials', required=True)
    parser.add_argument('--source-receipt',type=Path,required=True)
    parser.add_argument('--output',type=Path,required=True)
    args=parser.parse_args()
    os.environ.update(SOILIE_R2_ENDPOINT=ENDPOINT,SOILIE_R2_CREDENTIAL_FILE=args.credentials)
    client=r2_client().client
    source=json.loads(args.source_receipt.read_bytes())['source']
    scenes={s['id']:s for s in json.loads(pinned(client,source))['scenes'] if s['model']=='infinigen_controlled'}
    raw=get(client,WORK,PREFIX+'manifest.json'); assert sha(raw)==MANIFEST_SHA256
    manifest=json.loads(raw)
    rows=[json.loads(line) for line in gzip.decompress(pinned(client,manifest['indexes']['infinigen/rooms.jsonl.gz'])).splitlines()]
    assert len(scenes)==len(rows)==240
    existing=json.loads(args.output.read_bytes()) if args.output.exists() else {}
    for row in rows:
        scene_id=row['sceneId']; scene=scenes[scene_id]; ref=row.get('container',{}); member=row.get('member',{})
        if existing.get(scene_id,{}).get('status')=='verified-native':continue
        if row['kind']!='archive-member' or member.get('path')!='receipt/export.json' or ref.get('bytes',0)>128*1024**2:
            continue
        prov=scene['provenance']
        if not prov.get('stateSha256') or not prov.get('blendSha256'):continue
        data=None
        try:
            data=pinned(client,ref)
            with tarfile.open(fileobj=io.BytesIO(data),mode='r:gz') as archive:
                def read(name,expected):
                    info=archive.getmember(name)
                    if info.size>256*1024**2:raise ValueError('Native member exceeds bounded RAM budget')
                    body=archive.extractfile(info).read()
                    if sha(body)!=expected:raise ValueError('Native member checksum differs')
                    return body
                state=json.loads(read('native/solve_state.json',prov['stateSha256']))['objs']
                blend=BlendObjects(read('native/scene.blend',prov['blendSha256']))
                findings=match_native_cutters(scene,state,blend.objects())
            existing[scene_id]={'status':'verified-native','sceneId':scene_id,'roomId':prov['roomId'],
                'sourceSceneSha256':row['sceneSha256'],'archiveSha256':ref['sha256'],
                'stateSha256':prov['stateSha256'],'blendSha256':prov['blendSha256'],**findings}
            print(scene_id,'matched',len(findings['matched']),'position or tag only',len(findings['unmatchedNative']),flush=True)
        except (ValueError,KeyError,StopIteration,struct.error,tarfile.TarError) as exc:
            existing[scene_id]={'status':'unverified','sceneId':scene_id,'reason':str(exc)}
            print(scene_id,'unverified',str(exc),flush=True)
        finally:
            tmp=args.output.with_suffix('.tmp');tmp.write_text(json.dumps(existing,sort_keys=True,indent=2),encoding='utf-8');tmp.replace(args.output)
        del data
    print('Verified native room count:',sum(r['status']=='verified-native' for r in existing.values()),'of',len(scenes),flush=True)

if __name__=='__main__':main()

"""Exploratory window-side accessibility; not one of the six formal dimensions.

The eligible subset is determined from the final frozen primary matches only.
A room with no window is not flawed; missing native evidence is not absence.
"""
from collections import Counter
from copy import deepcopy
import hashlib, json, math
from pathlib import Path
import numpy as np
from serverless.cloud_benchmark.front_infinigen_native import BlendObjects
from serverless.benchmark.numbered_evidence import inventory
from serverless.benchmark.review_annotations import DARK_PRESENTATION_VERSION
from serverless.benchmark.stimuli import diagram,digest
from serverless.study import functional_rubric_v9 as primary

VERSION='native-window-exploratory-v1'
PROFILE='window_access'
WINDOW_LABELS={'window','opaque_window'}


def soilie_windows(scene):
    if (scene.get('model')!='soilie' or scene.get('units')!='m' or scene.get('stage')!='final'
            or scene.get('schemaVersion')!=2 or not scene.get('room',{}).get('entrances')
            or not isinstance(scene.get('objects'),list) or any('kind' not in item for item in scene['objects'])):
        raise ValueError('Window presence requires the complete corrected native final SOILIE capture')
    windows=[]
    for item in scene['objects']:
        if item.get('label','').lower() not in WINDOW_LABELS:continue
        if item['kind']!='architecture':raise ValueError('Window object lost its architectural classification')
        pts=np.asarray(item.get('corners'),float)
        if pts.shape!=(8,3) or not np.isfinite(pts).all():raise ValueError('Native SOILIE window has invalid saved geometry')
        windows.append({'nativeId':item['id'],'centerM':pts.mean(0).tolist()})
    return {'status':'verified-present' if windows else 'verified-absent','sceneId':scene['id'],'sceneSha256':digest(scene),'windows':windows,'source':'actual final SOILIE window/opaque_window geometry; not curtains or blinds'}


def native_infinigen_windows(scene,state_raw,blend_raw):
    """Require the exact selected native room and original saved semantic cutter transform."""
    p=scene.get('provenance',{}); ssha=hashlib.sha256(state_raw).hexdigest(); bsha=hashlib.sha256(blend_raw).hexdigest()
    if scene.get('model')!='infinigen_controlled' or scene.get('units')!='m' or not p.get('roomId') or p.get('stateSha256')!=ssha or p.get('blendSha256')!=bsha:
        raise ValueError('Window native state/blend must be exact original scene inputs')
    records=json.loads(state_raw)['objs']; objects=BlendObjects(blend_raw).objects(); found=[]; unresolved=[]
    if p['roomId'] not in records or 'Semantics(room)' not in records[p['roomId']].get('tags',[]):
        raise ValueError('Native state lacks the selected semantic room')
    for key,item in sorted(records.items()):
        if not {'Semantics(cutter)','Semantics(window)'}<=set(item.get('tags',[])):continue
        if p['roomId'] not in [r.get('target_name') for r in item.get('relations',[]) if r.get('relation',{}).get('relation_type')=='CutFrom']:continue
        obj=objects.get(item.get('obj'))
        if obj is None:unresolved.append(key);continue
        mat=np.asarray(obj['matrix'],float)
        if mat.shape!=(4,4) or not np.isfinite(mat).all():unresolved.append(key);continue
        found.append({'nativeId':key,'centerM':mat[:3,3].tolist()})
    return {'status':'unverified' if unresolved else 'verified-present' if found else 'verified-absent','sceneId':scene['id'],'roomId':p['roomId'],'sceneSha256':digest(scene),'stateSha256':ssha,'blendSha256':bsha,'windows':found,'unresolved':unresolved}


def _verified_baseline(scene,record):
    if record is None:return {'status':'unverified','windows':[]}
    p=scene.get('provenance',{}); status=record.get('status')
    if (scene.get('model')!='infinigen_controlled' or scene.get('units')!='m' or status not in ('verified-present','verified-absent','unverified') or record.get('sceneId')!=scene['id'] or record.get('roomId')!=p.get('roomId') or record.get('sceneSha256')!=digest(scene) or not p.get('stateSha256') or record.get('stateSha256')!=p['stateSha256'] or not p.get('blendSha256') or record.get('blendSha256')!=p['blendSha256']):
        raise ValueError('Native window record does not bind exact selected baseline geometry')
    windows=record.get('windows'); unresolved=record.get('unresolved')
    if not isinstance(windows,list) or not isinstance(unresolved,list) or (status=='verified-present' and (not windows or unresolved)) or (status=='verified-absent' and (windows or unresolved)):
        raise ValueError('Window evidence status conflicts with native membership')
    ids=[]
    for w in windows:
        center=np.asarray(w.get('centerM'),float);ids.append(w.get('nativeId'))
        if center.shape!=(3,) or not np.isfinite(center).all() or not ids[-1]:raise ValueError('Bad native window position')
    if len(ids)!=len(set(ids)):raise ValueError('Repeated native window record')
    return deepcopy(record)


def prompt():
    return '\n\n'.join((primary.OVERVIEW,
        'Separate exploratory window-side accessibility task (not one of the six formal dimensions). Both rooms in this packet have at least one verified native window. Teal open squares mark actual window positions in the plan; marker size is display only, not window width. Window centre heights are given as locations, not sill or handle heights.',
        'Consider the local usable space in front of each actual window. Does the furniture arrangement leave a reasonable approach to the window-side area, or does a substantial obstruction limit that area? Identify the relevant obstruction and consequence, not simply a nearby object. The evidence does not establish window opening mechanism, operability, exterior view, daylight, ventilation, egress, reachability of a latch or accessibility-code compliance. Do not treat windows as necessary for a room.',
        'More windows are neither automatically better nor worse. Consider severity and the actual usability of the window-side regions, not door count, window count, total number of defects, or a percentage of clear windows. A single unimpeded window can be as useful as several. If both rooms offer comparable window-side access, choose tie. Do not repeat the general accessibility, doorway accessibility, or whole-room activity score.',
        primary.previous.previous.READING,
        'Return one comparison (left/right/tie), one concise explanation for each room, and unresolved uncertainty.'))

RESPONSE_SCHEMA={'type':'object','additionalProperties':False,'properties':{'winner':{'enum':['left','right','tie']},'leftExplanation':{'type':'string','minLength':1},'rightExplanation':{'type':'string','minLength':1},'uncertainty':{'type':'array','items':{'type':'string'}}},'required':['winner','leftExplanation','rightExplanation','uncertainty']}


def prepare_campaign(pairs,scenes,native_records,output,expected_pairs=240):
    """Freeze all matched-pair dispositions before rendering an eligible packet."""
    output=Path(output);pairs=list(pairs)
    if output.exists() or len(pairs)!=expected_pairs or expected_pairs<=0 or len({p['pairId'] for p in pairs})!=expected_pairs:
        raise ValueError('Window audit requires the full predetermined primary matched cohort and a new directory')
    plan=[]; eligibility={}; counts=Counter()
    for pair in pairs:
        s,i=scenes[pair['soilieScene']],scenes[pair['baselineScene']];room_type=pair.get('roomType',s.get('roomType',i.get('roomType')))
        if s.get('model')!='soilie' or i.get('model')!='infinigen_controlled' or room_type not in ('bedroom','living_room') or any(sc.get('roomType') not in (None,room_type) for sc in (s,i)):
            raise ValueError('Exact matched SOILIE/Infinigen window candidate and room type required')
        sw=soilie_windows(s);iw=_verified_baseline(i,native_records.get(i['id'])) if sw['status']=='verified-present' else {'status':'not-required','windows':[]}
        if sw['status']=='verified-absent': reason='soilie-verified-windowless'
        elif iw['status']=='verified-absent':reason='infinigen-verified-windowless'
        elif iw['status']!='verified-present':reason='infinigen-window-evidence-unverified'
        else:reason='both-present';plan.append((pair,s,i,sw,iw))
        counts[room_type,reason]+=1;eligibility[pair['pairId']]={'roomType':room_type,'reason':reason,'soilieSceneId':s['id'],'infinigenSceneId':i['id'],'soilieWindowStatus':sw['status'],'infinigenWindowStatus':iw['status']}
    output.mkdir(parents=True);(output/'images').mkdir();rows=[];sources={};images={}
    for pair,s,i,sw,iw in plan:
        maps={};facts={};keys={};pair_id=pair['pairId']
        for scene,evidence in [(s,sw),(i,iw)]:
            model=scene['model'];centers=sorted(w['centerM'] for w in evidence['windows']);raw=diagram(scene,numbered=True,clear_fronts=True,annotation_version=DARK_PRESENTATION_VERSION,window_centers=centers).encode();sha=hashlib.sha256(raw).hexdigest();keys[model]=sha
            if sha not in images:(output/'images'/f'{sha}.svg').write_bytes(raw);images[sha]={'file':f'images/{sha}.svg','sha256':sha}
            facts[model]={'objects':inventory(scene,annotation_version=DARK_PRESENTATION_VERSION)['objects'],'windowCentersM':centers,'windowCenterHeightsAboveFloorM':[p[2]-scene['room']['floorZ'] for p in centers]}
            maps[model]={'sceneId':scene['id'],'sceneSha256':digest(scene),'windowEvidenceSha256':digest(evidence)}
        maps['assignmentSides']={}
        for k,(left,right) in enumerate((('soilie','infinigen_controlled'),('infinigen_controlled','soilie'))):
            aid=digest([VERSION,pair_id,k])[:24];maps['assignmentSides'][aid]={'left':left,'right':right,'orientation':k}
            rows.append({'assignmentId':aid,'profile':PROFILE,'prompt':prompt(),'leftImageSha256':keys[left],'rightImageSha256':keys[right],'evidence':{'left':deepcopy(facts[left]),'right':deepcopy(facts[right])},'responseSchema':RESPONSE_SCHEMA})
        sources[pair_id]=maps
    if len(rows)!=2*len(plan) or len({r['assignmentId'] for r in rows})!=len(rows):raise AssertionError('Window counterbalancing differs')
    private={'version':VERSION,'eligibility':eligibility,'pairs':sources}
    manifest={'version':VERSION,'profile':PROFILE,'candidatePairs':expected_pairs,'eligiblePairs':len(plan),'expectedJudgments':2*len(plan),'eligibilityCountsByRoomType':{room:{r:counts[room,r] for r in ('both-present','soilie-verified-windowless','infinigen-verified-windowless','infinigen-window-evidence-unverified')} for room in ('bedroom','living_room')},'assignments':sorted(rows,key=lambda r:r['assignmentId']),'images':images,'privateSourceSha256':digest(private),'responseSchema':RESPONSE_SCHEMA,'status':'prepared-no-judgments'}
    for filename,value in [('manifest.json',manifest),('private-sources.json',private)]: (output/filename).write_text(json.dumps(value,sort_keys=True,indent=2),encoding='utf-8')
    return manifest

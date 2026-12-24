"""Separate, counterbalanced entrance-aware supplement (SOILIE vs Infinigen).

The established three-way furniture-only study remains unchanged. Doorway
positions are supplied only from actual generated architecture; absent native
records fail preparation rather than become missing/blocked entrances.
"""
from copy import deepcopy
import hashlib
import math
import numpy as np
from serverless.benchmark.review_annotations import DARK_PRESENTATION_VERSION
from serverless.benchmark.stimuli import diagram,digest
from serverless.benchmark.functional_evidence import task_evidence
from serverless.benchmark.geometry import room_geometry
from shapely.geometry import Point
from serverless.study import functional_rubric_v8 as primary

VERSION='native-entrance-supplement-v2'
PROFILES=('access','room_function')


def _positions(scene,native_record=None):
    if scene.get('units')!='m':raise ValueError('Native entrance review requires metric room geometry')
    if scene['model']=='soilie':
        result=[]
        for entrance in scene['room'].get('entrances',[]):
            threshold=np.asarray(entrance['threshold'],dtype=float)
            if threshold.shape!=(2,2) or not np.isfinite(threshold).all() or np.linalg.norm(threshold[1]-threshold[0])<=0:
                raise ValueError('Invalid native SOILIE opening')
            result.append(threshold.mean(0).tolist())
        provenance={'source':'generated SOILIE architectural threshold'}
    elif scene['model']=='infinigen_controlled':
        if not isinstance(native_record,dict):raise ValueError('Native Infinigen doorway evidence required')
        expected=scene.get('provenance',{}).get('blendSha256')
        if not expected or native_record.get('blendSha256')!=expected:raise ValueError('Native door evidence not bound to exact original scene')
        status=native_record.get('status')
        if status=='verified-native':
            if native_record.get('sceneId')!=scene['id'] or native_record.get('roomId')!=scene['provenance']['roomId'] or native_record.get('stateSha256')!=scene['provenance'].get('stateSha256'):
                raise ValueError('Native tagged doors do not match selected room state')
            doors=native_record['matched']+native_record['unmatchedNative']
        elif status=='exact-native-blend':
            if native_record.get('sceneId')!=scene['id'] or native_record.get('roomId')!=scene['provenance']['roomId'] or native_record.get('roomBoundarySha256')!=digest(scene['room']):
                raise ValueError('Native geometric door membership not bound to selected room')
            doors=native_record['entrances']
        else:raise ValueError('Unverified native door evidence')
        if any('nativeCenterM' not in d for d in doors):raise ValueError('Native doorway position is unknown')
        result=[d['nativeCenterM'][:2] for d in doors]
        provenance={'source':status,'blendSha256':expected,'recordSha256':digest(native_record)}
    else:raise ValueError('LayoutGPT and other non-door generators are excluded from the supplement')
    if not result or any(len(p)!=2 or not all(math.isfinite(x) for x in p) for p in result):
        raise ValueError('All supplement rooms must have at least one actual doorway')
    return sorted(result),provenance


def record_for_scene(scene, keyed_collections):
    """Select by exact original scene ID; preserve semantic evidence priority.

    A source .blend may contain multiple rooms. A matching Blender hash alone
    is not sufficient to interchange room-associated doorway observations.
    Earlier audit receipts are keyed by scene ID and retain exact coordinates.
    Recheck their geometry against the selected room before binding the room.
    """
    key=scene["id"]
    records=[r[key] for r in keyed_collections if key in r]
    verified=[r for r in records if r.get("status")=="verified-native"]
    if verified:return deepcopy(verified[0])
    verified=[r for r in records if r.get("status")=="exact-native-blend" and r.get("blendSha256")==scene.get("provenance",{}).get("blendSha256")]
    if not verified:raise ValueError("No original native doorway evidence for room")
    result=deepcopy(verified[0]); geom=room_geometry(scene["room"])
    if not result.get("entrances") or any(geom.boundary.distance(Point(d["nativeCenterM"][:2]))>.151 for d in result["entrances"]):
        raise ValueError("No geometrically associated entrance in exact native room")
    result.update(sceneId=key,roomId=scene["provenance"]["roomId"],roomBoundarySha256=digest(scene["room"]))
    return result


def prompt(profile):
    if profile not in PROFILES:raise ValueError('Unknown doorway-aware dimension')
    common=('Door-aware supplement. Purple open diamonds in the Plan View mark actual doorway positions; '
        'their size is a display convention, NOT passage width. Do not infer exact width, swing, opening state, '
        'threshold height or physical human clearance from the markers. Use the same standard on both rooms. '
        'A route that is unclear from the supplied box geometry is uncertain, not automatically blocked. '
        'Rooms may have one doorway on one side and multiple on the other. Treat every marked doorway as a potential '
        'entry or exit; do not assume where it leads outside the depicted room. More doors are neither automatically '
        'better nor worse. Evaluate the actual routes and the severity of their limitations, not a door count, a '
        'sum of doorway defects, or a percentage of clear doors. If the accessible routes and functional consequences '
        'are comparable, choose tie even when the doorway counts differ. Do not score source/model identity.')
    criteria=('For each doorway, examine whether it connects to the room interior and permits reasonable approach '
              'to usable furniture regions. Assess which regions are reachable via at least one usable entrance, '
              'and how straightforward the internal routes are. A single clear entrance may offer excellent access; '
              'additional doors matter only insofar as they provide genuinely useful alternatives, or introduce '
              'a consequential local obstruction or circulation conflict. Another usable entrance may mitigate, '
              'but does not erase, a specific obstructed entrance; assess its actual consequence rather than '
              'counting it as an automatic room-level penalty. Contrast clear routes, local obstructions, dead ends '
              'and detours; describe uncertainty where boxes cannot establish actual access. Judge access and '
              'circulation, not furniture quality.'
              if profile=='access' else
              'Judge the activities supported by the furniture actually present. Consider whether those activity '
              'areas are reachable from at least one marked doorway and whether their use interferes with transit '
              'to another area or along a plausible path between entrances. An activity does not need a separate '
              'door, and access by one usable route can be sufficient. Additional entrances affect room function '
              'only if they materially improve activity use or create a genuine conflict with an activity. Do not '
              'infer traffic volume, household use or room connections outside the diagram. Loss of a usable '
              'activity matters more than a modest inconvenience. Do not simply add up door or furniture counts '
              'or repeat the access score.')
    return '\n\n'.join((common,criteria,primary.DIMENSIONS[profile],primary.previous.READING,
        'Return one comparison (left/right/tie), a concise explanation referencing each room, and uncertainty about any doorway or activity that cannot be resolved from the evidence.'))


def build_pair(pair_id,soilie,infinigen,native_record):
    if soilie['model']!='soilie' or infinigen['model']!='infinigen_controlled':raise ValueError('Exact SOILIE–Infinigen pair required')
    positions={};sources={};images={};facts={}
    for scene,native in ((soilie,None),(infinigen,native_record)):
        model=scene['model']; p,prov=_positions(scene,native); positions[model]=p
        sources[model]={'sceneId':scene['id'],'sceneSha256':digest(scene),'nativeDoorEvidence':prov,'nativePositionsM':p}
        raw=diagram(scene,numbered=True,clear_fronts=True,annotation_version=DARK_PRESENTATION_VERSION,entrance_centers=p).encode()
        images[model]={'svg':raw,'sha256':hashlib.sha256(raw).hexdigest()}
        facts[model]={profile:{**task_evidence(scene,profile,annotation_version=DARK_PRESENTATION_VERSION),'markedEntrances':len(p)} for profile in PROFILES}
    rows=[]; sides={}
    for profile in PROFILES:
        for orientation,(left,right) in enumerate((('soilie','infinigen_controlled'),('infinigen_controlled','soilie'))):
            assignment_id=digest([VERSION,pair_id,profile,orientation])[:24]
            sides[assignment_id]={'left':left,'right':right,'orientation':orientation,'profile':profile}
            rows.append({'assignmentId':assignment_id,'profile':profile,
                         'prompt':prompt(profile),'leftImageSha256':images[left]['sha256'],'rightImageSha256':images[right]['sha256'],
                         'evidence':{'left':deepcopy(facts[left][profile]),'right':deepcopy(facts[right][profile])}})
    return {'version':VERSION,'pairId':pair_id,'privateSources':sources,'images':images,'assignments':rows,'privateAssignmentSides':sides}


RESPONSE_SCHEMA={"type":"object","additionalProperties":False,
    "properties":{"winner":{"enum":["left","right","tie"]},
                  "leftExplanation":{"type":"string","minLength":1},
                  "rightExplanation":{"type":"string","minLength":1},
                  "uncertainty":{"type":"array","items":{"type":"string"}}},
    "required":["winner","leftExplanation","rightExplanation","uncertainty"]}


def prepare_campaign(pairs,scenes,native_collections,output,expected_pairs):
    """Create a new, frozen supplemental packet directory; never score partial input.

    `pairs` is the independently matched SOILIE/Infinigen cohort, with pairId,
    soilieScene and baselineScene. `expected_pairs` is predetermined before
    any supplemental judgments. A missing original entrance fails preparation.
    Images and reviewer rows expose only neutral evidence and randomized sides;
    the private source map binds raw evidence but must never be sent to raters.
    """
    from pathlib import Path
    import json
    output=Path(output);pairs=list(pairs)
    if len(pairs)!=expected_pairs or len({p['pairId'] for p in pairs})!=expected_pairs or expected_pairs<=0:
        raise ValueError('Supplement requires the complete predetermined pair cohort')
    if output.exists():raise ValueError('Supplement directory must be new and immutable')
    records={}; prepared=[]
    # Preflight every native entrance before any output is produced.
    for pair in pairs:
        s=scenes[pair['soilieScene']];i=scenes[pair['baselineScene']]
        native=record_for_scene(i,native_collections)
        _positions(s);_positions(i,native)
        if s.get('model')!='soilie' or i.get('model')!='infinigen_controlled':raise ValueError('Wrong supplement model')
        prepared.append((pair,s,i,native))
    output.mkdir(parents=True);(output/'images').mkdir()
    assignments=[];image_index={}
    for pair,s,i,native in prepared:
        bundle=build_pair(pair['pairId'],s,i,native); records[pair['pairId']]=bundle['privateSources']
        for image in bundle['images'].values():
            key=image['sha256']; name='images/'+key+'.svg'
            if key not in image_index:
                (output/name).write_bytes(image['svg']);image_index[key]={'file':name,'sha256':key}
        records[pair['pairId']]['assignmentSides']=bundle['privateAssignmentSides']
        for row in bundle['assignments']:
            # Pair ID belongs only to the custody index; it is not in the
            # neutral assignment prompt or measurement evidence.
            row['responseSchema']=RESPONSE_SCHEMA
            records[pair['pairId']].setdefault('assignmentIds',[]).append(row['assignmentId'])
            assignments.append(row)
    assignments.sort(key=lambda row:row['assignmentId'])
    private={'version':VERSION,'pairs':records}
    manifest={'version':VERSION,'expectedPairs':expected_pairs,'expectedJudgments':4*expected_pairs,
              'profiles':list(PROFILES),'assignments':assignments,'images':image_index,
              'privateSourceSha256':digest(private),'responseSchema':RESPONSE_SCHEMA,
              'status':'prepared-no-judgments'}
    if len(assignments)!=4*expected_pairs or len({r['assignmentId'] for r in assignments})!=len(assignments):raise AssertionError('Counterbalanced cohort differs')
    for filename,doc in (('private-sources.json',private),('manifest.json',manifest)):
        (output/filename).write_text(json.dumps(doc,sort_keys=True,indent=2),encoding='utf-8')
    return manifest

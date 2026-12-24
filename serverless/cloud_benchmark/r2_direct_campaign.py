"""Fresh split-cohort Lambda campaign. All plans, evidence and budget records live in private R2.

No local room generation; later local timing uses the *other half* of the same
fixed mixed allocation. Cross-platform parity is mandatory before analysis,
but Lambda qualification, pilot and final collection may precede local work.
"""
from concurrent.futures import ThreadPoolExecutor,wait,FIRST_COMPLETED
from datetime import datetime,UTC
from pathlib import Path
import argparse,base64,hashlib,json,re,signal,uuid,io,zipfile
import boto3
from botocore.config import Config
from serverless.benchmark.verify_parity import compare
from serverless.cloud_benchmark import authoritative as auth
from serverless.cloud_benchmark.r2_direct_contract import PREFIX,R2_BUCKET,R2_HOST
from serverless.cloud_benchmark.r2_direct_client import client as r2_client,presign,get_bytes,immutable_json

VERSION='direct-r2-split-v2'
BUDGET=25.0
INFRA_RESERVE=1.0
CONCURRENCY=6
REGION='ca-central-1'
ACCOUNT='584920243246'
QUALIFICATION_PHASES=('qualification','qualification-memory','qualification-facing')

def now():return datetime.now(UTC).isoformat()

def tasks_for(phase):
    if phase in QUALIFICATION_PHASES:
        original=[{'id':room+'-'+mode,'platform':'lambda','qualificationMode':mode,
                   'request':{'mode':'room_type','roomType':room,'objectCount':4,'seed':900100001+i,'allowDuplicates':True,'sameObjectsAcrossScenes':True}}
                  for i,room in enumerate(auth.ROOMS) for mode in ('observer-layout','observer-checkpoint')]
        if phase in ('qualification-memory','qualification-facing'):
            prior=next(r for r in tasks_for('pilot') if r['id']=='lambda-living_room-0014')
            if prior['request']['seed']!=1000058823 or prior['request']['objectCount']!=5:
                raise ValueError('Exact failed pilot case changed')
            original=[{**prior,'id':'living_room-memory-regression','qualificationMode':'observer-layout'},*original]
        if phase=='qualification-facing':
            prior=next(r for r in tasks_for('pilot') if r['id']=='lambda-living_room-0031')
            if prior['request']['seed']!=1000126619 or prior['request']['objectCount']!=4:
                raise ValueError('Exact failed facing pilot case changed')
            original=[{**prior,'id':'living_room-facing-regression','qualificationMode':'observer-layout'},*original]
        return original
    if phase not in ('pilot','authoritative'):raise ValueError('Invalid direct phase')
    return [r for r in auth.allocation(8,phase,auth.PLATFORMS) if r['platform']=='lambda']

def plan_key(sha):
    if not re.fullmatch('[0-9a-f]{64}',sha):raise ValueError('Expected a frozen plan SHA256')
    return PREFIX+'/plans/'+sha+'.json'

def load_plan(storage,sha):
    p=json.loads(get_bytes(storage,plan_key(sha)));body={k:v for k,v in p.items() if k!='planSha256'}
    if p.get('version')!=VERSION or p.get('planSha256')!=sha or auth.digest(body)!=sha or p['requests']!=tasks_for(p['phase']):raise ValueError('Frozen direct plan changed')
    if p['phase'] not in QUALIFICATION_PHASES and p['mixedAllocationSha256']!=auth.digest(auth.allocation(8,p['phase'],auth.PLATFORMS)):raise ValueError('Mixed allocation differs')
    if p['configuration']['bucket']!=R2_BUCKET or p['configuration']['r2Host']!=R2_HOST or p['configuration']['budgetUSD']!=BUDGET or p['configuration']['lambdaConcurrency']!=CONCURRENCY:raise ValueError('Frozen storage, quota or budget differs')
    return p

def ledger(storage):
    prefix=PREFIX+'/ledger/'; intents={}; receipts={}
    paginator=storage.get_paginator('list_objects_v2')
    for page in paginator.paginate(Bucket=R2_BUCKET,Prefix=prefix):
        for obj in page.get('Contents',[]):
            key=obj['Key']
            if key.endswith('/intent.json'):intents[key[:-12]]=json.loads(get_bytes(storage,key))
            elif key.endswith('/receipt.json'):receipts[key[:-13]]=json.loads(get_bytes(storage,key))
    if set(receipts)-set(intents):raise ValueError('Receipt without immutable dispatch intent')
    for key,receipt in receipts.items():
        if receipt['attemptId']!=intents[key]['attemptId'] or receipt['planSha256']!=intents[key]['planSha256']:raise ValueError('Receipt/intent identity mismatch')
    return intents,receipts

def settled(storage,plan):
    intents,receipts=ledger(storage);rows={}
    for key,i in intents.items():
        if i['planSha256']!=plan['planSha256']:continue
        r=receipts.get(key)
        if not r or r.get('status')!='complete':raise ValueError('Prior attempt unresolved or noncomplete; reconcile exact evidence, never replay silently')
        if i['requestId'] in rows:raise ValueError('Repeated completed request')
        rows[i['requestId']]=(i,r)
    return rows

def verified_rows(storage,plan):
    rows=settled(storage,plan);expected={r['id']:r for r in plan['requests']}
    if set(rows)!=set(expected):raise ValueError('Required parent campaign is incomplete')
    for key,(i,r) in rows.items():
        raw=get_bytes(storage,i['resultKey'])
        if hashlib.sha256(raw).hexdigest()!=r['sha256']:raise ValueError('R2 parent evidence differs')
        value=auth.validate_artifact(json.loads(raw),expected[key],plan)
        if value['status']!='complete' or value.get('awsRequestId')!=r['awsRequestId']:raise ValueError('Parent result custody differs')
        yield expected[key],value

def verify_qualification(storage,plan):
    if plan['phase'] not in QUALIFICATION_PHASES:raise ValueError('Wrong qualification phase')
    rows={r['id']:v for r,v in verified_rows(storage,plan)}
    for room in auth.ROOMS:
        checkpoint=rows[room+'-observer-checkpoint']
        compare(rows[room+'-observer-layout'],checkpoint)
        from serverless.benchmark.render_checkpoint import canonical_hash,layout_evidence
        if checkpoint.get('checkpointRestore')!={'placementSha256':canonical_hash(layout_evidence(checkpoint['stages']['final'])),'exactNativeGeometryRestored':True}:raise ValueError('Native exact checkpoint reload not verified')

def prepare(args,storage):
    provenance_raw=Path(args.provenance).read_bytes();provenance=json.loads(provenance_raw);psha=hashlib.sha256(provenance_raw).hexdigest();audit=json.loads(Path(args.source_audit).read_bytes())
    checks=auth.SOURCE_CHECKS-{'observerParity'}
    if audit.get('runtimeProvenanceSha256')!=psha or not all(audit.get('checks',{}).get(k) is True for k in checks):raise ValueError('Current actual source audit checks must pass before cloud qualification')
    base,version=auth.versioned_function(args.function)
    config={'function':args.function,'image':args.image,'region':REGION,'profile':'hms','bucket':R2_BUCKET,'r2Host':R2_HOST,'budgetUSD':BUDGET,'infrastructureReserveUSD':INFRA_RESERVE,'lambdaConcurrency':CONCURRENCY,'memoryMB':args.memory_mb,'ephemeralMB':1024,'rateCard':auth.validate_rates(json.loads(Path(args.rates).read_bytes()),REGION),'objectCountDefinition':auth.OBJECT_COUNT_DEFINITION,'objectCountPolicy':auth.OBJECT_COUNT_POLICY,'runtimeSnapshot':{'sourceCommit':provenance['baselineCommit'],'version':provenance['version'],'files':{k:v['sha256'] for k,v in provenance['files'].items()},'provenanceSha256':psha}}
    phase=args.phase;parent=None
    if phase not in QUALIFICATION_PHASES:
        parent=load_plan(storage,args.parent_plan)
        if parent['configuration']!=config:raise ValueError('Parent configuration differs')
        if phase=='pilot':verify_qualification(storage,parent)
        else:
            if parent['phase']!='pilot':raise ValueError('Final requires a real completed Lambda pilot')
            for _ in verified_rows(storage,parent):pass
            verify_qualification(storage,load_plan(storage,parent['parentPlanSha256']))
    elif args.parent_plan:raise ValueError('Qualification does not inherit a prior cohort')
    body={'version':VERSION,'phase':phase,'configuration':config,'requests':tasks_for(phase),'parentPlanSha256':parent['planSha256'] if parent else None,'sourceAuditSha256':auth.digest(audit),'crossPlatformParity':'pending local quiet-window runs','releaseEligible':False}
    if phase not in QUALIFICATION_PHASES:body['mixedAllocationSha256']=auth.digest(auth.allocation(8,phase,auth.PLATFORMS))
    if phase=='authoritative':
        from serverless.benchmark.review_render_candidates import POLICY,validate
        if not args.render_plan:raise ValueError('Authoritative campaign requires frozen review render shortlist')
        render=json.loads(Path(args.render_plan).read_bytes())
        if render['policy']!=POLICY or render['mixedAllocationSha256']!=body['mixedAllocationSha256']:raise ValueError('Render plan allocation differs')
        all_tasks={r['id']:r for r in auth.allocation(8,phase,auth.PLATFORMS)}
        if not set(render['candidates'])<=all_tasks.keys():raise ValueError('Unknown render candidate')
        for key,candidate in render['candidates'].items():
            if validate(candidate['criteria'])['roomType']!=all_tasks[key]['request']['roomType']:raise ValueError('Render plan room differs')
        body['renderPlanSha256']=auth.digest(render)
        body['renderCandidates']={k:v for k,v in render['candidates'].items() if all_tasks[k]['platform']=='lambda'}
        immutable_json(storage,PREFIX+'/render-plans/'+body['renderPlanSha256']+'.json',render)
    sha=auth.digest(body);p={**body,'planSha256':sha};immutable_json(storage,plan_key(sha),p);immutable_json(storage,PREFIX+'/audits/'+auth.digest(audit)+'.json',audit);print(json.dumps({'planSha256':sha,'phase':phase,'requests':len(p['requests'])}),flush=True)

def verify_function(p,session):
    cfg=p['configuration'];base,version=auth.versioned_function(cfg['function']);f=session.client('lambda').get_function(FunctionName=cfg['function']);v=f['Configuration']; env=v.get('Environment',{}).get('Variables',{})
    if (f['Code'].get('ResolvedImageUri')!=cfg['image'] or v.get('Version')!=version or v.get('MemorySize')!=cfg['memoryMB'] or v.get('Timeout')!=900 or v.get('EphemeralStorage',{}).get('Size')!=1024 or v.get('Architectures')!=['x86_64'] or env.get('BENCHMARK_DIRECT_R2')!='1' or env.get('BENCHMARK_R2_HOST')!=R2_HOST):raise ValueError('Direct function configuration differs')
    limits=session.client('lambda').get_account_settings()['AccountLimit']
    if limits.get('UnreservedConcurrentExecutions',0)<CONCURRENCY:raise ValueError('Account concurrency headroom is too small for the bounded pool')

def verify_archive(storage,archive,key,*,original=None,request=None):
    if not archive or archive['key']!=key:raise ValueError('Expected exact full-output ZIP')
    raw=get_bytes(storage,key)
    if len(raw)!=archive['bytes'] or hashlib.sha256(raw).hexdigest()!=archive['sha256']:raise ValueError('Render archive digest differs')
    with zipfile.ZipFile(io.BytesIO(raw)) as z:
        rows=json.loads(z.read('bundle-manifest.json'))
        if rows!=archive['files'] or set(z.namelist())!={'bundle-manifest.json',*(r['file'] for r in rows)}:raise ValueError('Render bundle manifest differs')
        required={'placed-scene.blend','placed-scene.json','request.json','selection.json','input.json','capture.json','worker.json','process.log'}
        if not required<={r['file'] for r in rows}:raise ValueError('Native placement checkpoint missing')
        from serverless.benchmark.render_checkpoint import canonical_hash,layout_evidence
        state=json.loads(z.read('placed-scene.json'));capture=json.loads(z.read('capture.json'))
        if state['schemaVersion']!=1 or state['placementSha256']!=canonical_hash(layout_evidence(capture['stages']['final'])):raise ValueError('Checkpoint geometry binding differs')
        if original is not None:
            if (len(z.namelist())!=len(set(z.namelist())) or len(rows)!=len({r['file'] for r in rows})
                    or state['placementSha256']!=canonical_hash(layout_evidence(original['stages']['final']))
                    or json.loads(z.read('request.json'))!=request
                    or json.loads(z.read('selection.json'))['objects']!=original['selection']):
                raise ValueError('Checkpoint differs from selected original placement')
        for r in rows:
            h=hashlib.sha256();n=0
            with z.open(r['file']) as f:
                for chunk in iter(lambda:f.read(1024*1024),b''):h.update(chunk);n+=len(chunk)
            if h.hexdigest()!=r['sha256'] or n!=r['bytes']:raise ValueError('Render component differs')

MODEL_FAILURE_PREFIXES = (
    'Final instance-facing constraint not satisfied:',
    'Undefined final instance-facing bearing:',
    'Mesh-facing solver repeated a geometric state:',
    'Mesh-facing solver exhausted its finite correction budget',
    'No verified mesh-clear placement for ',
    'No supporting surface beneath ',
)


def terminal_model_failure(row):
    """Only an explicit native geometry refusal may finish the pilot cohort.

    Infrastructure, memory, watchdog, missing evidence and unknown errors
    still halt immediately. A geometry refusal is NEVER counted complete.
    """
    if row.get('status')!='failed' or row.get('errorCode')!='GENERATION_FAILED':return None
    lines=[line.removeprefix('RuntimeError: ') for line in row.get('errorTrace','').splitlines() if line.startswith('RuntimeError: ')]
    return lines[-1] if lines and any(lines[-1].startswith(p) for p in MODEL_FAILURE_PREFIXES) else None


def invoke(storage,lambda_client,p,task,intent,ledger_key):
    req={k:task['request'][k] for k in ('seed','roomType','objectCount')}; event={**req,'upload':presign(storage,intent['resultKey'],req)}
    if task.get('qualificationMode'):event['qualificationMode']=task['qualificationMode']
    candidate=p.get('renderCandidates',{}).get(task['id'])
    if task.get('qualificationMode')=='observer-checkpoint':
        event['renderUpload']=presign(storage,intent['resultKey'].removesuffix('.json')+'.zip',req,kind='render')
    elif candidate:
        event.update(renderUpload=presign(storage,intent['resultKey'].removesuffix('.json')+'.zip',req,kind='render'),expectedInventory=candidate['expectedInventory'],renderCriteria=candidate['criteria'])
    response=lambda_client.invoke(FunctionName=p['configuration']['function'],InvocationType='RequestResponse',LogType='Tail',Payload=json.dumps(event).encode())
    logs=base64.b64decode(response.get('LogResult','')).decode(errors='replace'); ids=set(re.findall(r'(?:START|END|REPORT) RequestId:\s*([\da-fA-F-]{36})\b',logs));records=[x for x in logs.splitlines() if re.match(r'^REPORT RequestId:\s*[\da-fA-F-]{36}\b',x)]
    identity={'attemptId':intent['attemptId'],'awsRequestId':next(iter(ids)) if len(ids)==1 else None,'executedVersion':response.get('ExecutedVersion'),'invokeApiRequestId':response.get('ResponseMetadata',{}).get('RequestId'),'logTail':logs}
    immutable_json(storage,ledger_key+'/identity.json',identity)
    body=json.loads(response['Payload'].read());report=records[0] if len(records)==1 else ''; billed=re.search(r'Billed Duration:\s*([\d.]+) ms',report)
    if not billed or not identity['awsRequestId'] or identity['executedVersion']!=auth.versioned_function(p['configuration']['function'])[1]:raise ValueError('Uncertain actual Lambda receipt')
    seconds=float(billed[1])/1000; receipt={'planSha256':p['planSha256'],'attemptId':intent['attemptId'],'awsRequestId':identity['awsRequestId'],'billedSeconds':seconds,'costUSD':auth.invocation_cost(seconds,p['configuration']['rateCard'],p['configuration']['memoryMB'],p['configuration']['ephemeralMB']),'finishedAt':now()}
    if response.get('FunctionError'):receipt.update(status='failed',error='Lambda function error')
    else:
        if body.get('key')!=intent['resultKey']:raise ValueError('Lambda returned a different result key')
        raw=get_bytes(storage,intent['resultKey']);sha=hashlib.sha256(raw).hexdigest()
        if sha!=body.get('sha256'):raise ValueError('Direct R2 content digest differs')
        row=auth.validate_artifact(json.loads(raw),task,p)
        if row.get('awsRequestId')!=receipt['awsRequestId'] or row.get('qualificationMode')!=task.get('qualificationMode'):raise ValueError('Direct result invocation identity differs')
        if task.get('qualificationMode')=='observer-checkpoint' and row['status']=='complete':
            archive=row.get('renderCheckpoint');verify_archive(storage,archive,intent['resultKey'].removesuffix('.json')+'.zip');receipt['renderCheckpoint']=archive
        elif candidate and row['status']=='complete':
            from serverless.benchmark.review_render_candidates import eligible,decisions_equivalent
            expected=eligible(row['stages']['final'],candidate['criteria'])
            if not decisions_equivalent(row.get('reviewRenderDecision'),expected) or row.get('selection')!=candidate['expectedInventory']:raise ValueError('Review candidate evidence differs')
            archive=row.get('renderCheckpoint')
            if expected['eligible']:
                verify_archive(storage,archive,intent['resultKey'].removesuffix('.json')+'.zip')
                receipt['renderCheckpoint']=archive
            elif archive is not None:raise ValueError('Unexpected ineligible review archive')
        elif row.get('renderCheckpoint'):raise ValueError('Unplanned full archive')
        receipt.update(status=row['status'],sha256=sha,resultKey=intent['resultKey'],generationSeconds=row.get('generationSeconds'))
        if row['status']=='failed' and row.get('errorCode')=='TIMEOUT':
            receipt.update(errorCode='TIMEOUT',terminalFailure='native-placement-timeout')
        if failure:=terminal_model_failure(row):receipt['modelFailure']=failure
    immutable_json(storage,ledger_key+'/receipt.json',receipt);return receipt

def run(args,storage):
    p=load_plan(storage,args.plan_sha);cfg=p['configuration'];session=boto3.Session(profile_name='hms',region_name=REGION)
    if session.client('sts').get_caller_identity()['Account']!=ACCOUNT:raise ValueError('Wrong HMS AWS account')
    verify_function(p,session);lock=PREFIX+'/controller-lock.json';owner={'owner':uuid.uuid4().hex,'planSha256':p['planSha256'],'startedAt':now()};immutable_json(storage,lock,owner)
    try:
        intents,receipts=ledger(storage)
        if any(key not in receipts for key in intents):raise ValueError('Uncertain earlier paid invocation: reconcile its exact R2 identity before more dispatch')
        prior=settled(storage,p); tasks=[t for t in p['requests'] if t['id'] not in prior];spent=sum(receipts[k]['costUSD'] for k in intents);reserved=auth.invocation_cost(915,cfg['rateCard'],cfg['memoryMB'],cfg['ephemeralMB']);lambda_client=session.client('lambda',config=Config(read_timeout=930,connect_timeout=15,retries={'total_max_attempts':1},max_pool_connections=CONCURRENCY))
        active={};stopping=False;dispatched=0;model_failures=[];completed_now=0
        continue_model_failures=p['phase']=='pilot' and getattr(args,'continue_model_failures',False)
        def stop(*_):
            nonlocal stopping
            stopping=True
        signal.signal(signal.SIGINT,stop);signal.signal(signal.SIGTERM,stop)
        with ThreadPoolExecutor(max_workers=CONCURRENCY) as pool:
            while tasks or active:
                while tasks and len(active)<CONCURRENCY and not stopping and not(Path(args.stop_file).exists() if args.stop_file else False) and spent+reserved*(len(active)+1)<=BUDGET-INFRA_RESERVE and (not args.max_new_calls or dispatched<args.max_new_calls):
                    task=tasks.pop(0);key=PREFIX+'/ledger/'+p['planSha256']+'/'+task['id'];attempt=uuid.uuid4().hex;req=task['request'];result=PREFIX+'/attempts/'+p['planSha256']+'/soilie-'+req['roomType']+'-'+str(req['seed'])+'/'+attempt+'.json';intent={'attemptId':attempt,'requestId':task['id'],'request':req,'planSha256':p['planSha256'],'resultKey':result,'reservedUSD':reserved,'createdAt':now()};immutable_json(storage,key+'/intent.json',intent);active[pool.submit(invoke,storage,lambda_client,p,task,intent,key)]=task;dispatched+=1
                if not active:break
                done,_=wait(active,timeout=2,return_when=FIRST_COMPLETED)
                for future in done:
                    task=active.pop(future)
                    try:
                        r=future.result();spent+=r['costUSD']
                        if r['status']=='complete':completed_now+=1
                        elif continue_model_failures and r.get('modelFailure'):model_failures.append({'requestId':task['id'],'reason':r['modelFailure']})
                        else:stopping=True
                        print(json.dumps({'requestId':task['id'],'status':r['status'],'modelFailure':r.get('modelFailure'),'billedSeconds':r['billedSeconds'],'totalCostUSD':spent}),flush=True)
                    except Exception as error:stopping=True;print(json.dumps({'requestId':task['id'],'status':'uncertain','errorType':type(error).__name__}),flush=True)
        if not stopping and model_failures:
            print(json.dumps({'complete':len(prior)+completed_now,'target':len(p['requests']),'modelFailures':model_failures,'totalCostUSD':spent,'dispatched':dispatched}),flush=True)
            raise RuntimeError('Pilot contains original geometry refusals; retain all receipts and do not dispatch authoritative')
        if not stopping:
            rows=settled(storage,p);print(json.dumps({'complete':len(rows),'target':len(p['requests']),'totalCostUSD':spent,'dispatched':dispatched}),flush=True)
        else:raise RuntimeError('Direct campaign stopped at exact failed or uncertain receipt; no silent retry')
    finally:
        if json.loads(get_bytes(storage,lock))==owner:storage.delete_object(Bucket=R2_BUCKET,Key=lock)
        else:raise RuntimeError('Cloud controller lock changed; do not delete another owner lock')

def main():
    parser=argparse.ArgumentParser(description=__doc__);parser.add_argument('--credential-file',required=True);sub=parser.add_subparsers(dest='command',required=True);a=sub.add_parser('prepare');a.add_argument('--phase',choices=(*QUALIFICATION_PHASES,'pilot','authoritative'),required=True)
    for flag in ('function','image','provenance','source-audit','rates'):a.add_argument('--'+flag,required=True)
    a.add_argument('--memory-mb',type=int,choices=(3008,4096),default=4096);a.add_argument('--parent-plan');a.add_argument('--render-plan');b=sub.add_parser('run');b.add_argument('--plan-sha',required=True);b.add_argument('--max-new-calls',type=int,default=0);b.add_argument('--stop-file');b.add_argument('--continue-model-failures',action='store_true');args=parser.parse_args();storage=r2_client(args.credential_file)
    if args.command=='prepare':prepare(args,storage)
    else:run(args,storage)

if __name__=='__main__':main()

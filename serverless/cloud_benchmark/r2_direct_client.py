"""Controller-only access to the HMS private research bucket. Never embedded in invocation payloads."""
import hashlib,json,os
from pathlib import Path
from urllib.request import Request,urlopen
import botocore.session
from botocore.config import Config
from serverless.cloud_benchmark.r2_direct_contract import R2_HOST,R2_BUCKET,validate_upload


def client(credential_file):
    entry=json.loads(Path(credential_file).read_text(encoding='utf-8-sig'))['CloudFlare']
    account=entry['account_id'];token=entry['api_token']
    if account+'.r2.cloudflarestorage.com'!=R2_HOST or not token:raise ValueError('Existing credential does not bind HMS R2 account')
    try:
        with urlopen(Request('https://api.cloudflare.com/client/v4/accounts/'+account+'/tokens/verify',headers={'Authorization':'Bearer '+token}),timeout=20) as response:
            result=json.load(response)
        if not result.get('success') or result['result']['status']!='active':raise ValueError()
        identity=result['result']['id']
    except Exception:raise RuntimeError('HMS Cloudflare account token verification failed') from None
    session=botocore.session.Session();session.set_config_variable('profile','default');session.set_config_variable('config_file',os.devnull);session.set_config_variable('credentials_file',os.devnull)
    session._config={'profiles':{'default':{}},'sso_sessions':{},'services':{}}
    return session.create_client('s3',endpoint_url='https://'+R2_HOST,region_name='auto',aws_access_key_id=identity,aws_secret_access_key=hashlib.sha256(token.encode()).hexdigest(),config=Config(signature_version='s3v4',s3={'addressing_style':'path'},request_checksum_calculation='when_required',response_checksum_validation='when_required',connect_timeout=10,read_timeout=30,retries={'total_max_attempts':3}))


def presign(storage,key,request,kind="result"):
    content_type="application/json" if kind=="result" else "application/zip"
    url=storage.generate_presigned_url('put_object',Params={'Bucket':R2_BUCKET,'Key':key,'ContentType':content_type,'IfNoneMatch':'*'},ExpiresIn=1200)
    result={'key':key,'url':url};validate_upload(result,request,kind=kind);return result


def get_bytes(storage,key):
    response=storage.get_object(Bucket=R2_BUCKET,Key=key);body=response['Body']
    try:return body.read()
    finally:body.close()


def immutable_json(storage,key,value):
    raw=json.dumps(value,sort_keys=True,separators=(',',':'),allow_nan=False).encode()
    try:storage.put_object(Bucket=R2_BUCKET,Key=key,Body=raw,ContentType='application/json',IfNoneMatch='*')
    except Exception as exc:
        code=getattr(exc,'response',{}).get('Error',{}).get('Code')
        if code not in ('412','PreconditionFailed'):raise
    if get_bytes(storage,key)!=raw:raise RuntimeError('Frozen research record differs or already belongs to another attempt')
    return hashlib.sha256(raw).hexdigest()

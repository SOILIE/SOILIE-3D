"""Strict per-attempt, write-only presigned R2 contract; no credentials in Lambda."""
import re
from urllib.parse import urlsplit,parse_qs,unquote
from urllib.request import Request,build_opener,HTTPRedirectHandler
from urllib.error import HTTPError,URLError

R2_HOST='f670fd680b46724df9dee1405d5ed280.r2.cloudflarestorage.com'
R2_BUCKET='soilie3d-benchmark-hms-20261224'
PREFIX='corrected-benchmark-20261224'

class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self,*args,**kwargs):return None


def validate_upload(upload,request,allowed_host=R2_HOST,kind="result"):
    if kind not in ("result","render"):raise ValueError("Unknown direct artifact kind")
    if not re.fullmatch(r"[0-9a-f]{32}\.r2\.cloudflarestorage\.com",allowed_host):raise ValueError("Invalid deployment-pinned R2 account host")
    if not isinstance(upload,dict) or set(upload)!={'key','url'}:raise ValueError('One scoped direct-storage upload is required')
    key=upload['key']; identity='soilie-'+request['roomType']+'-'+str(request['seed'])
    ext='json' if kind=='result' else 'zip'
    pattern=rf'{PREFIX}/attempts/[0-9a-f]{{64}}/{re.escape(identity)}/[0-9a-f]{{32}}\.{ext}'
    if not isinstance(key,str) or not re.fullmatch(pattern,key):raise ValueError('Invalid frozen result key')
    if not isinstance(upload['url'],str):raise ValueError('Invalid signed URL')
    url=urlsplit(upload['url']);q=parse_qs(url.query)
    if (url.scheme!='https' or url.netloc!=allowed_host or url.fragment or unquote(url.path)!=f'/{R2_BUCKET}/{key}' or
            q.get('X-Amz-Algorithm')!=['AWS4-HMAC-SHA256'] or not q.get('X-Amz-Signature') or
            q.get('X-Amz-SignedHeaders')!=['content-type;host;if-none-match']):
        raise ValueError('Direct result URL must be an exact scoped immutable R2 PUT')
    try: expires=int(q['X-Amz-Expires'][0])
    except (KeyError,IndexError,ValueError): raise ValueError('Missing signed expiry') from None
    if not 1<=expires<=1200:raise ValueError('Upload URL expiry exceeds one bounded attempt')
    return key


def upload_exact(upload,request,raw,*,allowed_host=R2_HOST,opener=None,kind="result"):
    key=validate_upload(upload,request,allowed_host,kind)
    content_type="application/json" if kind=="result" else "application/zip"
    try:
        with (opener or build_opener(NoRedirect())).open(Request(upload['url'],data=raw,method='PUT',headers={'Content-Type':content_type,'If-None-Match':'*'}),timeout=120 if kind=='render' else 20) as result:
            if result.status not in (200,201,204):raise RuntimeError('Direct R2 result not accepted')
    except (HTTPError,URLError,OSError):
        # Never echo a signed URL or response body into Lambda logs.
        raise RuntimeError('Direct R2 result upload failed; recover exact attempt, do not replay') from None
    return key

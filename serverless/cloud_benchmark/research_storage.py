"""Explicit R2 access for existing publication keys, without AWS credentials."""
from __future__ import annotations

import os
import json
import hashlib
from pathlib import Path
from urllib.request import Request, urlopen

import boto3
import botocore.session
from botocore.config import Config

ENDPOINT = 'https://3753eb0b5e08a8aa26d796828482f953.r2.cloudflarestorage.com'
DATA_BUCKET = 'soilie3d-data-staging'
PRIVATE_BUCKET = 'soilie3d-private-staging'
ACCOUNT_ID = '3753eb0b5e08a8aa26d796828482f953'


class ResearchR2:
    def __init__(self, client):
        self.client = client

    @staticmethod
    def destination(bucket, key):
        if not isinstance(key, str) or any(p in ('.', '..') for p in key.split('/')):
            raise ValueError('Unexpected frozen research object')
        if bucket == 'soilie3d-research-private-204357388741' and key.startswith('research-checkpoints/'):
            return 'soilie3d-research-checkpoints'
        if bucket == 'soilie3d-benchmark-temporary-results-3xvd6xnlrbbs' and key.startswith('attempts/'):
            return 'soilie3d-benchmark-attempts'
        if bucket != 'soilie3d-data':
            raise ValueError('Unexpected frozen research bucket')
        if key.startswith('private/'):
            return PRIVATE_BUCKET
        if (key.startswith('files/outputs/') or key == 'catalog/files-index.json') and not any(
                part.startswith('.') for part in key.split('/') if part):
            return DATA_BUCKET
        raise ValueError('Object is outside the research publication allowlist')

    def _call(self, method, **kwargs):
        kwargs['Bucket'] = self.destination(kwargs['Bucket'], kwargs['Key'])
        # R2 provides at-rest encryption without accepting S3 SSE headers.
        # The existing uploader falls back to hashing downloaded bytes.
        kwargs.pop('ServerSideEncryption', None)
        kwargs.pop('ChecksumSHA256', None)
        kwargs.pop('ChecksumMode', None)
        return getattr(self.client, method)(**kwargs)

    def get_object(self, **kwargs):
        return self._call('get_object', **kwargs)

    def head_object(self, **kwargs):
        return self._call('head_object', **kwargs)

    def put_object(self, **kwargs):
        return self._call('put_object', **kwargs)


def r2_client():
    if os.environ.get('SOILIE_R2_ENDPOINT') != ENDPOINT:
        raise ValueError('Expected the personal Cloudflare R2 account endpoint')
    path = os.environ.get('SOILIE_R2_CREDENTIAL_FILE')
    if path:
        access, secret = credentials_from_file(path)
    else:
        access = os.environ.get('SOILIE_R2_ACCESS_KEY_ID')
        secret = os.environ.get('SOILIE_R2_SECRET_ACCESS_KEY')
    if not access or not secret:
        raise ValueError('Explicit R2 credentials are required')
    return ResearchR2(_raw_r2_client(access, secret))


def _raw_r2_client(access, secret):
    # Do not fall back to AWS profiles, environment credentials or metadata.
    session = botocore.session.Session()
    session.set_config_variable('profile', 'default')
    session.set_config_variable('config_file', os.devnull)
    session.set_config_variable('credentials_file', os.devnull)
    # An explicit empty profile prevents ambient AWS_PROFILE/config files
    # from affecting this S3-compatible client, even on an AWS-disabled host.
    session._config = {'profiles': {'default': {}}, 'sso_sessions': {}, 'services': {}}
    client = session.create_client('s3', endpoint_url=ENDPOINT, region_name='auto',
        aws_access_key_id=access, aws_secret_access_key=secret,
        config=Config(signature_version='s3v4', s3={'addressing_style': 'path'},
                      request_checksum_calculation='when_required', response_checksum_validation='when_required'))
    return client


def personal_archive_client(path):
    """Explicitly bind a direct private archive to the personal account."""
    return _raw_r2_client(*credentials_from_file(path))


def credentials_from_file(path):
    """Verify the account token and derive R2 keys without displaying either."""
    document = json.loads(Path(path).read_text(encoding='utf-8-sig'))['CloudFlareDNSAdmin']
    if document['account_id'] != ACCOUNT_ID or not document.get('api_token'):
        raise ValueError('Credentials do not identify the required personal account')
    token = document['api_token']
    request = Request(f'https://api.cloudflare.com/client/v4/accounts/{ACCOUNT_ID}/tokens/verify',
                      headers={'Authorization': 'Bearer ' + token})
    try:
        with urlopen(request, timeout=20) as response:
            result = json.load(response)
        identity = result['result']['id']
        if result.get('success') is not True or result['result'].get('status') != 'active' or not identity:
            raise ValueError()
    except Exception:
        raise RuntimeError('Cloudflare account token verification failed') from None
    return identity, hashlib.sha256(token.encode('utf-8')).hexdigest()


def research_client(profile='darkest', region='ca-central-1', *, config=None):
    mode = os.environ.get('SOILIE_RESEARCH_STORE', 'aws')
    if mode == 'r2':
        return r2_client()
    if mode != 'aws':
        raise ValueError('Unknown research storage mode')
    return boto3.Session(profile_name=profile).client('s3', region_name=region, config=config)

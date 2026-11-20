"""Select the website output store without changing AWS service credentials."""

from __future__ import annotations

import json
import os
import re

import boto3
from botocore.config import Config


def output_storage():
    """Return (client, bucket, is_r2); R2 credentials come only from Secrets Manager."""
    provider = os.environ.get("OUTPUT_STORAGE_PROVIDER", "s3").lower()
    if provider == "s3":
        return boto3.client("s3"), os.environ.get("OUTPUT_BUCKET", "soilie3d-data"), False
    if provider != "r2":
        raise ValueError("OUTPUT_STORAGE_PROVIDER must be s3 or r2")

    endpoint = os.environ.get("OUTPUT_R2_ENDPOINT", "")
    bucket = os.environ.get("OUTPUT_R2_BUCKET", "")
    secret_arn = os.environ.get("OUTPUT_R2_SECRET_ARN", "")
    if not re.fullmatch(r"https://[a-f0-9]{32}\.r2\.cloudflarestorage\.com", endpoint):
        raise ValueError("OUTPUT_R2_ENDPOINT must be a Cloudflare account R2 endpoint")
    if not bucket or not secret_arn:
        raise ValueError("R2 output requires a bucket and Secrets Manager secret ARN")
    secret = boto3.client("secretsmanager").get_secret_value(SecretId=secret_arn)
    credentials = json.loads(secret["SecretString"])
    access_key = credentials.get("access_key_id")
    secret_key = credentials.get("secret_access_key")
    if not isinstance(access_key, str) or not access_key or not isinstance(secret_key, str) or not secret_key:
        raise ValueError("R2 secret must contain access_key_id and secret_access_key")
    client = boto3.client(
        "s3", endpoint_url=endpoint, region_name="auto",
        aws_access_key_id=access_key, aws_secret_access_key=secret_key,
        config=Config(signature_version="s3v4", s3={"addressing_style": "path"},
                      request_checksum_calculation="when_required", response_checksum_validation="when_required"),
    )
    return client, bucket, True

"""Open a named, checksum-bound private R2 publication handoff artifact."""
from __future__ import annotations

import argparse
import hashlib
import json
import os
from pathlib import Path
import re

from serverless.cloud_benchmark.research_storage import ENDPOINT, r2_client

BUCKET = 'soilie3d-publication-work'


def open_artifact(client, manifest_key, manifest_sha, artifact_key, output):
    if (not manifest_key.startswith('handoffs/') or not manifest_key.endswith('/manifest.json')
            or '..' in manifest_key.split('/') or not re.fullmatch(r'[a-f0-9]{64}', manifest_sha)):
        raise ValueError('Expected an immutable handoff manifest and SHA-256')
    body = client.get_object(Bucket=BUCKET, Key=manifest_key)['Body']
    try:
        raw = body.read()
    finally:
        body.close()
    if hashlib.sha256(raw).hexdigest() != manifest_sha:
        raise ValueError('Handoff manifest checksum differs')
    manifest = json.loads(raw)
    matches = [row for row in manifest['files'] if row['key'] == artifact_key]
    if len(matches) != 1 or not artifact_key.startswith(manifest_key.removesuffix('manifest.json') + 'files/'):
        raise ValueError('Artifact is not an exact member of this handoff')
    row = matches[0]
    root = (Path(__file__).resolve().parents[2] / '.codex').resolve()
    output = Path(output).resolve()
    if not output.is_relative_to(root) or output == root:
        raise ValueError('Output must be inside project .codex')
    if output.exists():
        raise FileExistsError('Refusing to overwrite a local artifact')
    body = client.get_object(Bucket=BUCKET, Key=artifact_key)['Body']
    try:
        raw = body.read()
    finally:
        body.close()
    if len(raw) != row['bytes'] or hashlib.sha256(raw).hexdigest() != row['sha256']:
        raise ValueError('Handoff artifact differs from the frozen manifest')
    output.parent.mkdir(parents=True, exist_ok=True)
    with output.open('xb') as target:
        target.write(raw)
    return {'sha256': row['sha256'], 'bytes': len(raw)}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--credentials', required=True)
    parser.add_argument('--manifest-key', required=True)
    parser.add_argument('--manifest-sha256', required=True)
    parser.add_argument('--artifact-key', required=True)
    parser.add_argument('--output', type=Path, required=True)
    args = parser.parse_args()
    os.environ.update(SOILIE_R2_ENDPOINT=ENDPOINT, SOILIE_R2_CREDENTIAL_FILE=args.credentials)
    print(json.dumps(open_artifact(r2_client().client, args.manifest_key, args.manifest_sha256,
                                   args.artifact_key, args.output)))


if __name__ == '__main__':
    main()

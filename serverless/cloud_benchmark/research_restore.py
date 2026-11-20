"""Restore a migrated private checkpoint using its original frozen receipt."""
from __future__ import annotations

import argparse
import hashlib
import json
import os
from pathlib import Path
import re
import tempfile

from serverless.cloud_benchmark.research_storage import ENDPOINT, research_client

ROOT = Path(__file__).resolve().parents[2] / '.codex'
SOURCE_BUCKET = 'soilie3d-research-private-204357388741'


def restore(client, receipt, output):
    if (receipt.get('bucket') != SOURCE_BUCKET or not isinstance(receipt.get('versionId'), str)
            or not receipt['versionId'] or not re.fullmatch(r'[a-f0-9]{64}', receipt.get('sha256', ''))
            or type(receipt.get('bytes')) is not int or receipt['bytes'] < 0
            or not receipt.get('key', '').startswith('research-checkpoints/')):
        raise ValueError('Expected an original frozen private checkpoint receipt')
    output = Path(output).resolve()
    if not output.is_relative_to(ROOT.resolve()) or output == ROOT.resolve():
        raise ValueError('Restore must remain inside project .codex')
    output.parent.mkdir(parents=True, exist_ok=True)
    if output.exists():
        raise FileExistsError('Restore never overwrites an existing file')
    # Original AWS version IDs are provenance only. R2 receives the exact key;
    # byte count and full SHA-256, not an invented R2 version, prove equality.
    body = client.get_object(Bucket=receipt['bucket'], Key=receipt['key'])['Body']
    temporary = None
    try:
        with tempfile.NamedTemporaryFile(dir=output.parent, delete=False) as file:
            temporary = Path(file.name)
            digest, size = hashlib.sha256(), 0
            while chunk := body.read(1024 * 1024):
                digest.update(chunk)
                size += len(chunk)
                file.write(chunk)
        if size != receipt['bytes'] or digest.hexdigest() != receipt['sha256']:
            raise ValueError('R2 checkpoint differs from original receipt')
        os.link(temporary, output)
    finally:
        body.close()
        if temporary is not None:
            temporary.unlink(missing_ok=True)
    return {'sha256': receipt['sha256'], 'bytes': size, 'originalVersionRetainedAsProvenance': True}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--credentials', required=True)
    parser.add_argument('--receipt', type=Path, required=True)
    parser.add_argument('--output', type=Path, required=True)
    args = parser.parse_args()
    os.environ.update(SOILIE_RESEARCH_STORE='r2', SOILIE_R2_ENDPOINT=ENDPOINT,
                      SOILIE_R2_CREDENTIAL_FILE=args.credentials)
    print(json.dumps(restore(research_client(), json.loads(args.receipt.read_bytes()), args.output)))


if __name__ == '__main__':
    main()

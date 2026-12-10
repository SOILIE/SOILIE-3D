#!/usr/bin/env bash
set -euo pipefail
if (( $# == 0 )); then
  echo 'Usage: bash scripts/run-method.sh -m serverless.<module> [arguments...]' >&2
  exit 2
fi
repo="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/.." && pwd)"
cd -- "$repo"
exec "${SOILIE_PYTHON:-python3}" -B "$@"

#!/usr/bin/env bash
set -euo pipefail
repo="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/../.." && pwd)"
if [[ "${1:-}" == --help ]]; then
  echo 'Usage: build-runtime.sh [repository-root [output-path]]'
  exit 0
fi
repository="$(cd -- "${1:-$repo}" && pwd)"
output="${2:-$repository/.codex/runtime}"
if [[ "$output" != /* ]]; then output="$PWD/$output"; fi
cd -- "$repository"
exec "${SOILIE_PYTHON:-python3}" -B -m serverless.compiler.build_runtime --repository "$repository" --output "$output"

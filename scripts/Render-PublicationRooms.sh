#!/usr/bin/env bash
set -euo pipefail
repo="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/.." && pwd)"
cd -- "$repo"
if [[ "${1:-}" == --help ]]; then
    echo "Usage: Render-PublicationRooms.sh [--threads N] | --prepare [builder options]"
    echo "Run or resume the selected-room visual exports using the private, pinned Linux runtime map."
    echo "Use --prepare --help to list runtime preparation options."
    exit 0
fi
if [[ "${1:-}" == --prepare ]]; then
    shift
    python_bin="${SOILIE_RENDER_PYTHON:-$repo/.codex/campaign-env-20261023/bin/python}"
    exec "$python_bin" -B -m serverless.benchmark.prepare_publication_runtimes "$@"
fi
python_bin="${SOILIE_RENDER_PYTHON:-$(python3 -c 'import json; print(json.load(open(".codex/publication-render-20261209/runtimes.json"))["python"])')}"
exec "$python_bin" -B -m serverless.cloud_benchmark.run_publication_renders "$@"

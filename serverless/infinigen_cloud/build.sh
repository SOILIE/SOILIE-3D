#!/usr/bin/env bash
# Run in Linux (or WSL from Windows) so chained Blender .so links survive.
set -euo pipefail
if [[ "${1:-}" == --help ]]; then
  echo 'Usage: bash serverless/infinigen_cloud/build.sh'
  echo 'Requires the pinned .codex Infinigen, Python dependencies and Linux Blender contexts.'
  exit 0
fi
repo="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/../.." && pwd)"
cd -- "$repo"
revision="$(git -C .codex/infinigen rev-parse HEAD)"
if [[ "$revision" != fb7991e06580639202a4687937082cb63e931eb0 ]] ||
   [[ -n "$(git -C .codex/infinigen diff --name-only HEAD)" ]]; then
  echo 'Pinned, unchanged Infinigen source required' >&2
  exit 1
fi
image=soilie-infinigen-timing:pilot
docker build --platform linux/amd64 --provenance=false -t "$image" \
  --build-context infinigen=.codex/infinigen \
  --build-context dependencies=.codex/infinigen-env/lib/python3.10/site-packages \
  --build-context blender=.codex/tools/blender-3.6.0-linux-x64 \
  --build-context backend=serverless serverless/infinigen_cloud
bytes="$(docker image inspect "$image" --format '{{.Size}}')"
if (( bytes >= 9500000000 )); then
  echo 'Image exceeds the 9.5 GB safety gate' >&2
  exit 1
fi
usage="$(docker run --rm --network none --entrypoint du "$image" -sx -B1 /)"
unpacked="${usage%%[[:space:]]*}"
if (( unpacked >= 9000000000 )); then
  echo 'Unpacked filesystem exceeds image safety margin' >&2
  exit 1
fi
docker run --rm --entrypoint /opt/blender/blender "$image" \
  --background --threads 4 --python-use-system-env --python-exit-code 2 \
  --python-expr "import infinigen, gin, scipy; from serverless.benchmark.infinigen_task import controlled_role_counts; print(controlled_role_counts('bedroom', 3))"
docker run --rm --network none --entrypoint python3 "$image" \
  -c "from serverless.infinigen_cloud.handler import request_parameters; print(request_parameters(dict(condition='controlled', roomType='bedroom', index=0)))"
echo "Image ready: $bytes stored bytes; $unpacked unpacked filesystem bytes"

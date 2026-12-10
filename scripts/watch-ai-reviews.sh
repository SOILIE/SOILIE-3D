#!/usr/bin/env bash
set -euo pipefail
script_dir="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)"
exec "${SOILIE_PYTHON:-python3}" -B "$script_dir/watch_local_progress.py" reviews "$@"

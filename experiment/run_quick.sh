#!/bin/bash
set -euo pipefail
root="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd -P)"
cd "$root"
python="$root/.venv/bin/python"
exec "$python" "$root/benchmark.py" run --quick "$@"

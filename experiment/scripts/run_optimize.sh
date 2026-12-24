#!/bin/bash
# Phase 17: optimize.json の変更を 1 項目ずつ測る。本測定とは別の測定 ID に保存する。
set -uo pipefail
cd "$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/.." && pwd -P)"
step() {
  .venv/bin/python benchmark.py run --phase "optimize:$1" --engines "$2" --suites "$3"
  rc=$?
  echo "[$(date '+%F %T')] optimize:$1 終了コード ${rc}"
  [[ $rc == 0 ]] || ./stop_muse.sh
}
step base muse_on speed
step kv_q4 muse_on speed
step draft3 muse_on speed
step prefix4 muse_on agent
step effort_low muse_on reasoning,rag
# gemma_long は時間の都合で省いた。測る場合: step gemma_long gemma reasoning
echo "OPTIMIZE_DONE"

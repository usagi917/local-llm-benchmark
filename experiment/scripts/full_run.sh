#!/bin/bash
# フル測定を speed → 能力系 → 連続推論 の順に、新しい測定 ID で進める。
# ENGINES="gemma muse_off muse_on" のように指定すると、その構成だけを測る。
# 途中で止まったら RUN_ID=<測定ID> を付けて再開する。
set -uo pipefail
cd "$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/.." && pwd -P)"
py=.venv/bin/python
run_id=${RUN_ID:-}
# 以前の簡易測定などの ID を、この測定の ID と取り違えない。
[[ -z $run_id ]] && rm -f run/progress.json
step() {
  local args rc
  for try in 1 2 3; do
    args=(--suites "$1")
    [[ -n ${ENGINES:-} ]] && args+=(--engines $ENGINES)
    [[ -n $run_id ]] && args+=(--resume "$run_id")
    "$py" benchmark.py run "${args[@]}"
    rc=$?
    [[ -z $run_id && -f run/progress.json ]] && run_id=$(sed -n 's/.*"run_id": "\([^"]*\)".*/\1/p' run/progress.json)
    echo "[$(date '+%F %T')] $1 終了コード ${rc}（測定 ${run_id:-未開始}）"
    [[ $rc == 0 ]] && return 0
    ./stop_muse.sh
    [[ -z $run_id ]] && break
    sleep 60
  done
  echo "[$(date '+%F %T')] $1 を完了できないため中断"
  exit 1
}
step speed,input_length
step japanese,reasoning,agent,rag,business,structured,coding,rsi
step soak
echo "[$(date '+%F %T')] フル測定の全段階を終了（測定 ${run_id}）"

#!/bin/bash
# 追加構成の測定。使い方: scripts/run_extra.sh <構成> <スイート一覧> [<スイート一覧>...]
# 1 つの測定 ID に段階ごとに追記する。途中で止まったら RUN_ID=<測定ID> を付けて同じ引数で再開する。
set -uo pipefail
cd "$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/.." && pwd -P)"
py=.venv/bin/python
engine=$1; shift
run_id=${RUN_ID:-}
say() { echo "[$(date '+%F %T')] $engine $*"; }

# 空きメモリ 3% 未満が 30 秒続いたら、この測定だけを中断する。
guard() {
  local low=0 pct
  while kill -0 "$1" 2>/dev/null; do
    pct=$(memory_pressure -Q | sed -n 's/.*percentage: \([0-9]*\)%.*/\1/p')
    if [[ -n $pct && $pct -lt 3 ]]; then low=$((low + 1)); else low=0; fi
    if [[ $low -ge 6 ]]; then say "空きメモリ不足のため中断"; touch run/memory_stop; kill -INT "$1"; return; fi
    sleep 5
  done
}

rm -f run/memory_stop
for suites in "$@"; do
  for try in 1 2 3; do
    args=(--suites "$suites" --engines "$engine")
    [[ -n $run_id ]] && args+=(--resume "$run_id")
    "$py" benchmark.py run "${args[@]}" &
    pid=$!
    guard "$pid" & watcher=$!
    wait "$pid"; rc=$?
    kill "$watcher" 2>/dev/null
    [[ -z $run_id ]] && run_id=$(sed -n 's/.*"run_id": "\([^"]*\)".*/\1/p' run/progress.json)
    say "$suites 終了コード ${rc}（測定 ${run_id}）"
    [[ $rc == 0 ]] && continue 2
    [[ -e run/memory_stop ]] && exit 1
    sleep 60
  done
  say "$suites を完了できないため中断"
  exit 1
done
say "全段階を終了（測定 ${run_id}）"

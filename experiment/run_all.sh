#!/bin/bash
set -euo pipefail
root="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd -P)"
cd "$root"
python="$root/.venv/bin/python"
if [[ ! -f results/frozen.json ]]; then
  "$python" "$root/evaluate.py" freeze
fi
status=0
"$python" "$root/benchmark.py" run "$@" || status=$?
# 測定済みの試行にエラーが残る場合だけ、途中結果を集計する。
if [[ "$status" -ne 0 && "$status" -ne 3 ]]; then
  exit "$status"
fi
if "$python" "$root/evaluate.py" --help | grep -E '(^|[[:space:]{,])score([[:space:]},]|$)' >/dev/null; then
  "$python" "$root/evaluate.py" score || status=$?
fi
"$python" "$root/evaluate.py" code-export || status=$?
echo '生成コードを確認してください。確認後に .venv/bin/python evaluate.py code-approve <確認済みSHA…> を実行します。'
"$python" "$root/evaluate.py" judge-export || status=$?
echo '匿名回答を採点後に .venv/bin/python evaluate.py judge-import <scores.json> を実行してください。'
# 過去の統合測定ではなく、いま測定した ID のレポートを作る。
run_id="$(sed -n 's/.*"run_id": "\([^"]*\)".*/\1/p' run/progress.json 2>/dev/null || true)"
"$python" "$root/generate_report.py" ${run_id:+--run "$run_id"}
echo "採点後のレポート更新は .venv/bin/python generate_report.py${run_id:+ --run $run_id} です。"
exit "$status"

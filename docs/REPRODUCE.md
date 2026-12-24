# 再現手順と安全上の注意

[論文形式の本文に戻る](../README.md)

コマンドは `experiment/` に移動してから実行します。以下のパスも、このフォルダからの相対パスです。

```sh
cd experiment
```

## 公開データから表と図を作り直す（モデル不要）

Python 3.12 だけで動きます。

```sh
python3.12 scripts/paired_analysis.py --check   # 表と図が測定記録と一致するか確認
python3.12 scripts/paired_analysis.py           # 表と図を作り直す
python3.12 generate_report.py --run 20261224-123646-418069-merged   # 集計表とダッシュボードを作る
```

測り直したあとに一致を確認する場合は、先に最後のコマンドで集計表を公開版に戻してください。このコマンドで作られる `reports/benchmark_dashboard.html` を開くと、本測定の全回答と採点理由をオフラインで確認できます。

## 自分の Mac で測り直す

Apple Silicon の Mac、uv、起動済みの Ollama、TypeScript の採点用に Node.js と `tsc` が必要です。モデルの取得には合計約60GBの空き容量を使います。

```sh
uv venv --python 3.12 .venv
uv pip install --python .venv/bin/python -r requirements.lock
export HF_HUB_CACHE="$PWD/models/hf"
.venv/bin/muse-inference pull glimmer_1_5
ollama pull gemma4:12b
ollama pull qwen4:35b-a3b-nvfp4

.venv/bin/python -m unittest discover -s tests
./run_quick.sh           # 動作確認

# 本測定。公開した測定と同じく、3構成を測ってから Qwen を別に測り、統合する
ENGINES="gemma muse_off muse_on" scripts/full_run.sh
ENGINES=qwen scripts/full_run.sh

# 3構成と Qwen のそれぞれで、統合の前に行う
.venv/bin/python evaluate.py code-export --run <測定ID>
#   results/runs/<測定ID>/code_review/ の中身を読み、確認したコードだけを承認する
.venv/bin/python evaluate.py code-approve --run <測定ID> <確認したSHA…>
.venv/bin/python evaluate.py score --run <測定ID>
.venv/bin/python benchmark.py run --suites coding_repair --engines <その測定の構成> --resume <測定ID>
#   修正されたコードも、code-export から score までを同じ手順で繰り返す（修正は最大2回）

# 統合し、主観採点をしてから集計する
.venv/bin/python merge_runs.py <3構成の測定ID> <Qwen の測定ID>
.venv/bin/python evaluate.py judge-export --run <統合した測定ID>
#   results/runs/<統合した測定ID>/judge/bundle.json の匿名回答を採点し、結果を JSON にまとめる
.venv/bin/python evaluate.py judge-import --run <統合した測定ID> <採点結果.json>
.venv/bin/python evaluate.py score --run <統合した測定ID>
.venv/bin/python generate_report.py --run <統合した測定ID>
```

測定は長時間かかり、途中で止めたら、同じ `ENGINES` に `RUN_ID=<測定ID>` を加えて実行すると再開できます。測定 ID は画面に表示されます。`--run` を省くと、別の測定が選ばれることがあるため、必ず測定 ID を指定してください。`scripts/paired_analysis.py` は公開済みの測定専用です。電源を接続し、他の重い処理を止めてください。

## 安全上の注意

- **モデルが書いたコードを実行します。** 実行前に `code_review/` の内容を必ず読み、確認したものだけを `evaluate.py code-approve` で承認してください。macOS の `sandbox-exec` で通信とファイルの読み書きを制限しますが、完全な隔離ではありません。
- 測定時の承認記録は `approved_original.json` という名前で残し、効力をなくしてあります。公開データを再採点する場合も、自分で確認して承認するまで、コードは静的評価のみになります。その状態で同梱の測定に `evaluate.py score` を実行すると `scores.jsonl` が上書きされ、表との一致確認が失敗します。`git checkout -- results` で戻せます。
- Muse のサーバーは `127.0.0.1` だけで待ち受けます。Ollama の待受先は利用者の設定に従うため、`OLLAMA_HOST` が外部に開いていないか確認してください。どちらも認証はなく、外部に公開しないでください。
- `requirements.lock` は測定時の版を固定したものです。`transformers` 5.18.0 には、同梱のサーバー機能（`transformers serve`）に既知の脆弱性 CVE-2026-145808 があります（修正版 5.25.0）。この測定では使いませんが、この環境で `transformers serve` を起動しないでください。

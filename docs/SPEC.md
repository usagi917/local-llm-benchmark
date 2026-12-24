# ローカルLLMベンチマーク 仕様書 v1（2026-12-23）

> 測定方法と採点基準を定めた、測定時の仕様書です。公開用に、作業分担、シェルスクリプト、画面デザインの節（§6〜8）を除きました。文中のパスは、`docs/` と README を除き `experiment/` からの相対パスです。

Python 3.12 標準ライブラリのみ（追加依存禁止）。
モデル名・URL・回数・上限はすべて config.json から読む。コメントと UI 文言は日本語。

## 0. 確認済み事実（実機・導入済みコード由来）
- M4 / 32GB / macOS 27.3.1。Ollama 0.40.25 `gemma4:12b`（nvfp4, runner=mlx, thinking true/false）。
- muse-inference 0.1.0rc7（.venv）。モデル ID は /v1/models から取得（`glimmer_1_5`）。`/health` あり。
- Muse: `temperature` 0〜2（省略時 0.0）、`seed` は 1 以上、`reasoning_effort` low/medium/high/xhigh（省略時 xhigh、無効化不可）、
  `response_format` は text 以外 400、`tool_choice` は auto/none のみ。reasoning は `delta.reasoning_content`。
  usage は `stream_options.include_usage=true` のとき最後の choices が空の chunk。`prompt_tokens_details.cached_tokens`、
  `completion_tokens_details.reasoning_tokens`（無い場合あり）。reasoning は max_tokens を消費する。
- Muse のサーバ計測値: 要求ヘッダ `x-muse-inference-timings: 1` → 同名応答ヘッダに JSON（ttft_ms, prefill_tok_s, decode_tok_s）。
  非ストリーミングのときだけ付く。
- Muse の tools 使用時は本文が最後にまとめて届くことがある（TTFT 比較に使わない）。
- Ollama: /api/chat は `think`、`options.num_ctx/num_predict/temperature/seed/top_p/top_k`、`tools`、`keep_alive`。
  `eval_count` は thinking を含む。既定でプロンプトキャッシュが効き `prompt_eval_cached_count` が返る。
  キャッシュが効くと prompt_eval_count / prompt_eval_duration は無意味な値になる。
- Ollama のツール呼び出しは `message.tool_calls[].function.{name,arguments(dict)}`、結果は role=tool + `tool_name`。
  Muse は OpenAI 形式（arguments は JSON 文字列、role=tool + `tool_call_id`）。差はエンジン層で吸収する。
- RSS は Metal 確保分を含まない。phys_footprint を使う（Gemma で RSS 2.8GB / footprint 7.9GB）。
- Muse の推論本体は子プロセス `muse_glimmer_batching_worker`。起動 stderr に `draft block N, up to M proposals per round` が出る。

## 1. 測定構成（config.json の engines）
| id | 表示名 | 起動 |
|---|---|---|
| gemma | Gemma 4 12B | Ollama（既存サービスを利用。サービス自体は起動も終了もしない。終了時は当該モデルのアンロードのみ） |
| muse_off | Muse Glimmer 1.5 30B（DFlash OFF） | muse-inference serve … --no-dflash |
| muse_on | Muse Glimmer 1.5 30B（DFlash ON） | muse-inference serve … --dflash |

Muse 共通: `--host 127.0.0.1 --context 8192 --concurrency 1 --prefix-cache-entries 0`。kv-storage は未指定（基本測定）。
環境変数 `HF_HUB_CACHE=<project>/models/hf`、`HF_HUB_OFFLINE=1`。ポートは 8000 から順に空きを探す。
stderr/stdout は logs/ に日時付きで保存。二重起動防止と停止は run/muse.json の pid + プロセス開始時刻 + コマンド行の照合で行い、
自分が起動したプロセス（とその子）以外には信号を送らない。Gemma と Muse を同時にロードしない（ロード前に相手の停止とメモリ解放を確認。
Ollama に他のモデルがロードされていたら、アンロードせずエラーで止まる）。

プロファイル（config.json の profiles）:
- `speed`: temperature 0, seed 42, max_tokens 1536, Gemma think=false / Muse reasoning_effort=low
- `capability`: temperature 0, seed 42, max_tokens 4096, Gemma think=true / Muse medium
- `recommended`: temperature 1.0, top_p 0.95, top_k 64, seed 42, max_tokens 4096, Gemma think=true / Muse medium（各モデルの公式サンプリング値）
timeout_s 900。context 8192（入力 8k のときだけ別枠 `ctx16k` で全構成 16384）。

キャッシュ対策: 全リクエストの system 先頭に `[測定ID: <8桁hex>]` を付ける。値は (suite,item,rep) から決定的に作り全構成で同一。
ただし run_id は混ぜる。cached tokens は必ず記録し、Muse は 0、Gemma は 8 以下でなければ `cache_warning: true`。

## 2. データセット（datasets/*.jsonl、1行1問、UTF-8）
```
{"id":"ja-001","suite":"japanese","category":"敬語","title":"…","system":null|str,"prompt":str,
 "profile":"capability","max_tokens":null|int,"tools":null|[name…],"doc_ids":null|[…],
 "display_category":"日本語|コーディング|JSON|RAG|推論|業務処理|エージェント",
 "checks":[{"type":…,"axis":…,…}], "judge":null|{"axes":{"自然さ":"4点満点の基準文"…}}, "reference":…}
```
suite と最低数: speed 6 / input_length 5（128,512,2048,4096,8192 目標。同一の日本語文書の先頭を切り出し末尾に同じ質問）/
japanese 22 / business 17（企業10・医療事務7）/ structured 20 / rag 12 / coding 10 / reasoning 10 / agent 10 / rsi 6 / soak 3。
内容はユーザー要件の各項目を1問以上で網羅する（非公開の依頼文）。すべて架空データ。診断・治療の判断は扱わない。
正解は作成時に検算し、曖昧で複数正解になる問題は作らない。ウォームアップ用と soak 用の質問は採点問題と別にする。

checks は決定的な Python 採点。型は最低限: exact, contains_all, contains_none, regex, number_equals, char_count(min,max),
line_count, json_valid, json_schema（必要なサブセットを自前実装）, json_fields(期待値辞書), markdown_table(列), refusal_or_unknown, choice。
空白・全半角・桁区切りの正規化方法は evaluators のコードと docstring に固定する。各 check は 0〜1 を返す。
主観項目（自然さ・表現力・要約の質・可読性など）だけ judge に出す。0〜4 の5段階、段階ごとの基準文を問題ごとに書く。

freeze: `evaluate.py freeze` が datasets/ と prompts/ と採点コードと config の scoring 節の SHA-256 と時刻を results/frozen.json に書く。
benchmark.py のフル実行は frozen.json と一致しないと開始しない（--quick は対象外）。

### 構造化出力
20件。スキーマは氏名・部署・日付・金額・数量・null になるべき欄など。集計: 構文成功率、スキーマ適合率、欄単位正答率、数値/日付完全一致率、
null 正答率、存在しない情報の生成率、説明文混入率（コードフェンスだけの場合は「フェンス混入」として区別し、フェンスを剥がして構文判定した値も別に出す）。

### RAG
datasets/docs/*.md に就業規則・休暇（新旧）・経費精算（新旧）・稟議・出張・FAQ・社内通知。問題ごとに固定の検索結果（doc_ids＋無関係文書）を全構成に同じ順で与える。
根拠の文書名・条項番号の引用を機械採点。検索機能自体は評価しない。入力は 5000 トークン程度まで。

### コーディング
10問（要件の10種）。Python は関数 + 隠しテスト、TypeScript は tsc --noEmit --strict + node で実行、SQL は sqlite3 で実行。
生成コードの実行は2段階: (1) `evaluate.py code-export` がモデル名なしのコード束 results/runs/<id>/code_review/<sha256>.{py,ts,sql} を出す
(2) 人間/レビュアが確認した sha を `evaluate.py code-approve <sha…|--all-listed>` で承認 (3) 承認済みだけ実行。
実行は sandbox-exec（ネットワーク禁止、ホーム読み取り禁止＝必要な処理系と作業一時ディレクトリだけ許可、書き込みは一時ディレクトリのみ）
＋ CPU 時間・壁時計 10 秒・出力上限・最小の環境変数。sandbox が使えなければ「静的評価のみ」と記録し、実行済みとしない。
初回不合格の問題は `benchmark.py run --suites coding_repair` で、失敗したテスト出力を渡し最大2回修正させ、同じ承認手順で再評価する。

### エージェント
モックツール search_documents, get_calendar, calculate, read_mock_data, update_mock_task, validate_result（src/evaluators/mock_tools.py。
状態は問題ごとに新規、calculate は ast の四則演算のみ）。最大 8 ステップ。ツールのエラーを返して復帰を見る問題、情報不足で質問すべき問題、
途中で条件が変わり計画修正が必要な問題を含む。終了時の状態と最終回答を機械採点。
記録: ツール選択正答、引数正答、完遂、エラー復帰、不要呼び出し数、時間、ループ（同一呼び出し3回以上 or 上限到達）。

### RSI（反復改善への適性。「自己改善の実証」とは書かない）
6課題（情報抽出2・制約付き要約2・正規表現作成2。コード実行はしない。正規表現は別プロセス＋timeout で評価）。
初回→採点→誤りの内容を提示→改善案→改善後の指示/回答→再採点、最大3回。最後に改善後の指示を未使用データ（holdout）に適用。
正解・採点コードはモデルに見せず変更もさせない。フィードバックには誤りの種類と該当箇所だけを書き、正解値は書かない。

## 3. 記録形式（results/runs/<run_id>/raw.jsonl、1試行1行、逐次 flush+fsync）
```
{"schema":1,"run_id","key":"<engine>|<profile>|<suite>|<item>|<rep>","engine","profile","suite","item_id","rep","phase":"baseline|optimize:<name>",
 "started_at","status":"ok|error|timeout","error":null|str,"retry_count",
 "answer":str,"tool_trace":[…],"finish_reason":"stop|length|tool_calls|…","truncated":bool,
 "client":{"ttft_any_s","ttft_visible_s","total_s","gen_tps","visible_chars","ja_chars_per_s","sec_per_1000_chars"},
 "server":{"gen_tps","prompt_tps","load_s","ttft_s","source":"ollama_api|muse_header|null"},
 "tokens":{"prompt","completion","reasoning","cached"},
 "mem":{"proc_footprint_peak_mb","system_used_mb","swap_used_mb_before","swap_used_mb_after","free_pct_min"},
 "thermal":str|null,"power":str,"cache_warning":bool,"steps":[…]}
```
取れない値は null。推測で埋めない。thinking / reasoning の本文はメモリ上でも連結せず、どこにも保存しない（文字数と時刻だけ）。
定義:
- ttft_any = 送信〜最初の生成（思考含む）。ttft_visible = 送信〜空白以外の本文の最初の1文字。
- client.gen_tps = (completion_tokens − 1) / (最後の生成イベント時刻 − 最初の生成イベント時刻)。SSE イベント数は使わない。
- ja_chars_per_s = 本文の文字数 / (最後の本文時刻 − 最初の本文時刻)。sec_per_1000_chars はその逆数×1000。
  別に全体基準 chars / total_s も集計で出す（思考時間込みの体感速度）。
- server.gen_tps: Ollama は eval_count/(eval_duration/1e9)。Muse は同じ問題を非ストリーミングで1回追加実行（suite=`speed_server`）して取る。
  Ollama で cached>8 の prompt_tps は null。
- メモリは proc_pid_rusage(RUSAGE_INFO_V4 以降) の ri_phys_footprint を対象プロセス木で合計し 1 秒間隔で採取。
  Gemma はモデルの runner プロセス、Muse は serve プロセス + 子。swap は sysctl vm.swapusage、系全体は vm_stat / memory_pressure。
- ロード時間: 共通指標は「未ロード状態で起動/ロード開始〜最初の生成トークン」。各サーバの自己申告値は別欄。sessions.jsonl に記録。

results/runs/<run_id>/ には raw.jsonl, sessions.jsonl（起動・ロード・メタデータ・コマンド行）, manifest.json（条件・版・モデル hash）,
scores.jsonl（evaluate の出力）, judge/ を置く。最新結果を results/benchmark_raw.jsonl と results/benchmark_summary.csv に複製。過去 run は消さない。

scores.jsonl: `{"key","suite","item_id","engine","checks":[{type,axis,score,detail}],"judge":{axis:{score,reason}}|null,"score":0..1|null,"static_only":bool,"metrics":{}}`

## 4. 実行制御（benchmark.py）
`run [--suites …] [--engines …] [--quick] [--resume RUN_ID|latest] [--phase …]`、`status`。
- 完了済み key（status=ok または確定した timeout）は再実行しない。error は次の resume で再試行。
- 接続エラーだけ 1 回リトライ。タイムアウトは無条件リトライしない。
- 進捗: 完了/総数・割合・経過・残り概算を標準出力と run/progress.json に出す。
- 速度系は3ラウンド。ラウンドごとに構成順を回す（ABC, BCA, CAB）。各起動後にウォームアップ2回（記録するが集計外 suite=warmup）。
  構成切替時は冷却 cooldown_s（既定 120）。thermal が nominal でなければ最大 600 秒待つ。
- 能力系は 1 回ずつ。`recommended` は能力系から config で指定した代表 12 問だけ。
- soak: 構成ごと 15 分、開始前に冷却 600 秒。固定3問を循環（speed プロファイル、max_tokens 512）。
  窓 0–1分 / 4–6分 / 9–11分 / 14–15分 の中央値を集計。
  中止条件: swap 増加 > 6GB、memory free < 5%、thermal が serious 以上。中止理由を記録。
- thermal は `pmset -g therm` と、取れる場合は NSProcessInfo.thermalState（ctypes/objc、失敗したら null）。sudo 不要の範囲だけ。
- caffeinate -i -w <自分のpid> を子として起動。恒久設定は変えない。
- SIGINT/SIGTERM で自分の Muse を止め、Gemma をアンロードして終了。

## 5. 総合採点（結果を見る前に確定。config.json の scoring 節）
- 日本語 20: 6軸（自然さ20 読解力20 正確性20 指示遵守20 表現力10 幻覚の少なさ10）を、軸ごとに該当 check/judge の平均で出し 100 点換算 ×0.20
- 推論 15: reasoning の平均点
- コーディング 15: 0.6×初回全テスト合格率 + 0.3×テストケース合格率の平均 + 0.1×judge（可読性・指示遵守）
- 実務 15: business 平均、structured 総合（0.2 構文 + 0.2 スキーマ + 0.6 欄正答）、rag 平均 の単純平均
- エージェント 10: 0.6×完遂率 + 0.2×ツール選択 + 0.2×引数
- 速度 15: 日本語全体基準 chars/total_s（speed の日本語2問の中央値）8点=min(1,x/40)、ttft_visible 中央値 3点（≤1秒で1、≥30秒で0、対数補間）、
  能力系1問の完了時間中央値 4点（≤10秒で1、≥180秒で0、対数補間）
- メモリ・安定 10: footprint ピーク/物理メモリ 4点（≤25%で1、≥75%で0）、swap 増加 2点（0 で1、≥4GB で0）、
  soak 速度低下 2点（0%で1、≥50%で0）、エラー+timeout 率 2点（0%で1、≥10%で0）
欠測は 0 点にせず除外し、「測定できた配点に対する得点」と「全構成共通で測れた項目だけの得点」を両方出す。
RSI は別掲（総合点に入れない）。structured の fence は、剥がした後で構文判定する（混入率は別掲）。

judge: `evaluate.py judge-export` が構成名を伏せ、問題ごとに順序を無作為化した results/runs/<id>/judge/bundle.json と、
別ファイル judge/key.json（開封は採点後）を出す。同一文面の回答は1つに統合する。`judge-import <scores.json>` で取り込み、理由も保存。

## 9. 追補 v1.1（実測前・データセット凍結前の確定。§1〜8 より優先）
1. メモリ: Muse は重みを mmap するため footprint に含まれない（実測 footprint 1.3GB / RSS 14〜18GB）。Gemma は逆（RSS 2.8GB / footprint 7.9GB）。
   mem に `proc_rss_peak_mb` と `proc_mem_peak_mb` を追加する。proc_mem = 各プロセスの max(RSS, footprint) の合計（同時刻の採取値のピーク）。
   比較・採点・タイルは proc_mem_peak_mb を使い、「下限寄りの推定（推定ラベル）」と注記。footprint と RSS は実測として詳細に併記する。
2. timeout_s は 1500（DFlash OFF の予備実測が約 6.4 tok/s のため）。
3. RAG と input_length を含む全問で、入力トークン + max_tokens ≤ 8192 とする。RAG 文書込みの入力は 3,500 トークン以下
   （日本語 1 文字 ≒ 1 トークンと保守的に見積もる）。input_length の約4096は max_tokens 512、ctx16k の約8192も 512。
4. 能力系の実行順は engine 単位で gemma → muse_on → muse_off（途中でも使える結果を先に得るため）。速度系は従来どおり回転。
5. ダッシュボードのタイル指標:
   - 総合評価: 「全構成共通で測れた項目だけの得点」（100点換算）の首位と点数。共通配点が 100 未満なら「共通 NN 点分で算出」と添える。
   - 最速: speed の日本語2問の「本文文字数 / total_s」中央値の首位。補足に client.gen_tps 中央値。
   - 日本語 / コーディング: §5 の当該 100 点換算の首位。
   - メモリ効率: 能力系と速度系を通じた proc_mem_peak_mb 最大値が最小の構成。
   - DFlash-2倍率: speed 6問それぞれの client.gen_tps 中央値の ON/OFF 比の中央値。補足に最小〜最大。
   値が無い構成は順位から外し、全構成で無ければ N/A。同点は並べて表示する。

## 10. 結合契約 v1.2（実装済みの実物に合わせた正本。§1〜9 より優先）
- config: `engines.<id>.name` が表示名。`scoring` の構造は config.json の実物が正本（weights は japanese/reasoning/coding/practical/agent/speed/stability）。
  集計は配点・しきい値を必ず manifest.config.scoring から読み、コードに固定値を持たない。
- manifest: `physical_memory_mb`、`models.<engine>`（metadata）、`macos`、`python`、`frozen`、`config`、`quick`、`phase`、`engines`(ID の配列)。
- sessions.jsonl: `event`= start / stop / soak_start / soak_end / soak_error。start 行に `load_s`, `server_load_s`, `context`, `metadata`
  （`size_bytes`, `model_hash`, `version`, `dflash_evidence`, `details`）。モデル容量は metadata.size_bytes。
- scores.metrics: coding = `compiled, passed, test_pass_rate, api_error, failures, repairs, time_to_correct_s`、
  agent = `completed, tool_selection, arguments, unnecessary_calls, error_recovery, loop, total_s`、
  structured = `json_valid`（フェンス除去後）, `raw_valid, fence, explanation, schema_valid, field_accuracy, number_accuracy, date_accuracy, null_accuracy, hallucination`、
  rsi = `initial, final, gain, holdout, rounds, time_to_improve_s, repeated_errors, new_error_rate`。集計は回答から再判定せず、この値を使う。
- 日本語速度の対象は speed の item のうち `lang` が "ja" のもの（speed-001, speed-002）。datasets の speed 各問に `lang`: ja/en/python/typescript/json を持たせる。
- soak の1回目の試行からの経過は raw の `soak_elapsed_s`（その soak セッション開始から当該試行の開始までの秒）を使う。中断した soak は最初からやり直し、
  前回分は `soak_session` 番号で区別して集計は最後のセッションだけを使う。
- RSI・warmup・recommended は総合点（メモリ・失敗率を含む）に入れない。
- timeout（モデルが時間内に終えられなかった）は能力系で 0 点、error（基盤側の失敗）は欠測。両方の件数を必ず表示する。
- latest の選択は「raw.jsonl の更新時刻が最も新しい run」で全ツール共通。quick の run は、run 指定がない限り、フル run があれば選ばない。

## 11. 追補 v1.3（簡易測定の結果を受けた凍結前の確定）
- Gemma の cached は定型部分（テンプレートと「[測定ID: 」）だけで 9〜11 になる。cache_limit は 16。入力処理速度は (prompt_eval_count − cached) / prompt_eval_duration。
- 1問の中で会話が続く agent / rsi では、Gemma（Ollama）は会話内のキャッシュが効き、Muse は `--prefix-cache-entries 0` のため毎回全文を処理する。
  所要時間の比較ではこの条件差を明記し、設定変更の測定で Muse の prefix cache ON を測る。
- input_length は Muse の実トークナイザーで 238 / 532 / 2064 / 4095 / 8197 トークン（定型部分込み）。5問目は ctx16k。
- 本測定の順序: speed・input_length → 能力系（gemma → muse_on → muse_off）→ soak。

### 追補（2026-12-24）
- `generate_report.py` だけは、測定 ID の指定がないとき統合測定を優先する（§10 の「全ツール共通」の例外）。

"""集計済みの値を CSV、Markdown、オフライン HTML で共有する。"""

import csv
import io
import json
from html import escape
from itertools import groupby
from pathlib import Path

from .aggregate import FIELDS

HERE = Path(__file__).parent
EMPTY = "まだ測定結果がありません。./run_all.sh を実行してください。"
PURPOSES = ("日常チャット", "日本語の文章作成", "社内AIチャットボット", "RAG", "医療法人の事務支援",
            "JSON構造化出力", "コーディング", "ローカルAIエージェント", "RSI・自己改善ループの研究",
            "夜間の無人バッチ処理", "企業向けローカルLLM導入", "API利用料削減を目的としたローカル処理")
NOTES = (
    "生成速度は（出力トークン数 − 1）÷ 最初から最後の生成イベントまでの秒数。"
    "サーバー値は Ollama の eval_count ÷ (eval_duration / 1e9)、Muse の別測定の応答ヘッダ。"
    "トークナイザーが異なるため、本文文字数 ÷ 回答完了時間も併記。",
    "TTFT は思考を含む最初の生成と本文の最初の非空白文字を区別。"
    "速度測定では Gemma と Qwen の思考を無効化し、Muse は low。能力測定では思考ありと medium。"
    "Gemma の補足構成は能力測定でも思考なし。Qwen の推奨設定は top_k 20。"
    "思考は本文表示を遅らせ、出力上限を消費する。ツール使用時は本文が一括で届く場合がある。",
    "比較用ピークメモリは各プロセスの RSS と footprint の大きい方を同時刻に合計したピークで、下限寄りの推定。"
    "RSS と footprint の実測値を別掲。DFlash-2倍率のタイルは各速度問題の ON と OFF の生成速度中央値の比を取り、その中央値を表示。",
    "ウォームアップは除外。速度と時間は中央値、ピークメモリと採点用スワップ増減は最大、"
    "率は平均。標準偏差は母標準偏差。N/A は欠測。静的評価のみのコードは実行合格率に含めない。",
    "総合評価と全構成共通はそれぞれ測定できた配点と共通の配点を100点換算。"
    "推奨設定での測定と反復改善への適性（RSI）は総合点の対象外。"
    "能力系ではタイムアウトは0点、基盤エラーは欠測。件数は総合点の対象外を含む全試行からウォームアップと再開前の重複を除いて集計。"
    "主観採点には評価者の偏りがあり得る。RAG は固定文書の読解を評価する。",
    "DFlash-2は同じ測定・フェーズ・設定・問題・反復で両方が成功したペアを使用。"
    "高速化倍率は ON 生成速度 ÷ OFF 生成速度、時間短縮率は（OFF 時間 − ON 時間）÷ OFF 時間 × 100。"
    "差は ON − OFF。ドラフト処理など内訳の記録がない項目は未取得。"
)


def csv_text(runs):
    output = io.StringIO(newline="")
    writer = csv.DictWriter(output, FIELDS)
    writer.writeheader()
    for run in runs:
        writer.writerows(run["table"])
    return output.getvalue()


def fmt(value):
    if value is None:
        return "N/A"
    if isinstance(value, float):
        return f"{value:.2f}"
    return escape(str(value)).replace("|", "&#124;").replace("\n", "<br>")


def reason(trial):
    score = trial["evaluation"]
    reasons = [f"{c.get('axis', 'N/A')} {c.get('detail') or c.get('score', 'N/A')}"
               for c in score.get("checks") or []]
    reasons.extend(f"{k} {v.get('reason', '')}" for k, v in (score.get("judge") or {}).items())
    if score.get("static_only"):
        reasons.append("静的評価のみ")
    return " / ".join(reasons) or "N/A"


def comparison(run):
    names = run["names"]
    values = {(r["engine"], r["scope"], r["metric"]): r["value"] for r in run["table"]}
    lines = ["### 実測比較表", "", "| 項目 | " + " | ".join(map(fmt, names.values())) + " |",
             "|---|" + "---:|" * len(names)]
    for scope, metrics in (
        ("speed", ["生成速度", "日本語全体基準文字速度", "TTFT（本文）", "回答完了時間"]),
        ("全体", ["エラー件数", "タイムアウト件数", "モデルロード時間", "ピークメモリ", "スワップ増減", "モデル容量", "エラー・タイムアウト率"]),
        ("総合", ["日本語", "推論", "コーディング", "実務", "JSON", "エージェント"]),
        ("capability", ["JSON構文成功率（フェンス除去後）", "欄正答率", "RAG", "完遂率", "反復改善への適性（RSI）"]),
        ("soak", ["連続推論時の速度低下"]),
        ("総合", ["総合評価（得点）", "総合評価（配点）", "総合評価", "全構成共通（配点）", "全構成共通"]),
    ):
        for metric in metrics:
            unit = next((r["unit"] for r in run["table"] if r["scope"] == scope and r["metric"] == metric), "")
            label = metric + ("（推定）" if metric == "ピークメモリ" else "")
            cells = [fmt(values.get((engine, scope, metric))) for engine in names]
            lines.append(f"| {label} {unit} | " + " | ".join(cells) + " |")
    return lines + [""]


def markdown(runs, analysis):
    out = ["# ローカルLLM 実測比較", "", "## 結論", "", analysis.get("結論", "未記入"), ""]
    if not any(r["trials"] for r in runs):
        out.append(EMPTY)
    for run in runs:
        tags = ("合成データ " if run["synthetic"] else "") + ("quick " if run["quick"] else "")
        out.extend([f"## {tags}{fmt(run['run_id'])} / {fmt(run['phase'])}", "", fmt(run["date"]), ""])
        if run["names"]:
            out.extend(comparison(run))
        for (engine, scope), rows in groupby(run["table"], lambda r: (r["engine"], r["scope"])):
            out.extend([f"### {fmt(run['names'].get(engine, engine))} / {fmt(scope)}", "",
                        "| 項目 | 単位 | 値 | n | 平均 | 中央値 | 最小 | 最大 | 標準偏差 | 計測元 |",
                        "|---|---|---:|---:|---:|---:|---:|---:|---:|---|"])
            for row in rows:
                out.append("| " + " | ".join(fmt(row[k]) for k in FIELDS[4:]) + " |")
            out.append("")
        out.extend(["### 実際の回答比較", ""])
        for r in run["trials"]:
            out.extend([f"#### {fmt(r['key'])}", "",
                        f"質問　{fmt(r['prompt'])}", "",
                        "<pre>" + escape(r.get("answer") or "N/A") + "</pre>", "",
                        f"採点　{fmt(r['evaluation'].get('score'))}　評価理由　{fmt(reason(r))}", "",
                        f"生成速度　{fmt((r.get('client') or {}).get('gen_tps'))} tok/s　"
                        f"回答時間　{fmt((r.get('client') or {}).get('total_s'))} 秒　"
                        f"状態　{fmt(r['status'])} {'途中終了' if r.get('truncated') else ''} "
                        f"{fmt(r.get('error') or '')}", "",
                        f"電源　{fmt(r.get('power'))}　サーマル状態　{fmt(r.get('thermal'))}", ""])
        out.extend(["### 測定条件", "", "<pre>" + escape(json.dumps(run["conditions"], ensure_ascii=False,
                                                             indent=2)) + "</pre>", ""])
    out.extend([*NOTES, "", "## 推奨", "", analysis.get("推奨", "未記入"), "",
                "## 用途別おすすめモデル", "", "| 用途 | おすすめモデル |", "|---|---|"])
    out.extend(f"| {purpose} | {fmt(analysis.get(purpose, '未記入'))} |" for purpose in PURPOSES)
    out.extend(["", "## 考察", "", analysis.get("考察", "未記入"), ""])
    return "\n".join(out)


def dashboard(runs, analysis, csv):
    display = []
    for run in runs:
        if run["run_id"] != runs[0]["run_id"]:
            display.append({k: run[k] for k in ("run_id", "phase", "table", "quick", "synthetic")})
            continue
        trials = [
            {**{k: r.get(k) for k in ("engine", "suite", "profile", "item_id", "rep", "category",
                                      "title", "prompt", "answer", "status", "error", "truncated",
                                      "thermal", "power")},
             "score": r["evaluation"].get("score"), "reason": reason(r),
             "speed": (r.get("client") or {}).get("gen_tps"), "time": (r.get("client") or {}).get("total_s")}
            for r in run["trials"]]
        display.append(dict(run, trials=trials))
    payload = json.dumps(dict(runs=display, analysis=analysis, csv=csv, purposes=PURPOSES, notes=NOTES),
                         ensure_ascii=False, allow_nan=False, separators=(",", ":"))
    for char in "<>&\u2028\u2029":
        payload = payload.replace(char, f"\\u{ord(char):04x}")
    template = (HERE / "dashboard.html").read_text(encoding="utf-8")
    return (template.replace("{{STYLE}}", (HERE / "dashboard.css").read_text(encoding="utf-8"))
            .replace("{{SCRIPT}}", (HERE / "dashboard.js").read_text(encoding="utf-8"))
            .replace("{{DATA}}", payload))

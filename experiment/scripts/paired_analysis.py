"""公開済みの測定記録から、DFlash-2 の対応比較・README の表・図を作る。

標準ライブラリだけで動く。既定は再生成、--check は既存ファイルとの一致確認だけを行う。
区間は問題を単位にした再標本化（ブートストラップ、乱数の種は固定）の 95% 区間。
測定後に決めた探索的な分析であり、仮説検定ではない。
"""
import argparse
import csv
import json
import random
import re
import sys
from html import escape
from pathlib import Path
from statistics import mean, median

ROOT = Path(__file__).resolve().parents[1]
REPO = ROOT.parent  # README と図はリポジトリの最上位にある
RUNS = ROOT / "results/runs"
MAIN = "20261224-123646-418069-merged"
OPTIMIZE = {
    "base": "20261224-123901-120945", "kv_q4": "20261224-125301-180436",
    "draft3": "20261224-130605-310050", "prefix4": "20261224-131728-831869",
    "effort_low": "20261224-133249-465217"}
SUITES = {"japanese": "日本語", "reasoning": "推論", "coding": "コーディング", "business": "業務処理",
          "structured": "JSON 構造化出力", "rag": "RAG（固定文書）", "agent": "エージェント"}
ENGINES = {"gemma": "Gemma 4 12B", "qwen": "Qwen4 35B-A3B", "muse_off": "Muse（OFF）", "muse_on": "Muse（ON）"}
DRAWS = 10000


def rows(run, name):
    # 再試行で同じキーが複数あるときは最後の記録を使う。
    with (RUNS / run / name).open(encoding="utf-8") as stream:
        return {r["key"]: r for r in map(json.loads, stream)}


def interval(groups, statistic):
    """groups は問題ごとの値の並び。問題を単位に再標本化する。"""
    rng = random.Random(20261224)
    draws = sorted(statistic([v for g in rng.choices(groups, k=len(groups)) for v in g]) for _ in range(DRAWS))
    return [draws[int(DRAWS * 0.025)], draws[int(DRAWS * 0.975) - 1]]


def paired(raw, profile, suite):
    for key, off in raw.items():
        if (off["engine"], off["profile"], off["suite"]) != ("muse_off", profile, suite):
            continue
        on = raw.get("muse_on" + key.removeprefix("muse_off"))
        if not on or not off["status"] == on["status"] == "ok":
            raise ValueError(f"ON と OFF の組がそろっていません（{key}）")
        yield off, on


def speed_analysis(raw, titles, suite="speed"):
    items = {}
    for off, on in paired(raw, "speed", suite):
        items.setdefault(off["item_id"], []).append((off, on))
    result = []
    for ident, pairs in sorted(items.items()):
        off, on = ([p[n]["client"]["gen_tps"] for p in pairs] for n in (0, 1))
        result.append({"item": ident, "title": titles[ident], "n": len(pairs), "off_tps": median(off),
                       "on_tps": median(on), "ratio": median(on) / median(off),
                       "rep_ratios": [b / a for a, b in zip(off, on)],
                       **{f"{side}_{name}": median(p[n][group][key] for p in pairs)
                          for n, side in enumerate(("off", "on"))
                          for name, group, key in (("total_s", "client", "total_s"), ("prompt", "tokens", "prompt"),
                                                   ("output", "tokens", "completion"),
                                                   ("thinking", "tokens", "reasoning"))}})
    ratios = [r["ratio"] for r in result]
    return {"items": result, "median": median(ratios), "mean": mean(ratios), "min": min(ratios),
            "max": max(ratios), "median_ci95": interval([[r] for r in ratios], median)}


def ability_analysis(raw, scores):
    def summary(pairs):
        ratio = [off["client"]["total_s"] / on["client"]["total_s"] for off, on in pairs]
        diff = [100 * (scores[on["key"]]["score"] - scores[off["key"]]["score"]) for off, on in pairs]
        return {"n": len(pairs), "time_ratio_median": median(ratio), "time_ratio_min": min(ratio),
                "time_ratio_max": max(ratio), "time_ratio_ci95": interval([[r] for r in ratio], median),
                "same_answer": sum(off["answer"] == on["answer"] for off, on in pairs),
                "same_thinking_tokens": sum(off["tokens"]["reasoning"] == on["tokens"]["reasoning"] for off, on in pairs),
                "score_diff_mean": mean(diff), "score_diff_ci95": interval([[d] for d in diff], mean),
                "on_better": sum(d > 1e-9 for d in diff), "off_better": sum(d < -1e-9 for d in diff),
                "off_hours": sum(off["client"]["total_s"] for off, _ in pairs) / 3600,
                "on_hours": sum(on["client"]["total_s"] for _, on in pairs) / 3600}

    groups = {suite: list(paired(raw, "capability", suite)) for suite in SUITES}
    every = [p for pairs in groups.values() for p in pairs]
    return {"suites": {s: summary(p) for s, p in groups.items()}, "all": summary(every),
            "same_answer_only": summary([(a, b) for a, b in every if a["answer"] == b["answer"]])}


def optimize_analysis():
    result, items = {}, {}
    for name, run in OPTIMIZE.items():
        raw = rows(run, "raw.jsonl")
        # 速度だけの測定は採点していないため、採点ファイルがない。
        scores = rows(run, "scores.jsonl") if (RUNS / run / "scores.jsonl").exists() else {}
        for suite in ("speed", "agent", "reasoning", "rag"):
            # 推奨設定の試行は条件が違うため含めない。
            part = [r for r in raw.values() if r["suite"] == suite and r["profile"] != "recommended"]
            if part:
                result[f"{name}/{suite}"] = cell(part, scores, suite)
            if part and suite != "speed":
                items[name, suite] = {r["item_id"] for r in part}
    raw, scores = rows(MAIN, "raw.jsonl"), rows(MAIN, "scores.jsonl")
    for suite in ("agent", "reasoning", "rag"):
        part = [r for r in raw.values() if (r["engine"], r["profile"], r["suite"]) == ("muse_on", "capability", suite)]
        result[f"main/{suite}"] = cell(part, scores, suite)
        if any(ids != {r["item_id"] for r in part} for (_, s), ids in items.items() if s == suite):
            raise ValueError(f"比較する問題がそろっていません（{suite}）")
    return result


def cell(part, scores, suite):
    if any(r["status"] != "ok" for r in part):
        raise ValueError("成功していない試行があります")
    if suite == "speed":
        return {"n": len(part), "gen_tps_median": median(r["client"]["gen_tps"] for r in part)}
    return {"n": len(part), "total_s": sum(r["client"]["total_s"] for r in part),
            "score_mean": 100 * mean(scores[r["key"]]["score"] for r in part)}


def table(head, body):
    return "\n".join(["| " + " | ".join(head) + " |", "|---|" + "---:|" * (len(head) - 1),
                      *("| " + " | ".join(line) + " |" for line in body)])


def span(values, form="{:.2f}"):
    return "〜".join(form.format(v) for v in values)


def overview(raw):
    values = summary_values()
    body = []
    for label, scope, metric, form in (
            ("生成速度の中央値（tok/s）", "speed", "生成速度", "{:.1f}"),
            ("本文が出るまでの中央値（秒）", "speed", "TTFT（本文）", "{:.1f}"),
            ("ピークメモリ（GiB、推定）", "全体", "ピークメモリ", "{:.1f}"),
            ("日本語", "総合", "日本語", "{:.1f}"), ("推論", "総合", "推論", "{:.1f}"),
            ("コーディング", "総合", "コーディング", "{:.1f}"), ("実務", "総合", "実務", "{:.1f}"),
            ("エージェント", "総合", "エージェント", "{:.1f}"),
            ("総合（参考）", "総合", "全構成共通", "{:.1f}")):
        found = [values[e, scope, metric] for e in ENGINES]
        scale = 1024 if metric == "ピークメモリ" else 1
        body.append([label, *(form.format(float(r["value"]) / scale) for r in found)])
    ability = {e: [r for r in raw.values() if (r["engine"], r["profile"]) == (e, "capability")
                   and r["suite"] in SUITES] for e in ENGINES}
    body.append(["出力上限で途切れた数", *(f"{sum(bool(r['truncated']) for r in p)}/{len(p)}" for p in ability.values())])
    body.append(["本文が空だった数", *(f"{sum(not (r['answer'] or '').strip() for r in p)}/{len(p)}" for p in ability.values())])
    return table(["項目", *ENGINES.values()], body)


def compare(r):
    return [f"{r['off_tps']:.1f} → {r['on_tps']:.1f}", f"{r['ratio']:.2f}",
            span([min(r["rep_ratios"]), max(r["rep_ratios"])]),
            f"{r['off_total_s']:.1f} → {r['on_total_s']:.1f}", f"{r['off_total_s'] / r['on_total_s']:.2f}"]


def summary_values():
    with (ROOT / "results/benchmark_summary.csv").open(encoding="utf-8", newline="") as stream:
        return {(r["engine"], r["scope"], r["metric"]): r for r in csv.DictReader(stream) if r["run_id"] == MAIN}


def soak():
    values = summary_values()
    body = []
    for engine in ("muse_off", "muse_on"):
        speeds = [values[engine, f"soak {part}分", "生成速度"] for part in ("0–1", "14–15")]
        drop = values[engine, "soak", "連続推論時の速度低下"]
        body.append([ENGINES[engine], values[engine, "soak", "生成速度"]["n"],
                     *(f"{float(v['value']):.1f}（{v['n']}回）" for v in speeds), f"{float(drop['value']):.1f}%"])
    return table(["構成", "回答数", "最初の1分（tok/s）", "最後の1分（tok/s）", "速度低下"], body)


def abstract(data):
    """要旨の数値も測定記録から差し込む。"""
    items = data["speed"]["items"]
    short = [r["ratio"] for r in items if r["off_output"] < 500]
    long = [r["ratio"] for r in items if r["off_output"] >= 500]
    far = [r["ratio"] for r in data["input_length"]["items"] if r["off_prompt"] >= 4000]
    v = data["ability"]["all"]
    return (
        "推測デコードの一種である DFlash-2 が、メモリ 32GB でファンのない MacBook Air（M4）上の "
        "Muse Glimmer 1.5 30B の生成をどの程度速くするかを、探索的に測定した。同じ課題を DFlash-2 の有無（ON／OFF）で対応させて比較した。"
        f"速度問題6問のうち、出力の短い{len(short)}問では生成速度が{span(bounds(short))}倍になったが、"
        f"長文の{len(long)}問では{span(bounds(long))}倍にとどまった。"
        f"入力が約4,000トークン以上の{len(far)}条件では{span(bounds(far))}倍で、ON の方が遅かった。"
        "ただし、内容、入出力の長さ、実行時の設定が同時に変わっており、個々の要因の効果は分けられない。"
        f"自作の能力テスト{v['n']}問では、回答完了時間の比（OFF÷ON）の中央値が{v['time_ratio_median']:.2f}"
        f"（95%区間 {span(v['time_ratio_ci95'])}）であった。得点差（ON−OFF）は平均{v['score_diff_mean']:+.1f}点"
        f"（95%区間 {span(v['score_diff_ci95'], '{:+.1f}')}）で、優劣は判断できなかった。"
        f"temperature 0 でも、最終回答が一致したのは{v['n']}組中{v['same_answer']}組にとどまり、その原因は切り分けられていない。"
        "本測定は計算機1台、自作の課題、AI による主観採点に基づく。能力テストは固定した順序で各1回だけ実行しており、"
        "結果をモデルや手法の一般的な性能とみなすことはできない。")


def bounds(values):
    return [min(values), max(values)]


def blocks(data, raw):
    speed, ability, opt = data["speed"], data["ability"], data["optimize"]
    result = {"speed": table(
        ["問題", "出力（うち思考）", "生成速度 OFF → ON（tok/s）", "速度の倍率", "反復ごとの倍率", "回答完了 OFF → ON（秒）", "時間の比"],
        [[r["title"], f"{r['off_output']:.0f}（{r['off_thinking']:.0f}）", *compare(r)] for r in speed["items"]]
        + [["**6問の中央値**", "", "", f"**{speed['median']:.2f}**", f"95%区間 {span(speed['median_ci95'])}", "",
            f"**{median(r['off_total_s'] / r['on_total_s'] for r in speed['items']):.2f}**"]])}
    result["input"] = table(
        ["入力トークン", "生成速度 OFF → ON（tok/s）", "速度の倍率", "反復ごとの倍率", "回答完了 OFF → ON（秒）", "時間の比"],
        [[f"約{r['off_prompt']:,.0f}", *compare(r)] for r in data["input_length"]["items"]])
    result["soak"] = soak()
    every = ability["all"]
    result["agreement"] = table(["ON と OFF の一致（能力テスト）", "組数"], [
        ["最終回答が一字一句同じ", f"{every['same_answer']}/{every['n']}"],
        ["思考のトークン数が同じ", f"{every['same_thinking_tokens']}/{every['n']}"]])
    names = [*((SUITES[s], v) for s, v in ability["suites"].items()), ("**全体**", ability["all"]),
             ("最終回答が一字一句同じ組だけ", ability["same_answer_only"])]
    result["ability"] = table(
        ["分野", "n（組）", "時間の比 OFF÷ON（組ごとの比の中央値）", "95%区間", "得点差 ON−OFF（問題別の平均）", "95%区間", "ON が上／OFF が上", "同じ最終回答"],
        [[name, str(v["n"]), f"{v['time_ratio_median']:.2f}", span(v["time_ratio_ci95"]),
          f"{v['score_diff_mean']:+.1f}", span(v["score_diff_ci95"], "{:+.1f}"),
          f"{v['on_better']}／{v['off_better']}", str(v["same_answer"])] for name, v in names])
    result["overview"] = overview(raw)
    result["abstract"] = abstract(data)

    def pair(name, suite):
        a, b = opt[f"main/{suite}"], opt[f"{name}/{suite}"]
        return [f"{a['total_s']:.0f} → {b['total_s']:.0f} 秒", f"{a['score_mean']:.1f} → {b['score_mean']:.1f} 点", str(b["n"])]

    def rate(name):
        a, b = opt["base/speed"], opt[f"{name}/speed"]
        return [f"{a['gen_tps_median']:.1f} → {b['gen_tps_median']:.1f} tok/s", "—", str(b["n"])]

    result["optimize"] = table(["変更（1項目ずつ）", "時間・速度", "平均点", "試行数"], [
        ["会話の再利用 0 → 4（エージェント）", *pair("prefix4", "agent")],
        ["思考の強さ medium → low（推論）", *pair("effort_low", "reasoning")],
        ["思考の強さ medium → low（RAG）", *pair("effort_low", "rag")],
        ["KV キャッシュ 4 ビット化（速度問題）", *rate("kv_q4")],
        ["先読み数 7 → 3（速度問題）", *rate("draft3")]])
    return result


def figure(data):
    """静止画用の点グラフ。左右とも 1 が「差なし」。"""
    ink, soft, grid, mark = "#191919", "#666666", "#e7e7e7", "#257de0"
    out = ['<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 960 400" role="img" '
           'aria-label="DFlash-2 の効果。速度問題と能力テストの倍率" '
           'font-family="-apple-system, \'Hiragino Sans\', \'Noto Sans JP\', sans-serif">',
           '<rect width="960" height="400" fill="#ffffff"/>']

    def text(x, y, value, size=13, fill=ink, anchor="start", weight=400):
        out.append(f'<text x="{x:.1f}" y="{y:.1f}" font-size="{size}" fill="{fill}" '
                   f'text-anchor="{anchor}" font-weight="{weight}">{escape(value)}</text>')

    def panel(left, title, note, lines):
        start, width = left + 144, 260
        place = lambda v: start + width * v / 3.5
        text(left, 30, title, 16, weight=600)
        text(left, 52, note, 12, soft)
        for tick in (0, 1, 2, 3):
            x = place(tick)
            out.append(f'<line x1="{x:.1f}" x2="{x:.1f}" y1="72" y2="346" '
                       f'stroke="{soft if tick == 1 else grid}" stroke-width="1"/>')
            text(x, 366, f"{tick} 倍", 12, soft, "middle")
        for n, (label, center, dots, ends) in enumerate(lines):
            y = 92 + n * 40
            text(start - 10, y + 4, label, 13, anchor="end")
            out.append(f'<line x1="{place(ends[0]):.1f}" x2="{place(ends[1]):.1f}" y1="{y}" y2="{y}" '
                       f'stroke="{mark}" stroke-width="2" stroke-opacity="0.45"/>')
            for dot in dots:
                out.append(f'<circle cx="{place(dot):.1f}" cy="{y}" r="3" fill="{mark}" fill-opacity="0.45"/>')
            out.append(f'<circle cx="{place(center):.1f}" cy="{y}" r="6" fill="{mark}" stroke="#ffffff" stroke-width="2"/>')
            text(start + width + 6, y + 4, f"{center:.2f}", 13)

    panel(24, "生成速度の倍率（ON÷OFF）", "大きい点は中央値の比、小さい点は各3回の比。（ ）は OFF の出力トークン数",
          [(f"{r['title']}（{r['off_output']:.0f}）", r["ratio"], r["rep_ratios"], (min(r["rep_ratios"]), max(r["rep_ratios"])))
           for r in data["speed"]["items"]])
    panel(500, "能力テストの所要時間の比（OFF÷ON）", "点は中央値、線は95%区間。各問1回",
          [(SUITES[s].split("（")[0], v["time_ratio_median"], [], v["time_ratio_ci95"])
           for s, v in data["ability"]["suites"].items()])
    text(24, 390, "1倍の線より右なら ON の方が速い。MacBook Air M4 32GB 1台での測定。", 12, soft)
    return "\n".join([*out, "</svg>", ""])


def score_figure(data):
    """得点差の点グラフ。0 が「差なし」。"""
    ink, soft, grid, mark = "#191919", "#666666", "#e7e7e7", "#257de0"
    lines = [(SUITES[s].split("（")[0], v) for s, v in data["ability"]["suites"].items()]
    lines.append(("全体", data["ability"]["all"]))
    out = ['<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 960 460" role="img" '
           'aria-label="DFlash-2 の ON と OFF の得点差。分野別と全体" '
           'font-family="-apple-system, \'Hiragino Sans\', \'Noto Sans JP\', sans-serif">',
           '<rect width="960" height="460" fill="#ffffff"/>']

    def text(x, y, value, size=13, fill=ink, anchor="start", weight=400):
        out.append(f'<text x="{x:.1f}" y="{y:.1f}" font-size="{size}" fill="{fill}" '
                   f'text-anchor="{anchor}" font-weight="{weight}">{escape(value)}</text>')

    def place(value):
        return 440 + value * 7.5

    text(24, 30, "得点差（ON−OFF、100点満点）", 16, weight=600)
    text(24, 52, "点は問題別の差の平均、線は95%区間。各問1回", 12, soft)
    text(place(0) - 12, 80, "← OFF が上", 12, soft, "end")
    text(place(0) + 12, 80, "ON が上 →", 12, soft)
    for tick in (-30, -20, -10, 0, 10, 20, 30):
        x = place(tick)
        out.append(f'<line x1="{x:.1f}" x2="{x:.1f}" y1="92" y2="410" '
                   f'stroke="{soft if tick == 0 else grid}" stroke-width="1"/>')
        text(x, 430, f"{tick:+d}" if tick else "0", 12, soft, "middle")
    text(700, 80, "平均の差", 12, soft)
    text(790, 80, "ON が上／同点／OFF が上", 12, soft)
    for n, (label, v) in enumerate(lines):
        y = 112 + n * 40
        low, high = v["score_diff_ci95"]
        if not -30.001 <= low <= high <= 30.001:
            raise ValueError("得点差の区間が図の範囲を超えています")
        weight = 600 if label == "全体" else 400
        text(196, y + 4, label, 13, anchor="end", weight=weight)
        out.append(f'<line x1="{place(low):.1f}" x2="{place(high):.1f}" y1="{y}" y2="{y}" '
                   f'stroke="{mark}" stroke-width="2" stroke-opacity="0.45"/>')
        out.append(f'<circle cx="{place(v["score_diff_mean"]):.1f}" cy="{y}" r="4" fill="{mark}"/>')
        text(700, y + 4, f"{v['score_diff_mean']:+.1f}", 13, weight=weight)
        same = v["n"] - v["on_better"] - v["off_better"]
        text(790, y + 4, f"{v['on_better']}／{same}／{v['off_better']}（{v['n']}組）", 13, weight=weight)
    text(24, 450, "差のある組が少ないため、区間が0に接していても優劣の証拠にはなりません。", 12, soft)
    return "\n".join([*out, "</svg>", ""])


def outputs():
    raw, scores = rows(MAIN, "raw.jsonl"), rows(MAIN, "scores.jsonl")
    labels = {"speed-001": "日本語・短い回答", "speed-002": "日本語・長文", "speed-003": "英語・長文",
              "speed-004": "Python", "speed-005": "TypeScript", "speed-006": "JSON"}
    data = {"run_id": MAIN, "draws": DRAWS, "speed": speed_analysis(raw, labels),
            "input_length": speed_analysis(raw, {f"input-{n:03}": "" for n in range(1, 6)}, "input_length"),
            "ability": ability_analysis(raw, scores), "optimize": optimize_analysis()}
    readme = (REPO / "README.md").read_text(encoding="utf-8")
    for name, body in blocks(data, raw).items():
        pattern = re.compile(rf"(<!-- auto:{name} -->\n).*?(<!-- /auto:{name} -->)", re.S)
        readme, count = pattern.subn(lambda m: m[1] + body + "\n" + m[2], readme)
        if count != 1:
            raise ValueError(f"README.md の差し込み位置が正しくありません（{name}）")
    return {"README.md": readme, "docs/dflash.svg": figure(data), "docs/score_diff.svg": score_figure(data),
            "experiment/results/paired_analysis.json": json.dumps(data, ensure_ascii=False, indent=2) + "\n"}


def outdated(wanted=None):
    return [n for n, body in (wanted or outputs()).items()
            if not (REPO / n).exists() or (REPO / n).read_text(encoding="utf-8") != body]


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--check", action="store_true", help="書き込まず、既存ファイルとの一致だけを確認する")
    args = parser.parse_args()
    wanted = outputs()
    stale = outdated(wanted)
    if args.check:
        print("不一致: " + "、".join(stale) if stale else "README・図・分析結果は測定記録と一致")
        sys.exit(bool(stale))
    for name in stale:
        (REPO / name).write_text(wanted[name], encoding="utf-8")
    print("更新: " + ("、".join(stale) or "なし"))


if __name__ == "__main__":
    main()

"""記録を表示用の共通集計表に変換する。欠測値は None のまま保持する。"""

from collections import defaultdict
from math import isfinite, log
from statistics import fmean, median, pstdev

CATEGORIES = {"japanese": "日本語", "reasoning": "推論", "coding": "コーディング",
              "practical": "実務", "agent": "エージェント", "speed": "速度", "stability": "メモリ・安定"}
ABILITY = ("japanese", "reasoning", "coding", "business", "structured", "rag", "agent")
FIELDS = ("run_id", "phase", "engine", "scope", "metric", "unit", "value", "n",
          "mean", "median", "min", "max", "stdev", "source")
MEASURES = {
    "client.gen_tps": ("生成速度", "tok/s"),
    "client.ja_chars_per_s": ("本文生成速度", "文字/秒"),
    "client.sec_per_1000_chars": ("1000文字生成時間", "秒"),
    "client.ttft_any_s": ("TTFT（思考含む）", "秒"),
    "client.ttft_visible_s": ("TTFT（本文）", "秒"),
    "client.total_s": ("回答完了時間", "秒"),
    "server.gen_tps": ("生成速度（サーバー）", "tok/s"),
    "server.prompt_tps": ("入力処理速度", "tok/s"),
    "server.ttft_s": ("TTFT（サーバー）", "秒"),
    "server.load_s": ("ロード時間（サーバー）", "秒"),
    "tokens.prompt": ("入力", "トークン"),
    "tokens.completion": ("出力", "トークン"),
    "tokens.reasoning": ("思考", "トークン"),
    "tokens.cached": ("キャッシュ", "トークン"),
    "mem.proc_mem_peak_mb": ("ピークメモリ", "MB"),
    "mem.proc_footprint_peak_mb": ("footprint（実測）", "MB"),
    "mem.proc_rss_peak_mb": ("RSS（実測）", "MB"),
    "mem.system_used_mb": ("システム使用量", "MB"),
    "mem.swap_used_mb_before": ("開始時スワップ", "MB"),
    "mem.swap_used_mb_after": ("終了時スワップ", "MB"),
    "mem.free_pct_min": ("空きメモリ", "%"),
}


def present(values):
    return [float(x) for x in values if isinstance(x, (float, int)) and isfinite(x)]


def ratio(a, b):
    return a / b if a is not None and b and b > 0 else None


def decrease(x, low, high, logarithmic=False):
    if x is None:
        return None
    if x <= low:
        return 1
    if x >= high:
        return 0
    return log(high / x) / log(high / low) if logarithmic else (high - x) / (high - low)


def group(rows, key):
    groups = defaultdict(list)
    for row in rows:
        groups[key(row)].append(row)
    return groups


def field(row, path):
    section, name = path.split(".")
    return (row.get(section) or {}).get(name)


def swap(row):
    start = field(row, "mem.swap_used_mb_before")
    end = field(row, "mem.swap_used_mb_after")
    return end - start if start is not None and end is not None else None


def measured(rows, path):
    return [field(r, path) for r in rows if r["status"] == "ok"]


def add(table, engine, scope, metric, unit, values, source, statistic="median"):
    xs = present(values)
    stats = dict(mean=fmean(xs), median=median(xs), min=min(xs), max=max(xs),
                 stdev=pstdev(xs)) if xs else {}
    row = dict(engine=engine, scope=scope, metric=metric, unit=unit, value=stats.get(statistic),
               n=len(xs), source=source, **stats)
    table.append({k: row.get(k) for k in FIELDS})
    return row["value"]


def measurements(table, engine, scope, rows):
    results = {}
    for path, (label, unit) in MEASURES.items():
        source = path
        if path.startswith("server."):
            origins = sorted({field(r, "server.source") for r in rows if field(r, "server.source")})
            source += " " + "/".join(origins)
        statistic = "max" if path.endswith("_peak_mb") else "min" if label == "空きメモリ" else "median"
        if path == "mem.proc_mem_peak_mb":
            source += "（下限寄りの推定）"
        values = [field(r, path) for r in rows] if path.startswith("mem.") else measured(rows, path)
        results[path] = add(table, engine, scope, label, unit, values, source.strip(), statistic)
    add(table, engine, scope, "全体基準文字速度", "文字/秒",
        [ratio(field(r, "client.visible_chars"), field(r, "client.total_s"))
         for r in rows if r["status"] == "ok"], "client.visible_chars / total_s")
    add(table, engine, scope, "スワップ増減", "MB", map(swap, rows), "mem")
    for label, flag in (("エラー率", lambda r: r["status"] == "error"),
                        ("タイムアウト率", lambda r: r["status"] == "timeout"),
                        ("途中終了率", lambda r: r.get("truncated")),
                        ("キャッシュ警告率", lambda r: r.get("cache_warning"))):
        add(table, engine, scope, label, "%", [100 * flag(r) for r in rows if flag(r) is not None],
            "raw", "mean")
    return results


def soak(table, engine, rows, windows):
    speeds = []
    for left, right in windows:
        window = [r for r in rows if r.get("soak_elapsed_s") is not None
                  and left * 60 <= r["soak_elapsed_s"] < right * 60]
        scope = f"soak {left}–{right}分"
        speeds.append(measurements(table, engine, scope, window)["client.gen_tps"])
    relative = ratio(speeds[-1], speeds[0]) if speeds else None
    drop = None if relative is None else 1 - relative
    add(table, engine, "soak", "連続推論時の速度低下", "%", [None if drop is None else 100 * drop],
        "client.gen_tps（最初と最後の窓）")
    return drop


def reviews(score):
    for axis, review in (score.get("judge") or {}).items():
        if review.get("score") is not None:
            yield axis, review["score"] / 4


def metric(score, name):
    return (score.get("metrics") or {}).get(name)


def timeout_score(item, suite):
    # タイムアウトには採点結果がないため、対象の軸と採点項目だけをゼロにする。
    keys = {"coding": ("passed", "test_pass_rate"),
            "structured": ("json_valid", "raw_valid", "schema_valid", "field_accuracy"),
            "agent": ("completed", "tool_selection", "arguments")}
    axes = (item.get("judge") or {}).get("axes", {})
    if suite == "coding" and not axes:
        axes = ("可読性", "指示遵守")
    return dict(suite=suite, score=0, metrics=dict.fromkeys(keys.get(suite, ()), 0),
                checks=[dict(axis=c["axis"], score=0) for c in item.get("checks", [])],
                judge={axis: dict(score=0, reason="タイムアウト") for axis in axes})


def capability(table, engine, scope, rows, scoring):
    suites = group([r["evaluation"] for r in rows if r["evaluation"]], lambda s: s["suite"])
    parts = {}

    def component(category, name, weight, values):
        value = add(table, engine, scope, name, "点", [100 * x for x in present(values)],
                    "scores.jsonl / raw.status", "mean")
        parts[category, name] = (weight, ratio(value, 100))

    ratings = defaultdict(list)
    for s in suites["japanese"]:
        for check in s.get("checks") or []:
            ratings[check.get("axis")].append(check.get("score"))
        for axis, value in reviews(s):
            ratings[axis].append(value)
    axes = scoring["japanese"]
    for axis, weight in axes.items():
        component("日本語", axis, weight / sum(axes.values()), ratings[axis])
    component("推論", "推論正答率", 1, [s.get("score") for s in suites["reasoning"]])
    code = suites["coding"]
    tested = [s for s in code if not s.get("static_only")]
    coding = scoring["coding"]
    component("コーディング", "初回全テスト合格率", coding["first_pass"], [metric(s, "passed") for s in tested])
    component("コーディング", "テストケース合格率", coding["test_pass"], [metric(s, "test_pass_rate") for s in tested])
    component("コーディング", "可読性・指示遵守", coding["judge"],
              [v for s in code for axis, v in reviews(s) if axis in ("可読性", "指示遵守")])
    practical = scoring["practical"]
    for suite, label in (("business", "業務処理"), ("rag", "RAG")):
        if suite in practical:
            component("実務", label, 1 / len(practical), [s.get("score") for s in suites[suite]])
    structured = scoring["structured"]
    syntax = "json_valid" if structured["strip_fence"] else "raw_valid"
    for name, label in (("json_valid", "JSON構文成功率（フェンス除去後）"),
                        ("raw_valid", "JSON構文成功率（除去前）"), ("fence", "フェンス混入率"),
                        ("schema_valid", "スキーマ適合率"), ("field_accuracy", "欄正答率")):
        values = [metric(s, name) for s in suites["structured"]]
        weight = {syntax: "syntax", "schema_valid": "schema", "field_accuracy": "fields"}.get(name)
        if weight and "structured" in practical:
            component("実務", label, structured[weight] / len(practical), values)
        else:
            add(table, engine, scope, label, "%", [100 * v for v in present(values)], "scores.metrics", "mean")
    for name, label, weight in (("completed", "完遂率", "completion"), ("tool_selection", "ツール選択", "tool_selection"),
                                ("arguments", "引数", "arguments")):
        component("エージェント", label, scoring["agent"][weight], [metric(s, name) for s in suites["agent"]])
    add(table, engine, scope, "反復改善への適性（RSI）", "点",
        [100 * s["score"] for s in suites["rsi"] if s.get("score") is not None], "scores.jsonl", "mean")
    for suite, scores in suites.items():
        for name in sorted({k for s in scores for k in (s.get("metrics") or {})}):
            if name not in ("fields", "failures", "reason"):
                add(table, engine, f"{scope} / {suite}", name, "", [metric(s, name) for s in scores],
                    "scores.metrics", "mean")
    return parts


def performance(table, engine, rows, memory_mb, settings):
    speed = [r for r in rows if r["suite"] == "speed" and r["profile"] == "speed"]
    ja = [r for r in speed if r["lang"] == "ja"]
    chars = add(table, engine, "speed", "日本語全体基準文字速度", "文字/秒",
                [ratio(field(r, "client.visible_chars"), field(r, "client.total_s"))
                 for r in ja if r["status"] == "ok"], "client.visible_chars / total_s")
    ttft = add(table, engine, "速度採点", "TTFT（本文）", "秒",
               measured(speed, "client.ttft_visible_s"), "client.ttft_visible_s")
    total = add(table, engine, "速度採点", "能力系回答完了時間", "秒",
                measured([r for r in rows if r["suite"] in ABILITY and r["profile"] == "capability"],
                         "client.total_s"), "client.total_s")
    peak = None
    for path in ("mem.proc_footprint_peak_mb", "mem.proc_rss_peak_mb", "mem.proc_mem_peak_mb"):
        label, unit = MEASURES[path]
        values = [field(r, path) for r in rows if r["suite"] != "soak"]
        source = path + ("（下限寄りの推定）" if label == "ピークメモリ" else "")
        result = add(table, engine, "全体", label, unit, values, source, "max")
        if label == "ピークメモリ":
            peak = result
    change = add(table, engine, "全体", "スワップ増減", "MB", map(swap, rows), "mem", "max")
    failures = add(table, engine, "全体", "エラー・タイムアウト率", "%",
                   [100 * (r["status"] != "ok") for r in rows], "raw.status", "mean")
    drop = soak(table, engine, [r for r in rows if r["suite"] == "soak"], settings["soak"]["windows_min"])
    scoring = settings["scoring"]
    parts = {}
    for category, values in (
        ("speed", {"ja_chars_total_s": chars, "ttft_visible_s_log": ttft, "capability_s_log": total}),
        ("stability", {"proc_mem_ratio": ratio(peak, memory_mb), "swap_mb": change,
                       "soak_decline": drop, "error_rate": ratio(failures, 100)}),
    ):
        config = scoring[category]
        points = sum(config[name][0] for name in values)
        for name, x in values.items():
            weight, *limits = config[name]
            if name == "ja_chars_total_s":
                value = min(1, x / limits[0]) if x is not None else None
            else:
                value = decrease(x, *limits, logarithmic=name.endswith("_log"))
            parts[CATEGORIES[category], name] = (weight / points if points else 0, value)
    return parts


def totals(table, parts, weights, scope, full=True):
    common = set.intersection(*({k for k, (_, v) in p.items() if v is not None}
                                for p in parts.values())) if parts else set()
    for engine, scores in parts.items():
        def points(label, keys, category=False):
            measured_keys = [k for k in keys if scores[k][1] is not None]
            possible = sum(weights[k[0]] * scores[k][0] for k in measured_keys)
            earned = sum(weights[k[0]] * scores[k][0] * scores[k][1] for k in measured_keys)
            add(table, engine, scope, label, "点", [ratio(earned * 100, possible)], "配点換算")
            if not category:
                add(table, engine, scope, label + "（得点）", "点", [earned if possible else None], "配点")
                add(table, engine, scope, label + "（配点）", "点", [possible], "配点")

        for category in weights:
            points(category, [k for k in scores if k[0] == category], True)
        points("JSON", [k for k in scores if k[0] == "実務" and k[1] not in ("業務処理", "RAG")], True)
        if full:
            points("総合評価", scores)
            points("全構成共通", [k for k in scores if k in common])


def dflash(table, rows):
    pairs = defaultdict(dict)
    for r in rows:
        if r["engine"] in ("muse_off", "muse_on"):
            pairs[r["profile"], r["suite"], r["item_id"], r["rep"]][r["engine"]] = r
    groups = defaultdict(list)
    groups["speed"] = []
    speed_questions = defaultdict(list)
    for (profile, suite, item, rep), pair in pairs.items():
        sample = next(iter(pair.values()))
        question = f"{profile} / {suite} / {item} · {sample['title']}"
        if suite == profile == "speed":
            speed_questions.setdefault(question, [])
        off, on = pair.get("muse_off"), pair.get("muse_on")
        values = {}
        if off and on and off["status"] == on["status"] == "ok":
            on_speed, off_speed = field(on, "client.gen_tps"), field(off, "client.gen_tps")
            values["高速化倍率"] = ratio(on_speed, off_speed)
            if suite == profile == "speed" and values["高速化倍率"] is not None:
                speed_questions[question].append((on_speed, off_speed))
            relative = ratio(field(on, "client.total_s"), field(off, "client.total_s"))
            if relative is not None:
                values["時間短縮率"] = (1 - relative) * 100
            for label, get in (("TTFT差", lambda r: field(r, "client.ttft_visible_s")),
                               ("回答時間差", lambda r: field(r, "client.total_s")),
                               ("メモリ差", lambda r: field(r, "mem.proc_mem_peak_mb")),
                               ("スワップ差", swap),
                               ("採点差", lambda r: r["evaluation"].get("score")),
                               ("JSON構文成功率差", lambda r: metric(r["evaluation"], "json_valid"))):
                a, b = get(off), get(on)
                if a is not None and b is not None:
                    values[label] = b - a
        groups[question].append(values)
        if suite == profile == "speed":
            groups[f"{question} / {rep}"].append(values)
            groups["speed"].append(values)
        groups[f"{profile} / 用途 / {sample['task']}"].append(values)
    # 反復ごとの比の中央値と、問題ごとの中央値同士の比は区別する（§9-5）。
    ratios = []
    source = "client.gen_tps（問題ごとの ON 中央値 / OFF 中央値）"
    for question, matched in speed_questions.items():
        on, off = zip(*matched) if matched else ([], [])
        multiple = ratio(median(on), median(off)) if matched else None
        ratios.append(multiple)
        add(table, "DFlash-2", question, "DFlash-2倍率", "倍", [multiple], source)
    add(table, "DFlash-2", "speed", "DFlash-2倍率", "倍", ratios, source)
    for scope, samples in groups.items():
        for label, unit in (("高速化倍率", "倍"), ("時間短縮率", "%"), ("TTFT差", "秒"),
                            ("回答時間差", "秒"), ("メモリ差", "MB"), ("スワップ差", "MB"),
                            ("採点差", ""), ("JSON構文成功率差", "")):
            add(table, "DFlash-2", scope, label, unit, [s.get(label) for s in samples],
                "muse_on / muse_off" if label == "高速化倍率" else
                "(OFF − ON) / OFF × 100" if label == "時間短縮率" else
                "ON − OFF（下限寄りの推定）" if label == "メモリ差" else "ON − OFF")


def tile_rankings(table):
    # 表示切替後も同じ全構成共通配点を使う。順位ごとに同点の構成をまとめる。
    tiles = {}
    for title, scope, metric in (("総合評価", "総合", "全構成共通"),
                                 ("最速", "speed", "日本語全体基準文字速度"),
                                 ("日本語", "総合", "日本語"),
                                 ("コーディング", "総合", "コーディング"),
                                 ("メモリ効率", "全体", "ピークメモリ"),
                                 ("DFlash-2倍率", "speed", "DFlash-2倍率")):
        candidates = [r for r in table if r["scope"] == scope and r["metric"] == metric
                      and r["value"] is not None]
        ranks = group(candidates, lambda r: round(r["value"], 12))
        tiles[title] = [ranks[v] for v in sorted(ranks, reverse=title != "メモリ効率")]
    return tiles


def aggregate(run_id, phase, raw, scores, sessions, manifest, config, items):
    # 再開時には同一キーの最後の記録だけを採用する。
    # scores のキーに phase は含まれない。複数フェーズに同じキーがあれば流用しない。
    phases = defaultdict(set)
    for r in raw:
        phases[r["key"]].add(r["phase"])
    evaluations = {s["key"]: s for s in scores if phases[s["key"]] == {phase}}
    active = [r for r in raw if r["phase"] == phase and r["suite"] != "warmup"]
    # 再開後の初回試行がまだ記録されていない場合にも、前回分は使わない。
    last_soak = {}
    for r in [*active, *sessions]:
        if r.get("suite") == "soak" or r.get("event") == "soak_start":
            number = r.get("soak_session")
            if number is not None:
                last_soak[r["engine"]] = max(last_soak.get(r["engine"], number), number)
    latest = {r["key"]: r for r in active if r["suite"] != "soak" or
              (r["engine"] in last_soak and r.get("soak_session") == last_soak[r["engine"]])}
    rows = []
    for r in latest.values():
        item_id = r["item_id"]
        item = items.get(item_id.split("-repair-")[0] if r["suite"] == "coding_repair" else item_id, {})
        evaluation = evaluations.get(r["key"], {}) if r["status"] == "ok" else {}
        if r["status"] == "timeout" and r["suite"] in ABILITY:
            evaluation = timeout_score(item, r["suite"])
        rows.append(dict(r, evaluation=evaluation, lang=item.get("lang"),
                         title=item.get("title", r["item_id"]), prompt=item.get("prompt"),
                         task=item.get("category", r["suite"]), category=item.get("display_category")))
    table = []
    parts, recommended = {}, {}
    settings = manifest["config"]
    scoring = settings["scoring"]
    weights = {label: scoring["weights"][key] for key, label in CATEGORIES.items()}
    engines = settings["engines"]
    names = {}
    order = {"gemma": 0, "qwen": 1, "muse_off": 2, "muse_on": 3}
    rows.sort(key=lambda r: order.get(r["engine"], len(order)))
    for engine, trials in group(rows, lambda r: r["engine"]).items():
        names[engine] = engines.get(engine, {}).get("name") or engine
        for status, label in (("error", "エラー件数"), ("timeout", "タイムアウト件数")):
            add(table, engine, "全体", label, "件", [sum(r["status"] == status for r in trials)], "raw.status")
        subsets = group(trials, lambda r: (r["profile"], r["suite"]))
        subsets.setdefault(("speed", "speed"), [])
        for (profile, suite), subset in subsets.items():
            scope = suite if profile == "speed" else f"{profile} / {suite}"
            measurements(table, engine, scope, subset)
            if suite in ("speed", "input_length", "speed_server"):
                for item, sample in group(subset, lambda r: r["item_id"]).items():
                    measurements(table, engine, f"{scope} / {item} · {sample[0]['title']}", sample)
        loads = [s for s in sessions if s.get("engine") == engine and s.get("event") == "start"]
        add(table, engine, "全体", "モデルロード時間", "秒", [s.get("load_s") for s in loads], "sessions")
        add(table, engine, "全体", "ロード時間（サーバー）", "秒", [s.get("server_load_s") for s in loads], "sessions")
        sizes = [(s.get("metadata") or {}).get("size_bytes") for s in loads]
        add(table, engine, "全体", "モデル容量", "MB", [b / 1024**2 for b in present(sizes)],
            "sessions.metadata.size_bytes")
        parts[engine] = capability(table, engine, "capability",
                                   [r for r in trials if r["profile"] == "capability"], scoring)
        memory_mb = manifest.get("physical_memory_mb")
        baseline = [r for r in trials if r["profile"] != "recommended" and r["suite"] != "rsi"]
        parts[engine].update(performance(table, engine, baseline, memory_mb, settings))
        if any(r["profile"] == "recommended" for r in trials):
            recommended[engine] = capability(table, engine, "recommended",
                                             [r for r in trials if r["profile"] == "recommended"], scoring)
    totals(table, parts, weights, "総合")
    totals(table, recommended, weights, "recommended", False)
    dflash(table, rows)
    for row in table:
        row.update(run_id=run_id, phase=phase)
    return dict(run_id=run_id, phase=phase, names=names, table=table, trials=rows, tiles=tile_rankings(table),
                date=manifest.get("started_at") or min((r["started_at"] for r in rows), default=None),
                quick=manifest.get("quick", False), synthetic=manifest.get("synthetic", False))

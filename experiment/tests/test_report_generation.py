import csv
import io
import json
import os
import re
import subprocess
import tempfile
import unittest
from contextlib import redirect_stderr
from copy import deepcopy
from html.parser import HTMLParser
from pathlib import Path

from generate_report import generate
from src.reporting.aggregate import aggregate

TESTS = Path(__file__).resolve().parent
ITEMS = (TESTS / "fixtures/report/items.jsonl").read_text(encoding="utf-8")
CONFIG = json.loads((TESTS / "fixtures/report/config.json").read_text())
AXES = CONFIG["scoring"]["japanese"]
DATASET = {i["id"]: i for i in map(json.loads, ITEMS.splitlines())}
MODELS = ["gemma", "muse_off", "muse_on", "fourth"]
ATTACK = '</script><img src="https://invalid.example/" onerror="alert(1)">&\u2028\u2029'


def manifest(engines, name="fake", quick=False):
    config = deepcopy(CONFIG)
    if "fourth" in engines:
        config["engines"]["fourth"] = dict(config["engines"]["gemma"], name="追加モデル")
    data = dict(schema=1, run_id=name, started_at="2026-12-23T12:00:00+00:00", quick=quick,
                phase="baseline", config=config, engines=engines, suites=None, python="3.12.15",
                macos="27.3.1", physical_memory_mb=32768, models={}, synthetic=True)
    if not quick:
        data["frozen"] = {"timestamp": data["started_at"], "sha256": {"config.json#scoring": "a"*64}}
    return data


def start(engine):
    return dict(event="start", started_at="2026-12-23T12:00:00+00:00", engine=engine, context=8192,
                load_s=11, server_load_s=None, metadata=dict(size_bytes=777*1024**2, model_hash="a"*64,
                version="0.40.25", dflash_evidence=None, details={"quantization_level": "nvfp4"}))


def trial(engine, item="speed-001", suite="speed", rep=1, speed=10, total=20, status="ok", **fields):
    profile = "speed" if suite in ("speed", "soak", "warmup") else "capability"
    row = dict(schema=1, run_id="fake", engine=engine, suite=suite, item_id=item, rep=rep,
               phase="baseline", profile=profile, started_at="2026-12-23T12:00:00+09:00",
               status=status, error=None if status == "ok" else "失敗", retry_count=0,
               answer=ATTACK, tool_trace=[], finish_reason="stop", truncated=False,
               client=dict(ttft_any_s=1, ttft_visible_s=30**.5, total_s=total, gen_tps=speed,
                           visible_chars=400, ja_chars_per_s=None, sec_per_1000_chars=None),
               server={}, tokens={}, mem={}, thermal=None, power="AC", cache_warning=False, steps=[])
    if suite == "soak":
        row.update(soak_session=1, soak_elapsed_s=0)
    row.update(fields)
    for section, keys in (("mem", "proc_mem_peak_mb proc_footprint_peak_mb proc_rss_peak_mb system_used_mb "
                                  "swap_used_mb_before swap_used_mb_after free_pct_min"),
                          ("server", "gen_tps prompt_tps load_s ttft_s source"),
                          ("tokens", "prompt completion reasoning cached")):
        row[section] = dict.fromkeys(keys.split()) | row[section]
    row["key"] = "|".join([engine, row["profile"], suite, item, str(rep)])
    return row


def score(row, value=None, checks=(), judge=None, **metrics):
    defaults = {
        "coding": dict(passed=True, compiled=True, test_pass_rate=1, api_error=False,
                       failures="", repairs=0, time_to_correct_s=20),
        "structured": dict(json_valid=True, raw_valid=True, fence=False, explanation=False,
                           schema_valid=True, field_accuracy=1, number_accuracy=None, date_accuracy=None,
                           null_accuracy=None, hallucination=False, fields={}),
        "agent": dict(completed=True, tool_selection=1, arguments=1, unnecessary_calls=0,
                      error_recovery=None, loop=False, total_s=20),
        "rsi": dict(initial=0, final=0, gain=0, holdout=0, rounds=0, time_to_improve_s=None,
                    repeated_errors=0, new_error_rate=None),
    }
    if row["status"] == "ok":
        metrics = defaults.get(row["suite"], {}) | metrics
    return {**{k: row[k] for k in ("key", "suite", "item_id", "engine")}, "score": value,
            "checks": [dict(type=t, score=s, axis=a, detail="理由") for t, a, s in checks],
            "judge": {a: {"score": v, "reason": ATTACK} for a, v in judge.items()} if judge else None,
            "static_only": False, "metrics": metrics}


def report(raw, scores=(), engines=None, snapshot=None, items=DATASET):
    snapshot = snapshot or manifest(engines or list(dict.fromkeys(r["engine"] for r in raw)))
    return aggregate("fake", "baseline", raw, scores, [], snapshot, CONFIG, items)


def summary(raw, scores=(), engines=None, **kwargs):
    data = report(raw, scores, engines, **kwargs)
    return {(r["engine"], r["scope"], r["metric"]): r for r in data["table"]}


class AggregateTests(unittest.TestCase):
    def test_hand_calculation(self):
        rows = [trial("gemma", mem=dict(proc_mem_peak_mb=16384, proc_footprint_peak_mb=2048, swap_used_mb_before=32,
                                        swap_used_mb_after=2080)),
                trial("gemma", "s", "soak", speed=40),
                trial("gemma", "s", "soak", rep=2, speed=30, soak_elapsed_s=870, started_at="2026-12-23T12:14:30+09:00")]
        scores = []

        def graded(suite, *args, **kwargs):
            row = trial("gemma", suite, suite, total=(10 * 180)**.5)
            rows.append(row)
            scores.append(score(row, *args, **kwargs))

        graded("japanese", checks=[("exact", a, 1) for a in AXES if a != "自然さ"], judge={"自然さ": 2})
        graded("reasoning", .6)
        graded("coding", judge={"可読性": 4, "指示遵守": 0}, passed=0, test_pass_rate=.5)
        graded("business", .8)
        graded("rag", .5)
        graded("structured", schema_valid=False, field_accuracy=.5, checks=[("json_valid", "", 1), ("json_schema", "", 0), ("json_fields", "", .5)])
        graded("agent", completed=1, tool_selection=.5, arguments=0)
        graded("rsi", 0, holdout=0)
        table = summary(rows, scores)
        # 日本語18、推論9、コード3、実務9、エージェント7、速度7.5、メモリ・安定6。
        for metric, expected in {"日本語": 90, "推論": 60, "コーディング": 20, "実務": 60,
                                 "エージェント": 70, "速度": 50, "メモリ・安定": 60,
                                 "総合評価（配点）": 100, "総合評価": 59.5, "全構成共通": 59.5}.items():
            with self.subTest(metric=metric):
                self.assertAlmostEqual(table["gemma", "総合", metric]["value"], expected)

    def test_missing_and_zero_and_common_weights(self):
        a = trial("gemma", "q", "japanese", total=None)
        b = trial("muse_on", "q", "japanese", total=None)
        table = summary([a, b], [score(a, checks=[("exact", "正確性", 0)], judge={"表現力": 4}),
                                 score(b, checks=[("exact", "正確性", 1)])])
        def result(engine, name):
            return table[engine, "総合", name]["value"]
        self.assertIsNone(result("gemma", "速度"))
        self.assertEqual(result("gemma", "総合評価（配点）"), 8)
        self.assertEqual(result("gemma", "総合評価（得点）"), 4)
        self.assertEqual(result("gemma", "全構成共通（配点）"), 6)
        self.assertAlmostEqual(result("gemma", "全構成共通"), 100 / 3)
        self.assertEqual(result("muse_on", "全構成共通"), 100)
        # 起動できず試行がない構成は共通配点の対象からも外す。
        measured = summary([a, trial("fourth", "w", "warmup")], engines=MODELS)
        self.assertEqual(measured["gemma", "総合", "全構成共通"]["value"], 100)
        self.assertEqual({k[0] for k in measured}, {"gemma", "DFlash-2"})

    def test_static_repair_and_recommended_excluded(self):
        code = trial("gemma", "c", "coding")
        repair = trial("gemma", "c", "coding_repair")
        other = trial("gemma", "c", "coding", profile="recommended")
        static = dict(score(code), static_only=True, metrics={"reason":"静的評価のみ", "repairs":0,
                                                            "time_to_correct_s":None})
        table = summary([code, repair, other], [static,
                        score(repair, passed=1), score(other, passed=1, test_pass_rate=1)])
        self.assertIsNone(table["gemma", "総合", "コーディング"]["value"])
        self.assertEqual(table["gemma", "recommended", "初回全テスト合格率"]["value"], 100)

    def test_json_fence_and_phase_isolation(self):
        rows = [trial("gemma", "q", "structured", answer='```json\n{"a":1}\n```'),
                trial("gemma", "p", "structured", answer='説明\n{"a":1}')]
        scores = [score(rows[0], fence=True, raw_valid=False),
                  score(rows[1], json_valid=False, raw_valid=False, explanation=True, schema_valid=False, field_accuracy=0)]
        table = summary(rows, scores)
        for name, expected in (("フェンス混入率", 50), ("JSON構文成功率（除去前）", 0),
                               ("JSON構文成功率（フェンス除去後）", 50)):
            self.assertEqual(table["gemma", "capability", name]["value"], expected)
        table = summary([rows[0], dict(rows[0], phase="optimize:test")], scores)
        self.assertIsNone(table["gemma", "総合", "JSON"]["value"])

    def test_six_speed_items_use_language_not_display_category(self):
        rows = []
        for engine, speeds in (("gemma", [10, 20, 999, 1, 1, 1]), ("muse_on", [18, 18, 1, 1, 1, 1])):
            for item, speed in zip(DATASET, speeds, strict=True):
                row = trial(engine, item)
                row["client"]["visible_chars"] = speed * 20
                rows.append(row)
        self.assertEqual(DATASET["speed-003"]["display_category"], "日本語")
        run = report(rows)
        self.assertEqual([(r["engine"], r["value"], r["n"]) for rank in run["tiles"]["最速"] for r in rank],
                         [("muse_on", 18, 2), ("gemma", 15, 2)])
        table = summary(rows)
        self.assertAlmostEqual(table["gemma", "総合", "速度"]["value"], (8 * 15 / 40 + 1.5) / 11 * 100)

    def test_frozen_settings_control_weights_and_thresholds(self):
        snap = manifest(["gemma"])
        cfg = snap["config"]["scoring"]
        cfg["weights"].update(japanese=30, reasoning=5)
        cfg["japanese"].update(自然さ=30, 正確性=10)
        cfg["coding"].update(first_pass=.2, test_pass=.7)
        cfg["agent"].update(completion=.1, tool_selection=.7)
        cfg["structured"].update(syntax=.5, fields=.3, strip_fence=False)
        cfg["speed"].update(ja_chars_total_s=[6, 80], ttft_visible_s_log=[5, 6, 30], capability_s_log=[4, 5, 20])
        cfg["stability"].update(proc_mem_ratio=[3, .5, .8], swap_mb=[3, 0, 2048])
        rows = [trial("gemma", suite, suite) for suite in ("japanese","coding","agent","structured")]
        scores = [score(rows[0], checks=[("exact","正確性",0)], judge={"自然さ":4}),
                  score(rows[1], passed=False, test_pass_rate=.5, judge={"可読性":0}),
                  score(rows[2], tool_selection=0), score(rows[3], raw_valid=False, fence=True)]
        rows.append(trial("gemma", mem=dict(proc_mem_peak_mb=16384, swap_used_mb_before=0, swap_used_mb_after=2048)))
        table = summary(rows, scores, snapshot=snap)
        for key, expected in (("日本語",75),("コーディング",35),("エージェント",30),("JSON",50),
                              ("速度",6.5/15*100),("メモリ・安定",5/8*100),("総合評価（配点）",12 + 15 + 10 + 5 + 15 + 8)):
            with self.subTest(key=key):
                self.assertAlmostEqual(table["gemma","総合",key]["value"], expected)

    def test_no_rsi_warmup_or_recommended_in_totals(self):
        base = trial("gemma", mem=dict(proc_mem_peak_mb=8000, swap_used_mb_before=0, swap_used_mb_after=0))
        extra = [trial("gemma", suite, suite, status="timeout", profile=profile,
                       mem=dict(proc_mem_peak_mb=32000, swap_used_mb_before=0, swap_used_mb_after=6000))
                 for suite, profile in (("rsi","capability"), ("warmup","speed"), ("coding","recommended"))]
        before = summary([base])
        after = summary([base, *extra])
        for key in before:
            if key[1] == "総合":
                self.assertEqual(before[key], after[key])
        self.assertEqual(after["gemma","全体","タイムアウト件数"]["value"], 2)

    def test_timeout_zero_and_error_missing(self):
        rows = [trial("gemma", status, "reasoning", status=status) for status in ("ok", "error", "timeout")]
        table = summary(rows, [score(rows[0], 1), score(rows[1]), score(rows[2])])
        self.assertEqual(table["gemma","総合","推論"]["value"], 50)
        self.assertEqual(table["gemma","capability","推論正答率"]["n"], 2)
        for label in ("エラー件数","タイムアウト件数"):
            self.assertEqual(table["gemma","全体",label]["value"], 1)
        ja = {"q": dict(checks=[dict(axis="正確性")], judge={"axes":{"自然さ":"基準"}})}
        for suite, label in (("japanese","日本語"), ("coding","コーディング"), ("agent","エージェント"),
                             ("structured","JSON"), ("rag","実務"), ("business","実務")):
            with self.subTest(suite=suite):
                row = trial("gemma", "q", suite, status="timeout")
                self.assertEqual(summary([row], items=ja)["gemma","総合",label]["value"], 0)

    def test_rejected_fenced_json_is_not_reparsed(self):
        rows = [trial("gemma", str(i), "structured", answer="```json\n" + body + "\n```")
                for i, body in enumerate(['{"a":1,"a":2}', '{"a":NaN}', '{"a":Infinity}'])]
        scores = [score(r, fence=True, raw_valid=False, json_valid=False, schema_valid=False, field_accuracy=0)
                  for r in rows]
        table = summary(rows, scores)
        self.assertEqual(table["gemma","総合","JSON"]["value"], 0)
        self.assertEqual(table["gemma","capability","フェンス混入率"]["value"], 100)
        self.assertEqual(table["gemma","capability","JSON構文成功率（フェンス除去後）"]["value"], 0)

    def test_soak_restart_last_session_only(self):
        rows = [trial("gemma", "s", "soak", rep=9, speed=999, status="error",
                      mem={"swap_used_mb_before":0,"swap_used_mb_after":9999}),
                trial("gemma", "s", "soak", rep=10, speed=999, soak_elapsed_s=850)]
        for i, elapsed in enumerate([1, 60, 240, 540, 840]):
            rows.append(trial("gemma", "s", "soak", rep=i+1, speed=[40, 999, 38, 35, 30][i],
                              soak_elapsed_s=elapsed, soak_session=2))
        table = summary(rows)
        for window, expected in zip(("0–1","4–6","9–11","14–15"),(40,38,35,30)):
            self.assertEqual(table["gemma",f"soak {window}分","生成速度"]["value"], expected)
        self.assertEqual(table["gemma","soak","連続推論時の速度低下"]["value"], 25)
        self.assertEqual(table["gemma","全体","エラー件数"]["value"], 0)
        self.assertIsNone(table["gemma","全体","スワップ増減"]["value"])

    def test_dflash_pairs(self):
        off, on = MODELS[1:3]
        rows = [trial(off), trial(on, speed=20, total=5),
                trial(off, "speed-002", speed=40, total=10), trial(on, "speed-002", speed=20, total=15),
                trial(on, rep=2, speed=999), trial(off, rep=3, speed=1),
                trial(off, "speed-004"), trial(on, "speed-004", status="timeout"),
                trial(on, rep=3, phase="optimize:test"), trial(off, rep=2, profile="recommended")]
        table = summary(rows)
        overall = table["DFlash-2", "speed", "高速化倍率"]
        self.assertEqual([overall[k] for k in ("n", "mean", "median", "min", "max", "stdev")],
                         [2, 1.25, 1.25, .5, 2, .75])
        self.assertEqual(table["DFlash-2", "speed", "時間短縮率"]["value"], 12.5)
        self.assertEqual(table["DFlash-2", "speed / speed / speed-002 · 図書室の改善", "時間短縮率"]["value"], -50)
        for key in ("高速化倍率", "時間短縮率"):
            self.assertIsNone(table["DFlash-2", "speed / 用途 / Python", key]["value"])
            self.assertIsNone(summary([trial(on)])["DFlash-2", "speed", key]["value"])
            self.assertIsNone(summary([trial(on), trial(off, speed=0, total=0)])["DFlash-2", "speed", key]["value"])

    def test_resume_and_failures(self):
        rows = [trial("gemma", status="error"), trial("gemma"), trial("gemma", rep=2, status="timeout"),
                trial("gemma", rep=3, status="error"), trial("gemma", rep=4, truncated=True, speed=12),
                trial("gemma", suite="warmup", speed=999)]
        table = summary(rows)
        for name in ("エラー率", "タイムアウト率", "途中終了率"):
            self.assertEqual(table["gemma", "speed", name]["value"], 25)
        self.assertEqual(table["gemma", "speed", "生成速度"]["value"], 11)
        self.assertEqual(table["gemma", "全体", "エラー・タイムアウト率"]["value"], 50)

    def test_tile_rules_v11(self):
        rows = []
        for engine, speeds, peak in (("muse_off", [10, 20, 40], 18000),
                                     ("muse_on", [20, 60, 30], 15000)):
            for rep, speed in enumerate(speeds):
                rows.append(trial(engine, rep=rep, speed=speed, mem={
                    "proc_mem_peak_mb": peak, "proc_rss_peak_mb": 14000,
                    "proc_footprint_peak_mb": 1300}))
        rows.extend([trial("muse_on", rep=4, speed=999), trial("muse_on", "speed-002", speed=5),
                     trial("muse_off", "speed-002", speed=10), trial("gemma", "speed-004", speed=999),
                     trial("gemma", mem={"proc_footprint_peak_mb": 500}),
                     trial("muse_on", "q", "business", mem={"proc_mem_peak_mb": 16000}),
                     trial("muse_on", "q", "soak", mem={"proc_mem_peak_mb": 19000})])
        run = report(rows)
        tiles = run["tiles"]
        self.assertEqual(list(tiles), ["総合評価", "最速", "日本語", "コーディング", "メモリ効率", "DFlash-2倍率"])
        self.assertEqual(len(tiles["最速"][0]), 3)
        self.assertEqual(tiles["最速"][0][0]["value"], 20)
        self.assertEqual(tiles["日本語"], [])
        self.assertEqual(tiles["総合評価"][0][0]["metric"], "全構成共通")
        self.assertEqual(tiles["メモリ効率"][0][0]["engine"], "muse_on")
        self.assertEqual(tiles["メモリ効率"][0][0]["value"], 16000)
        self.assertEqual(len(tiles["メモリ効率"]), 2)
        # 1問目は中央値の比 30/20。反復ごとの比の中央値 2 とは異なる。
        flash = tiles["DFlash-2倍率"][0][0]
        self.assertEqual([flash[k] for k in ("min", "value", "max", "n")], [.5, 1, 1.5, 2])
        by_key = {(r["engine"], r["scope"], r["metric"]): r["value"] for r in run["table"]}
        self.assertEqual(by_key["muse_on", "全体", "RSS（実測）"], 14000)
        self.assertEqual(by_key["muse_on", "全体", "footprint（実測）"], 1300)
        self.assertEqual(by_key["DFlash-2", "speed / speed / speed-001 · 短い質問", "メモリ差"], -3000)


class OfflineCheck(HTMLParser):
    def handle_starttag(self, tag, attrs):
        assert tag not in ("img", "iframe", "object", "embed", "link")
        for name, value in attrs:
            assert name not in ("src", "srcset", "action", "poster")
            if name == "href":
                assert value.startswith("#")


class GenerationTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory(dir=TESTS / "fixtures/report")
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.reports = self.root / "reports"
        self.write("datasets/speed.jsonl", ITEMS)
        self.write("config.json", CONFIG)

    def write(self, relative, data):
        path = self.root / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        if isinstance(data, list):
            data = "\n".join(json.dumps(r) for r in data)
        elif isinstance(data, dict):
            data = json.dumps(data)
        path.write_text(data, encoding="utf-8")

    def make_run(self, name, rows, scores=None, quick=False):
        folder = f"results/runs/{name}/"
        engines = list(dict.fromkeys(r["engine"] for r in rows))
        snapshot = manifest(engines, name, quick)
        sessions = []
        for engine in engines:
            session = start(engine)
            snapshot["models"][engine] = session["metadata"]
            sessions.extend([session, dict(event="stop", engine=engine, stopped_at="2026-12-23T12:01:00+00:00")])
        self.write(folder+"manifest.json", snapshot)
        self.write(folder+"sessions.jsonl", sessions)
        self.write(folder+"raw.jsonl", [dict(r, run_id=name) for r in rows])
        self.write(folder+"scores.jsonl", scores if scores is not None else [score(r) for r in rows])
        return self.root / folder

    def payload(self):
        html = (self.reports / "benchmark_dashboard.html").read_text()
        return json.loads(re.search(r'<script id="data" type="application/json">(.*?)</script>', html, re.S)[1])

    def test_offline_consistency(self):
        self.make_run("old", [trial("gemma")])
        rows = [trial(e) for e in MODELS] + [trial("gemma", rep=2, truncated=True, finish_reason="length"),
                trial("fourth", rep=2, status="timeout"), trial("muse_on", rep=3, status="error"),
                trial("gemma", rep=3, phase="optimize:other")]
        self.make_run("fake", rows, [score(rows[0], judge={"自然さ": 3})], quick=True)
        generate(self.root, "fake")
        html = (self.reports / "benchmark_dashboard.html").read_text(encoding="utf-8")
        md = (self.reports / "benchmark_result.md").read_text(encoding="utf-8")
        csv_data = (self.root / "results/benchmark_summary.csv").read_bytes().decode()
        blob = re.search(r'<script id="data" type="application/json">(.*?)</script>', html, re.S)[1]
        self.assertFalse(set("<>&\u2028\u2029").intersection(blob))
        data = json.loads(blob)
        self.assertEqual(data["csv"], csv_data)
        self.assertEqual([r["phase"] for r in data["runs"]], ["baseline", "optimize:other", "baseline"])
        first = data["runs"][0]
        self.assertEqual(first["trials"][0]["answer"], ATTACK)
        self.assertEqual(len(first["names"]), 4)
        self.assertEqual(len(first["tiles"]), 6)
        self.assertNotIn("trials", data["runs"][2])
        self.assertTrue(first["synthetic"] and first["quick"])
        self.assertIn("合成データ", md)
        self.assertIn("途中終了", md)
        self.assertIn("未記入", md)
        for header, divider in zip(md.splitlines(), md.splitlines()[1:]):
            if divider.startswith("|---"):
                self.assertEqual(header.count("|"), divider.count("|"))
        self.assertNotIn(ATTACK, md)
        self.assertNotIn(ATTACK, html)
        self.assertIn("connect-src 'none'", html)
        self.assertEqual(html.count("</script>"), 2)
        OfflineCheck().feed(html)
        script = html.replace(blob, "")
        self.assertNotRegex(script, r"fetch\s*\(|XMLHttpRequest|WebSocket|sendBeacon|@import|url\(|innerHTML|insertAdjacentHTML")
        csv_rows = list(csv.DictReader(io.StringIO(csv_data)))
        embedded = [r for run in data["runs"][:2] for r in run["table"]]
        self.assertEqual(csv_rows, [{k: "" if v is None else str(v) for k, v in row.items()} for row in embedded])
        self.assertTrue(any(r["metric"] == "モデルロード時間" and r["value"] == 11 for r in first["table"]))
        self.write("reports/analysis.json", {"結論": "記入済み", "推奨": ATTACK})
        generate(self.root, "fake")
        self.assertIn("記入済み", (self.reports / "benchmark_result.md").read_text(encoding="utf-8"))
        self.assertNotIn(ATTACK, (self.reports / "benchmark_dashboard.html").read_text(encoding="utf-8"))

    def test_analysis_belongs_to_run(self):
        self.make_run("a", [trial("gemma")])
        self.make_run("b", [trial("gemma")])
        self.write("reports/analysis.json", {"run_id": "a", "結論": "aの結論"})
        generate(self.root, "a")
        self.assertEqual(self.payload()["analysis"]["結論"], "aの結論")
        generate(self.root, "b")
        self.assertEqual(self.payload()["analysis"], {})
        self.assertNotIn("aの結論", (self.reports / "benchmark_result.md").read_text(encoding="utf-8"))

    def test_display_units(self):
        script = (TESTS.parent / "src/reporting/dashboard.js").read_text(encoding="utf-8")
        helpers = script[script.index("const fmt ="):script.index("const section =")]
        code = helpers + """console.log(JSON.stringify([-24,48,0,null,2048,-3824].map(value=>
          [short({value,unit:"MB"}),value===null?null:fmt(value)])));"""
        out = subprocess.run(["node", "-e", code], capture_output=True, text=True, check=True, timeout=20).stdout
        self.assertEqual([row[0] for row in json.loads(out)],
                         ["-24 MB", "48 MB", "0 MB", "N/A", "2.0 GiB", "-3.7 GiB"])

    def test_browser_fixture(self):
        self.make_run("old", [trial("gemma", speed=42)])
        rows = [trial(m, item) for m in MODELS for item in DATASET]
        rows += [trial("gemma", "q", "agent", status="timeout"), trial("gemma", "q", "coding", status="error")]
        self.make_run("new", rows)
        generate(self.root, "new")
        current, old = self.payload()["runs"]
        self.assertEqual(len(current["names"]), 4)
        self.assertEqual(old["run_id"], "old")
        self.assertTrue(any(r["metric"] == "生成速度" and r["value"] == 42 for r in old["table"]))
        self.assertEqual(sum(r["category"] == "コーディング" for r in current["trials"]), 8)
        html = (self.reports / "benchmark_dashboard.html").read_text()
        self.assertIn("エラー件数", html)
        self.assertIn("タイムアウト件数", html)

    def test_real_contract_integration(self):
        rows = [trial("gemma", "code-001", "coding"), trial("gemma", "agent-001", "agent"),
                trial("gemma", "json-001", "structured"), trial("gemma", "rsi-001", "rsi")]
        rows[0]["mem"]["proc_mem_peak_mb"] = 16384
        scores = [score(rows[0], 1, checks=[("hidden_tests","テスト",1)]),
                  score(rows[1], .8, tool_selection=0), score(rows[2], 1), score(rows[3], .5, gain=.25)]
        folder = self.make_run("full", rows, scores)
        self.write("config.json", {"scoring": {}})
        output = io.StringIO()
        with redirect_stderr(output):
            generate(self.root)
        self.assertEqual(output.getvalue(), "")
        run = self.payload()["runs"][0]
        self.assertEqual(run["names"]["gemma"], "Gemma 4 12B")
        self.assertEqual(run["conditions"]["採点基準"], CONFIG["scoring"])
        self.assertEqual(run["conditions"]["測定条件"]["physical_memory_mb"], 32768)
        self.assertEqual(run["conditions"]["起動・ロード"][0]["metadata"]["size_bytes"], 777*1024**2)
        values = {(r["scope"],r["metric"]):r["value"] for r in run["table"] if r["engine"]=="gemma"}
        self.assertEqual(values["全体","モデル容量"], 777)
        self.assertEqual(values["総合","コーディング"], 100)
        self.assertEqual(values["総合","エージェント"], 80)
        self.assertEqual(values["capability / rsi","gain"], .25)
        self.assertAlmostEqual(values["総合","総合評価（配点）"], 13.5+10+5+4+4+2)
        self.assertAlmostEqual(values["総合","メモリ・安定"], 100*4/6)
        frozen = json.loads((folder/"manifest.json").read_text())
        frozen["config"]["scoring"]["agent"].update(completion=.4,tool_selection=.4)
        self.write("results/runs/full/manifest.json", frozen)
        generate(self.root)
        rows = self.payload()["runs"][0]["table"]
        self.assertAlmostEqual(next(r["value"] for r in rows if r["metric"]=="エージェント"),60)

    def test_warn_missing_not_null(self):
        rows = [trial("gemma", "code-001", "coding"), trial("gemma", "agent-001", "agent"),
                trial("gemma", "json-001", "structured"), trial("gemma")]
        scores = [score(r) for r in rows]
        for i, key in enumerate(("passed","tool_selection","json_valid")):
            del scores[i]["metrics"][key]
        folder = self.make_run("fake", rows, scores)
        snap = json.loads((folder/"manifest.json").read_text())
        del snap["physical_memory_mb"]
        self.write("results/runs/fake/manifest.json", snap)
        session = start("gemma")
        del session["metadata"]["size_bytes"]
        self.write("results/runs/fake/sessions.jsonl", [session])
        self.write("datasets/speed.jsonl", [{"id":"speed-001","display_category":"日本語"}])
        output = io.StringIO()
        with redirect_stderr(output):
            generate(self.root)
        for name in ("passed", "tool_selection", "json_valid", "physical_memory_mb", "size_bytes", "lang"):
            self.assertIn(name, output.getvalue())
        for name in ("server_load_s","error_recovery","null_accuracy"):
            self.assertNotIn(name, output.getvalue())
        self.assertEqual(self.payload()["runs"][0]["tiles"]["最速"], [])

    def test_broken_history_isolated(self):
        self.make_run("target", [trial("gemma")])
        folder = self.make_run("broken", [trial("gemma")])
        with (folder/"raw.jsonl").open("a") as stream:
            stream.write('\n{"key":')
        output = io.StringIO()
        with redirect_stderr(output):
            generate(self.root, "target")
            self.assertIn("broken", output.getvalue())
            self.assertEqual([r["run_id"] for r in self.payload()["runs"]], ["target"])
            with self.assertRaises(ValueError):
                generate(self.root, "broken")
        self.assertEqual(self.payload()["runs"][0]["run_id"],"target")

    def test_soak_restart_before_first_sample(self):
        folder = self.make_run("fake", [trial("gemma"), trial("gemma","s","soak",speed=999)])
        with (folder/"sessions.jsonl").open("a") as stream:
            for event, number in [("soak_start", 1), ("soak_error", 1), ("soak_start", 2)]:
                stream.write("\n" + json.dumps(dict(event=event, engine="gemma", soak_session=number)))
        generate(self.root)
        run = self.payload()["runs"][0]
        self.assertEqual([t["suite"] for t in run["trials"]], ["speed"])
        self.assertIsNone(next(r["value"] for r in run["table"]
                               if r["scope"] == "soak 0–1分" and r["metric"] == "生成速度"))

    def test_latest_prefers_full_unless_explicit(self):
        for n, name in enumerate(("z-old", "a-full", "quick"),1):
            folder = self.make_run(name,[trial("gemma")],quick=name=="quick")
            os.utime(folder/"raw.jsonl", (n,n))
        for requested, expected in ((None,"a-full"), ("latest","a-full"), ("quick","quick")):
            generate(self.root, requested)
            self.assertEqual(self.payload()["runs"][0]["run_id"], expected)

    def test_empty(self):
        generate(self.root)
        self.assertIn("まだ測定結果がありません。./run_all.sh を実行してください。",
                      (self.reports / "benchmark_dashboard.html").read_text(encoding="utf-8"))
        with self.assertRaises(ValueError):
            generate(self.root, "missing")

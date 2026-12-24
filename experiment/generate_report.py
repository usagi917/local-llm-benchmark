"""指定した測定の集計と、保存済み測定を比較できるレポートを生成する。"""

import argparse
import json
import sys
from pathlib import Path

from src.reporting.aggregate import ABILITY, MEASURES, aggregate
from src.reporting.render import csv_text, dashboard, markdown


def read(path):
    return json.loads(path.read_text(encoding="utf-8")) if path.exists() else {}


def lines(path):
    if path.exists():
        with path.open(encoding="utf-8") as stream:
            for line in stream:
                if line.strip():
                    yield json.loads(line)


METRICS = {
    "coding": "compiled passed test_pass_rate api_error failures repairs time_to_correct_s",
    "agent": "completed tool_selection arguments unnecessary_calls error_recovery loop total_s",
    "structured": ("json_valid raw_valid fence explanation schema_valid field_accuracy "
                   "number_accuracy date_accuracy null_accuracy hallucination"),
    "rsi": "initial final gain holdout rounds time_to_improve_s repeated_errors new_error_rate",
}


def warn_missing(run_id, manifest, raw, scores, sessions, items):
    """存在しないキーだけを測定ごとにまとめる。明示的な null は欠測として正常。"""
    missing = set()

    def check(obj, prefix, keys):
        if obj is not None:
            missing.update(f"{prefix}.{key}" for key in keys.split() if key not in obj)

    check(manifest, "manifest", "config physical_memory_mb models macos python quick phase engines started_at")
    if not manifest.get("quick"):
        check(manifest, "manifest", "frozen")
    config = manifest.get("config") or {}
    check(config, "manifest.config", "engines profiles scoring soak")
    check(config.get("soak"), "manifest.config.soak", "windows_min")
    for engine in manifest.get("engines") or []:
        check((config.get("engines") or {}).get(engine, {}), f"config.engines.{engine}", "name")
    for session in sessions:
        check(session, "sessions", "event engine")
        if session.get("event") == "start":
            check(session, "sessions.start", "load_s server_load_s context metadata")
            check(session.get("metadata"), "sessions.start.metadata", "size_bytes model_hash version dflash_evidence details")
    by_key = {s["key"]: s for s in scores}
    for row in raw:
        suite = row["suite"]
        check(row, "raw", "client server tokens mem status profile phase started_at truncated "
                           "cache_warning answer error power thermal")
        for path in (*MEASURES, "client.visible_chars", "server.source"):
            parent, key = path.split(".")
            check(row.get(parent), f"raw.{parent}", key)
        if suite == "soak":
            check(row, "raw.soak", "soak_session soak_elapsed_s")
        if suite == "speed":
            check(items.get(row["item_id"], {}), row["item_id"], "lang")
        if row["status"] != "ok" or suite not in (*ABILITY, "rsi", "coding_repair"):
            continue
        score = by_key.get(row["key"])
        if score is None:
            missing.add(f"scores.jsonl（{suite} の採点行）")
            continue
        check(score, f"scores.{suite}", "suite item_id engine checks judge score static_only metrics")
        for result in score.get("checks") or []:
            check(result, f"scores.{suite}.checks", "axis score")
        for review in (score.get("judge") or {}).values():
            check(review, f"scores.{suite}.judge", "score reason")
        keys = METRICS.get("coding" if suite == "coding_repair" else suite, "")
        if score.get("static_only"):
            keys = "repairs time_to_correct_s"
        check(score.get("metrics"), f"scores.{suite}.metrics", keys)
    if missing:
        print(f"警告 [{run_id}] 記録にキーがありません　" + "、".join(sorted(missing)), file=sys.stderr)


def load(directory, manifest, items):
    raw = list(lines(directory / "raw.jsonl"))
    scores = list(lines(directory / "scores.jsonl"))
    sessions = list(lines(directory / "sessions.jsonl"))
    warn_missing(directory.name, manifest, raw, scores, sessions, items)
    config = manifest["config"]
    for phase in sorted({r["phase"] for r in raw} or {manifest["phase"]}):
        data = aggregate(directory.name, phase, raw, scores, sessions, manifest, config, items)
        data["conditions"] = {
            "測定条件": {k: manifest[k] for k in ("macos", "python", "physical_memory_mb", "models",
                                             "engines", "frozen", "quick", "phase", "merged_from") if k in manifest},
            "測定設定": {k: config[k] for k in ("rounds", "timeout_s", "soak", "warmup", "quick") if k in config},
            "生成設定": config.get("profiles"),
            "構成別の生成設定（上書き）": {n: config["engines"][n]["profiles"] for n in data["names"]
                                      if config["engines"].get(n, {}).get("profiles")},
            "採点基準": config["scoring"],
            "起動・ロード": [{k: s[k] for k in ("event", "engine", "started_at", "stopped_at",
                              "load_s", "server_load_s", "context", "metadata", "elapsed_s", "reason",
                              "soak_session", "status")
                            if k in s} for s in sessions],
        }
        yield data


def history(results, run_id, items):
    paths = sorted((results / "runs").glob("*/raw.jsonl"),
                   key=lambda p: (p.stat().st_mtime_ns, p.parent.name), reverse=True)
    candidates = {}
    for path in paths:
        name = path.parent.name
        try:
            manifest = read(path.parent / "manifest.json")
            if not isinstance(manifest, dict) or not manifest:
                raise ValueError("manifest.json がありません、または形式が不正です")
            candidates[name] = manifest
        except (OSError, ValueError) as exc:
            if name == run_id:
                print(f"警告 [{name}] 測定条件を読み込めません　{exc}", file=sys.stderr)
                raise
            print(f"警告 [{name}] 壊れた測定条件のため履歴から除外しました　{exc}", file=sys.stderr)
    if run_id is None:
        run_id = max(candidates, default=None, key=lambda k: (
            candidates[k].get("quick") is False, bool(candidates[k].get("merged_from"))))
    if run_id is None:
        return []
    if run_id not in candidates:
        raise ValueError(f"測定が見つかりません（{run_id}）")
    runs = []
    for name in sorted(candidates, key=lambda k: k != run_id):
        try:
            phases = list(load(results / "runs" / name, candidates[name], items))
        except (OSError, ValueError, TypeError, KeyError, AttributeError, ArithmeticError, IndexError) as exc:
            if name == run_id:
                print(f"警告 [{name}] 測定記録を読み込めません　{exc}", file=sys.stderr)
                raise ValueError(f"測定記録を確認してください（{name}）") from exc
            print(f"警告 [{name}] 壊れた履歴を除外しました　{exc}", file=sys.stderr)
        else:
            runs.extend(phases)
    return runs


def generate(root, run_id=None):
    results = root / "results"
    reports = root / "reports"
    items = {i["id"]: i for path in (root / "datasets").glob("*.jsonl") for i in lines(path)}
    runs = history(results, None if run_id == "latest" else run_id, items)
    current = [r for r in runs if r["run_id"] == runs[0]["run_id"]]
    analysis = read(reports / "analysis.json")
    # 別の測定について書いた結論を、この測定の結論として表示しない。
    if current and analysis.get("run_id") not in (None, current[0]["run_id"]):
        analysis = {}
    csv = csv_text(current)
    md = markdown(current, analysis)
    html = dashboard(runs, analysis, csv)
    results.mkdir(exist_ok=True)
    reports.mkdir(exist_ok=True)
    (results / "benchmark_summary.csv").write_text(csv, encoding="utf-8", newline="")
    (reports / "benchmark_result.md").write_text(md, encoding="utf-8")
    (reports / "benchmark_dashboard.html").write_text(html, encoding="utf-8")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--run", help="測定ID（省略時は統合、フル、簡易の順に最新を選択）")
    args = parser.parse_args()
    try:
        generate(Path(__file__).resolve().parent, args.run)
    except (ValueError, OSError) as error:
        parser.error(str(error))

"""採点前の固定、匿名レビュー、採点結果の再生成。既定は最新のフル測定、なければ最新の簡易測定。"""
import argparse
import json
import random
import secrets
import sys
from pathlib import Path
from statistics import mean

from src.evaluators import coding
from src.evaluators.agent_loop import agent_scores
from src.evaluators.checks import result, run_checks, structured_metrics
from src.evaluators.dataset import ROOT, freeze, hashes, load_items, render_messages
from src.evaluators.rsi_loop import rsi_scores


def entries(run_dir):
    items = {item["id"]: item for item in load_items(None)}
    rows = {}
    for row in coding.read_rows(run_dir / "raw.jsonl"):
        if row["suite"] == "warmup":
            continue
        item = items[coding.base_id(row["item_id"])]
        if row["suite"] == "coding_repair":
            item = {**item, "suite": "coding_repair"}
        rows[row["key"]] = (item, row)
    return list(rows.values())


def write_json(path, data):
    path.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n")


def manifest(run_dir):
    path = run_dir / "manifest.json"
    return json.loads(path.read_text(encoding="utf-8")) if path.exists() else {}


def latest_run(runs):
    def priority(raw):
        return not manifest(raw.parent).get("quick", False), raw.stat().st_mtime_ns

    raw = max(runs.glob("*/raw.jsonl"), key=priority, default=None)
    return raw.parent if raw else None


def scoring_snapshot(run_dir, strict=False):
    current = hashes(ROOT)
    meta = manifest(run_dir)
    frozen = meta.get("frozen") or {}
    saved = frozen.get("sha256", frozen) if isinstance(frozen, dict) else None
    if not meta.get("quick") and saved != current:
        reason = "測定時と現在の採点条件が一致しません" if saved else "測定時の採点条件を確認できません"
        if strict:
            raise SystemExit(f"{run_dir.name}: {reason}。採点を中止します。")
        print(f"警告: {run_dir.name}: {reason}。現在の条件で採点します。", file=sys.stderr)
    return {"sha256": current}


def judge_export(run_dir, pairs):
    folder = run_dir / "judge"
    folder.mkdir(exist_ok=True)
    grouped = {}
    mapping = {}
    for item, row in pairs:
        if item["judge"] is None or row["status"] != "ok":
            continue
        group = grouped.setdefault(row["item_id"], {
            "item_id": row["item_id"], "messages": render_messages(item, ""),
            "axes": item["judge"]["axes"], "answers": {}})
        answer = row["answer"]
        if answer not in group["answers"]:
            group["answers"][answer] = secrets.token_hex(12)
        token = group["answers"][answer]
        mapping.setdefault(token, {"keys": [], "axes": list(group["axes"]),
                                   "sha256": coding.digest(answer.encode())})["keys"].append(row["key"])
    for group in grouped.values():
        group["answers"] = [{"id": token, "answer": text} for text, token in group["answers"].items()]
        random.SystemRandom().shuffle(group["answers"])
    write_json(folder / "bundle.json", list(grouped.values()))
    write_json(folder / "key.json", mapping)


def judge_import(run_dir, path, pairs):
    """入力は匿名ID→軸名→{score: 0〜4 の整数, reason: 理由} の辞書。"""
    folder = run_dir / "judge"
    mapping = json.loads((folder / "key.json").read_text())
    scores = json.loads(path.read_text())
    if not isinstance(scores, dict) or scores.keys() != mapping.keys():
        raise ValueError("匿名IDに不足または余分があります")
    answers = {r["key"]: coding.digest(r["answer"].encode()) for _, r in pairs if r["status"] == "ok"}
    imported = {}
    for token, group in mapping.items():
        axes = scores[token]
        if not isinstance(axes, dict) or set(axes) != set(group["axes"]):
            raise ValueError("採点軸が一致しません")
        for grade in axes.values():
            if (not isinstance(grade, dict) or type(grade.get("score")) is not int
                    or not 0 <= grade["score"] <= 4 or not isinstance(grade.get("reason"), str)
                    or not grade["reason"].strip()):
                raise ValueError("各軸の0〜4の整数点と理由が必要です")
        for key in group["keys"]:
            if answers.get(key) != group["sha256"]:
                raise ValueError("書き出し後に回答が変更されています")
            imported[key] = {"judge": axes, "sha256": group["sha256"]}
    write_json(folder / "imported.json", imported)


def score_item(item, row, run_dir, judge=None):
    score = {key: row[key] for key in ("key", "suite", "item_id", "engine")}
    score.update(checks=[], judge=None, score=None, static_only=False, metrics={})
    if row["status"] != "ok":
        if row["status"] == "timeout" and item["profile"] == "capability":
            score["score"] = 0
        return score
    answer, suite = row["answer"], item["suite"]
    metrics = {}
    total = None
    if suite in ("coding", "coding_repair"):
        metrics = coding.code_metrics(run_dir, item, answer)
        score["static_only"] = "passed" not in metrics
        checks = [] if score["static_only"] else [
            result(item["checks"][0], metrics["test_pass_rate"], metrics["failures"])]
        metrics["repairs"] = int(row["item_id"].split("-")[-1]) if suite == "coding_repair" else 0
        if not score["static_only"]:
            points = 6 * metrics["passed"] + 3 * metrics["test_pass_rate"]
            if judge:
                points += mean(v["score"] / 4 for v in judge.values())
            total = points / (10 if judge else 9)
    elif suite == "agent":
        checks, metrics = agent_scores(item, row)
        total = (6 * metrics["completed"] + 2 * metrics["tool_selection"] + 2 * metrics["arguments"]) / 10
    elif suite == "rsi":
        checks, metrics = rsi_scores(item, row)
    else:
        checks = run_checks(item, answer)
        if suite == "structured":
            _, schema, fields = item["checks"]
            metrics = structured_metrics(answer, schema["schema"], fields["value"])
            total = (metrics["json_valid"] + metrics["schema_valid"] + 3 * metrics["field_accuracy"]) / 5
    values = [check["score"] for check in checks]
    if judge:
        values.extend(v["score"] / 4 for v in judge.values())
    if total is None and values and not score["static_only"]:
        total = mean(values)
    score.update(checks=checks, metrics=metrics, judge=judge, score=total)
    return score


def score_run(run_dir, pairs):
    write_scores(run_dir, pairs, scoring_snapshot(run_dir))


def write_scores(run_dir, pairs, snapshot):
    path = run_dir / "judge/imported.json"
    grades = json.loads(path.read_text()) if path.exists() else {}
    temp = run_dir / "scores.jsonl.tmp"
    times = {}
    for item, row in pairs:
        if item["suite"] in ("coding", "coding_repair") and row["status"] == "ok":
            times[row["engine"], row["profile"], row["item_id"]] = row.get("client", {}).get("total_s")
    with temp.open("w", encoding="utf-8") as stream:
        for item, row in pairs:
            grade = grades.get(row["key"], {})
            judge = grade.get("judge") if grade.get("sha256") == coding.digest((row["answer"] or "").encode()) else None
            score = score_item(item, row, run_dir, judge)
            if item["suite"] in ("coding", "coding_repair") and row["status"] == "ok":
                metrics = score["metrics"]
                ids = [item["id"]] + [f"{item['id']}-repair-{n}" for n in range(1, metrics["repairs"] + 1)]
                durations = [times.get((row["engine"], row["profile"], ident)) for ident in ids]
                metrics["time_to_correct_s"] = (sum(durations) if metrics.get("passed")
                                                 and None not in durations else None)
            print(json.dumps(score, ensure_ascii=False, allow_nan=False), file=stream)
    hash_temp = run_dir / "scoring_hash.json.tmp"
    write_json(hash_temp, snapshot)
    temp.replace(run_dir / "scores.jsonl")
    hash_temp.replace(run_dir / "scoring_hash.json")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    strict_help = "フル測定時と採点条件が一致しない場合は採点前に中止"
    parser.add_argument("--strict", action="store_true", help=strict_help)
    commands = parser.add_subparsers(dest="command")
    commands.add_parser("freeze")
    for cmd in ("score", "code-export", "code-approve", "judge-export", "judge-import"):
        sub = commands.add_parser(cmd)
        sub.add_argument("--run-id", "--run", default="latest")
        if cmd in ("score", "code-approve", "judge-import"):
            sub.add_argument("--strict", action="store_true", default=argparse.SUPPRESS, help=strict_help)
        if cmd == "code-approve":
            sub.add_argument("hashes", nargs="*")
            sub.add_argument("--all-listed", action="store_true")
        elif cmd == "judge-import":
            sub.add_argument("scores", type=Path, help=judge_import.__doc__)
    args = parser.parse_args()
    if args.command == "freeze":
        freeze()
        print("採点条件を results/frozen.json に固定しました")
        return
    runs = ROOT / "results/runs"
    run_id = getattr(args, "run_id", "latest")
    if run_id == "latest":
        run_dir = latest_run(runs)
        if not run_dir:
            parser.error("測定記録がありません")
    else:
        run_dir = runs / run_id
        if run_dir.resolve().parent != runs.resolve() or not (run_dir / "raw.jsonl").is_file():
            parser.error("測定記録が見つかりません")
    if args.command == "judge-export":
        judge_export(run_dir, entries(run_dir))
        print(run_dir / "judge/bundle.json")
    elif args.command == "code-export":
        for name in coding.export_code(run_dir, entries(run_dir)):
            print(run_dir / "code_review" / name)
    else:
        # 設問の読み込みと承認・採点の前に照合し、そのハッシュを結果にも残す。
        snapshot = scoring_snapshot(run_dir, strict=args.strict)
        pairs = entries(run_dir)
        if args.command == "judge-import":
            judge_import(run_dir, args.scores, pairs)
        if args.command == "code-approve":
            if args.all_listed and args.hashes:
                parser.error("承認方法を一つだけ指定してください")
            coding.approve(run_dir, args.hashes, args.all_listed)
        write_scores(run_dir, pairs, snapshot)
        print(run_dir / "scores.jsonl")


if __name__ == "__main__":
    main()

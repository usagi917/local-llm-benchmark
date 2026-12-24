import io
import json
import os
import re
import sys
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from unittest.mock import patch

import benchmark
import evaluate
import generate_report
import merge_runs
from src.evaluators import coding, dataset
from test_report_generation import manifest, score, start, trial


def write_rows(path, rows):
    path.write_text("".join(json.dumps(row) + "\n" for row in rows))


class MergeTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory(dir=Path(__file__).parent)))
        self.runs = self.root / "results/runs"
        for name in ("config.json", "datasets", "prompts", "src", "evaluate.py"):
            (self.root / name).symlink_to(benchmark.ROOT / name)
        self.first = self.make_run("old", ["gemma", "muse_on", "muse_off"])
        self.second = self.make_run("new", ["qwen"])

    def make_run(self, name, engines):
        folder = self.runs / name
        folder.mkdir(parents=True)
        meta = manifest(engines, name)
        config = meta["config"] = json.loads((self.root / "config.json").read_text())
        if name == "old":
            del config["engines"]["qwen"], config["engines"]["gemma_nothink"]
            config["capability_order"].remove("qwen")
        else:
            meta["started_at"] = "2026-12-24T12:00:00+00:00"
        meta["frozen"] = {"sha256": dataset.hashes(self.root)}
        sessions = [start(n) for n in engines]
        meta["models"] = {s["engine"]: s["metadata"] for s in sessions}
        evaluate.write_json(folder / "manifest.json", meta)
        rows = [trial(n, "ja-001", "japanese", answer=f"回答{i}{name}", run_id=name)
                for i, n in enumerate(engines)]
        write_rows(folder / "raw.jsonl", rows)
        write_rows(folder / "sessions.jsonl", sessions)
        write_rows(folder / "scores.jsonl", [score(r, 1, judge={"自然さ": 4}) for r in rows])
        (folder / "judge").mkdir()
        evaluate.write_json(folder / "judge/imported.json", {"old": "旧採点"})
        return folder

    def test_merge_evaluate_report(self):
        initial = trial("gemma", "code-001", "coding", answer="pass", run_id="old")
        repair = trial("gemma", "code-001-repair-1", "coding_repair", answer="return_value = 1", run_id="old")
        other = trial("qwen", "code-001", "coding", answer="x = 2", run_id="new")
        for folder, rows in [(self.first, [initial, repair]), (self.second, [other])]:
            with (folder / "raw.jsonl").open("a") as raw, (folder / "scores.jsonl").open("a") as scores:
                for row in rows:
                    print(json.dumps(row), file=raw)
                    grade = score(row, repairs=int(row == repair), passed=row == repair,
                                  test_pass_rate=int(row == repair), compiled=True, failures="", api_error=False,
                                  time_to_correct_s=40 if row == repair else None)
                    print(json.dumps(grade), file=scores)
            coding.export_code(folder, evaluate.entries(folder))
        coding.approve(self.first, [], all_listed=True)
        os.utime(self.first / "raw.jsonl", (1, 1))
        originals = {p: p.read_bytes() for p in self.runs.rglob("*") if p.is_file()}
        merged = merge_runs.merge(self.root, ["old", "new"])
        self.assertRegex(merged.name, r"^\d{8}-\d{6}-\d{6}-merged$")
        meta = evaluate.manifest(merged)
        first = evaluate.manifest(self.first)
        self.assertEqual(meta["run_id"], merged.name)
        self.assertEqual(meta["merged_from"], ["old", "new"])
        self.assertEqual(meta["phase"], "baseline")
        self.assertEqual(meta["started_at"], first["started_at"])
        self.assertEqual(meta["frozen"], first["frozen"])
        self.assertEqual(meta["config"]["capability_order"], first["config"]["capability_order"])
        self.assertEqual(meta["engines"], ["gemma", "muse_on", "muse_off", "qwen"])
        self.assertEqual(set(meta["models"]), set(meta["engines"]))
        self.assertEqual(meta["config"]["engines"], evaluate.manifest(self.second)["config"]["engines"])
        for name in ("raw.jsonl", "sessions.jsonl"):
            self.assertEqual((merged / name).read_bytes(), originals[self.first / name] + originals[self.second / name])
        self.assertFalse((merged / "judge").exists())
        scores = list(coding.read_rows(merged / "scores.jsonl"))
        self.assertTrue(all(s["judge"] is None for s in scores))
        self.assertIsNone(scores[0]["score"])
        self.assertEqual(next(s["metrics"]["repairs"] for s in scores if s["key"] == repair["key"]), 1)
        self.assertEqual(json.loads((merged / "approved.json").read_text()),
                         json.loads((self.first / "approved.json").read_text()))
        self.assertEqual(len(json.loads((merged / "code_list.json").read_text())), 3)
        self.assertEqual(benchmark.resolve_run(self.root, "latest"), self.second)

        # 承認判定・採点は実物を通し、隔離環境でのコード実行だけを置き換える。
        def execute_code(item, code, folder):
            passed = code == repair["answer"].encode()
            return dict(compiled=True, passed=passed, test_pass_rate=int(passed), failures="", api_error=False)

        with patch.object(evaluate, "ROOT", self.root), redirect_stdout(io.StringIO()), \
                patch.object(coding, "execute", side_effect=execute_code) as execute:
            for command in ("score", "code-export", "judge-export"):
                with patch.object(sys, "argv", ["evaluate.py", "--strict", command, "--run", merged.name]):
                    evaluate.main()
            self.assertEqual(execute.call_count, 2)
        scores = {s["key"]: s for s in coding.read_rows(merged / "scores.jsonl")}
        self.assertTrue(scores[other["key"]]["static_only"])
        self.assertFalse(scores[initial["key"]]["metrics"]["passed"])
        metrics = scores[repair["key"]]["metrics"]
        self.assertEqual((metrics["passed"], metrics["repairs"], metrics["time_to_correct_s"]), (True, 1, 40))
        bundle = json.loads((merged / "judge/bundle.json").read_text())
        self.assertEqual(len(next(g for g in bundle if g["item_id"] == "ja-001")["answers"]), 4)
        self.assertFalse((merged / "judge/imported.json").exists())
        self.assertEqual(originals, {p: p.read_bytes() for p in originals})

        os.utime(merged / "raw.jsonl", (1, 1))
        for requested in (merged.name, None, "new"):
            generate_report.generate(self.root, requested)
            html = (self.root / "reports/benchmark_dashboard.html").read_text()
            data = json.loads(re.search(r'<script id="data" type="application/json">(.*?)</script>', html, re.S)[1])
            current = data["runs"][0]
            self.assertEqual(current["run_id"], requested or merged.name)
            expected = ["qwen"] if requested == "new" else ["gemma", "qwen", "muse_off", "muse_on"]
            self.assertEqual(list(current["names"]), expected)
            self.assertEqual(list(dict.fromkeys(r["engine"] for r in current["table"] if r["engine"] != "DFlash-2")),
                             expected)
            self.assertIn('["qwen","#b0379b"]', html)
            self.assertIn('["gemma_nothink","#257de0"]', html)

    def test_reject(self):
        original = evaluate.manifest(self.second)
        for key, value in (("quick", True), ("engines", ["gemma"]), ("frozen", {"sha256": "別"}),
                           ("phase", "optimize:別"),
                           ("macos", "別"), ("physical_memory_mb", 123),
                           ("config", dict(original["config"], timeout_s=1))):
            with self.subTest(key=key):
                evaluate.write_json(self.second / "manifest.json", dict(original, **{key: value}))
                self.reject("構成" if key == "engines" else key)
        evaluate.write_json(self.second / "manifest.json", original)
        self.reject("見つかりません", "missing")
        (self.second / "raw.jsonl").write_bytes((self.first / "raw.jsonl").read_bytes())
        self.reject("raw のキー")

    def test_retry_and_refreeze(self):
        # 同じ測定内の再試行と、内容が同じ再凍結は統合できる。
        meta = evaluate.manifest(self.second)
        meta["frozen"]["timestamp"] = "2026-12-25T00:00:00+00:00"
        evaluate.write_json(self.second / "manifest.json", meta)
        raw = self.second / "raw.jsonl"
        row = json.loads(raw.read_text())
        write_rows(raw, [dict(row, status="error"), row])
        merged = merge_runs.merge(self.root, ["old", "new"])
        rows = [json.loads(line) for line in (merged / "raw.jsonl").read_text().splitlines()]
        self.assertEqual([r["status"] for r in rows if r["engine"] == "qwen"], ["error", "ok"])

    def test_changed_review(self):
        name = coding.digest(b"pass") + ".py"
        evaluate.write_json(self.first / "approved.json", [name])
        (self.first / "code_review").mkdir()
        (self.first / "code_review" / name).write_bytes(b"changed")
        self.reject("確認用コード")

    def reject(self, message, second="new"):
        before = set((self.root / "results").rglob("*"))
        with self.assertRaisesRegex(ValueError, message):
            merge_runs.merge(self.root, ["old", second])
        self.assertEqual(set((self.root / "results").rglob("*")), before)

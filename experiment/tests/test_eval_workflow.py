import ast
import io
import json
import os
import sys
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
from unittest.mock import patch

import evaluate
from test_eval_wrong import WRONG
from src.evaluators import coding, dataset
from test_eval_items import ANSWERS, ITEMS, row


class Evaluation(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory(dir=Path(__file__).parent)
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.enterContext(patch.object(evaluate, "ROOT", self.root))
        (self.root / "evaluate.py").write_text("# 試験用の採点コード")
        evaluate.write_json(self.root / "config.json", {"scoring": {"a": 1}})
        evaluate.write_json(self.root / "manifest.json", {"quick": True})

    def write_rows(self, name, rows):
        (self.root / name).write_text("".join(json.dumps(r, ensure_ascii=False) + "\n" for r in rows))

    def test_jsonl_unicode_separators(self):
        text = "前半\u2028後半\u2029次段落"
        records = [row(ITEMS["ja-001"], text), row(ITEMS["ja-002"], "別の行")]
        self.write_rows("raw.jsonl", records)
        self.assertEqual(list(coding.read_rows(self.root / "raw.jsonl")), records)
        (self.root / "datasets").mkdir()
        items = [ITEMS["ja-001"] | {"prompt": text}, ITEMS["ja-002"]]
        self.write_rows("datasets/items.jsonl", items)
        with patch.object(dataset, "ROOT", self.root):
            self.assertEqual(dataset.load_items(["japanese"]), items)

    def make_run(self, name, quick, modified):
        folder = self.root / "results/runs" / name
        folder.mkdir(parents=True)
        evaluate.write_json(folder / "manifest.json", {"quick": quick})
        raw = folder / "raw.jsonl"
        raw.write_text(json.dumps(row(ITEMS["reason-001"], "65")) + "\n")
        os.utime(raw, (modified, modified))
        return folder

    def test_latest_and_explicit_run(self):
        runs = self.root / "results/runs"
        self.assertIsNone(evaluate.latest_run(runs))
        self.make_run("quick_old", True, 100)
        quick = self.make_run("quick_new", True, 400)
        self.assertEqual(evaluate.latest_run(runs), quick)
        full = self.make_run("full_new", False, 300)
        self.make_run("full_old", False, 200)
        self.assertEqual(evaluate.latest_run(runs), full)
        with patch.object(sys, "argv", ["evaluate.py", "score", "--run", quick.name, "--strict"]), \
                redirect_stdout(io.StringIO()):
            evaluate.main()
        self.assertTrue((quick / "scoring_hash.json").exists())
        self.assertFalse((full / "scores.jsonl").exists())

    def test_scoring_hash_and_strict(self):
        run = self.make_run("full", False, 100)
        dataset.freeze(self.root)
        frozen = json.loads((self.root / "results/frozen.json").read_text())
        evaluate.write_json(run / "manifest.json", {"quick": False, "frozen": frozen})
        scores, used = run / "scores.jsonl", run / "scoring_hash.json"
        with patch.object(sys, "argv", ["evaluate.py", "score", "--strict"]), \
                redirect_stdout(io.StringIO()):
            evaluate.main()
            self.assertEqual(json.loads(used.read_text())["sha256"], frozen["sha256"])
            original = scores.read_bytes(), used.read_bytes()
            (self.root / "evaluate.py").write_text("# 変更後")
            dataset.freeze(self.root)
            self.assertTrue(dataset.verify_frozen(self.root)[0])
            with self.assertRaisesRegex(SystemExit, "中止"):
                evaluate.main()
            self.assertEqual((scores.read_bytes(), used.read_bytes()), original)
        for command in (["code-approve", "--all-listed"], ["judge-import", "scores.json"]):
            with patch.object(sys, "argv", ["evaluate.py", "--strict", *command]), \
                    self.assertRaisesRegex(SystemExit, "中止"):
                evaluate.main()
        self.assertFalse((run / "approved.json").exists())
        self.assertFalse((run / "judge/imported.json").exists())
        with redirect_stderr(io.StringIO()) as warnings:
            evaluate.score_run(run, evaluate.entries(run))
        self.assertIn("警告", warnings.getvalue())
        actual = json.loads(used.read_text())["sha256"]
        self.assertEqual(actual, dataset.hashes(self.root))
        self.assertNotEqual(actual, frozen["sha256"])

    def test_freeze(self):
        self.assertFalse(dataset.verify_frozen(self.root)[0])
        files = ["evaluate.py", "datasets/x.jsonl", "datasets/docs/x.md", "prompts/x",
                 "src/evaluators/checks.py"]
        for name in files:
            path = self.root / name
            path.parent.mkdir(exist_ok=True, parents=True)
            path.write_text("元")
        config = self.root / "config.json"
        config.write_text('{"scoring":{"a":1}}')
        dataset.freeze(self.root)
        config.write_text('{"other":2,"scoring":{"a":1}}')
        self.assertTrue(dataset.verify_frozen(self.root)[0])
        for name in files:
            path = self.root / name
            path.write_text("変更")
            self.assertFalse(dataset.verify_frozen(self.root)[0])
            path.write_text("元")
        config.write_text('{"scoring":{"a":2}}')
        self.assertFalse(dataset.verify_frozen(self.root)[0])

    def test_blind(self):
        item = ITEMS["ja-001"]
        rows = [row(item, text, "匿名対象" + str(n)) for n, text in enumerate(["同文", "同文", "別"])]
        self.write_rows("raw.jsonl", rows)
        pairs = evaluate.entries(self.root)
        evaluate.judge_export(self.root, pairs)
        bundle = (self.root / "judge/bundle.json").read_text()
        self.assertNotIn("匿名対象", bundle)
        answers = json.loads(bundle)[0]["answers"]
        self.assertEqual(len(answers), 2)
        path = self.root / "input.json"
        scores = {a["id"]: {"自然さ": {"score": 4 if a["answer"] == "同文" else 0,
                                     "reason": "試験"}} for a in answers}
        evaluate.write_json(path, scores)
        evaluate.judge_import(self.root, path, pairs)
        evaluate.score_run(self.root, pairs)
        saved = list(coding.read_rows(self.root / "scores.jsonl"))
        self.assertEqual([s["judge"]["自然さ"]["score"] for s in saved], [4, 4, 0])
        self.assertEqual(set(saved[0]), set("key suite item_id engine checks judge score static_only metrics".split()))
        self.assertEqual(saved[0]["judge"]["自然さ"]["reason"], "試験")
        scores[answers[0]["id"]]["自然さ"]["score"] = 5
        evaluate.write_json(path, scores)
        with self.assertRaises(ValueError):
            evaluate.judge_import(self.root, path, pairs)

    def test_missing_and_retry(self):
        item = ITEMS["reason-001"]
        failure = row(item, "") | {"status": "timeout"}
        self.assertEqual(evaluate.score_item(item, failure, self.root)["score"], 0)
        self.write_rows("raw.jsonl", [failure | {"status": "error"}, row(item, "65")])
        pairs = evaluate.entries(self.root)
        self.assertEqual(len(pairs), 1)
        self.assertEqual(pairs[0][1]["answer"], "65")

    def test_timeout_and_error_scores(self):
        for item in ITEMS.values():
            with self.subTest(item=item["id"]):
                raw = row(item, "") | {"status": "timeout"}
                expected = None if item["suite"] in ("speed", "input_length", "soak") else 0
                self.assertEqual(evaluate.score_item(item, raw, self.root)["score"], expected)
                raw["status"] = "error"
                self.assertIsNone(evaluate.score_item(item, raw, self.root)["score"])

    def test_approval(self):
        item = ITEMS["code-001"]
        text = "\x60\x60\x60python\n" + ANSWERS[item["id"]] + "\n\x60\x60\x60"
        pair = (item, row(item, text))
        name, = coding.export_code(self.root, [pair])
        self.assertRegex(name, r"^[a-f0-9]{64}\.py$")
        judge = {axis: {"score": 4, "reason": "読みやすい"} for axis in item["judge"]["axes"]}
        with patch.object(coding, "execute", side_effect=OSError("隔離不可")) as run:
            pending = evaluate.score_item(*pair, self.root, judge)
            self.assertTrue(pending["static_only"])
            self.assertIsNone(pending["score"])
            self.assertEqual(pending["judge"], judge)
            run.assert_not_called()
            coding.approve(self.root, [name[:-3]])
            static = evaluate.score_item(*pair, self.root, judge)
            self.assertTrue(static["static_only"])
            self.assertIsNone(static["score"])
            self.assertEqual(static["judge"], judge)
            self.assertIn("静的評価のみ", static["metrics"]["reason"])
            run.assert_called_once()
            (self.root / "code_review" / name).write_text("変更")
            with self.assertRaises(ValueError):
                coding.approve(self.root, [], True)
            self.assertTrue(evaluate.score_item(*pair, self.root)["static_only"])
            self.assertTrue(evaluate.score_item(item, row(item, text+"別"), self.root)["static_only"])
            run.assert_called_once()

    def test_repair(self):
        orig = ITEMS["code-002"]
        rows, scores = [], []
        item = orig
        for n in range(3):
            raw = row(item, "誤答" + str(n))
            rows.append(raw)
            scores.append({"key": raw["key"], "metrics": {"passed": False, "failures": f"失敗{n}"}})
            self.write_rows("raw.jsonl", rows)
            self.write_rows("scores.jsonl", scores)
            todo = coding.repair_items(self.root, "fake")
            self.assertFalse(coding.repair_items(self.root, "other"))
            if n < 2:
                item, = todo
                self.assertEqual(item["id"], f"code-002-repair-{n+1}")
                self.assertIn(raw["answer"], item["prompt"])
                self.assertIn(f"失敗{n}", item["prompt"])
            else:
                self.assertFalse(todo)
        scores[0]["metrics"]["passed"] = True
        self.write_rows("scores.jsonl", scores)
        self.assertFalse(coding.repair_items(self.root, "fake"))

    def test_code_fixtures(self):
        for item in dataset.load_items(["coding"]):
            ref = item["reference"]
            self.assertGreaterEqual(len(ref["cases"]), 6)
            source = ANSWERS[item["id"]]
            self.assertNotIn(source, str(dataset.render_messages(item, "12345678")))
            if item["language"] == "py":
                tree = ast.parse(source)
                self.assertIn(ref["function"], [n.name for n in tree.body if isinstance(n, ast.FunctionDef)])
            for args, _ in ref["cases"]:
                self.assertIsInstance(args, list)

    def test_fee_boundaries(self):
        # 問題文の元関数を固定し、データセット内のコードは直接実行しない。
        def fee(prices, member, coupon):
            if member:
                v = max(0, sum(max(0, p)*9//10 for p in prices)-coupon)
                return v + (300 if 0 < v < 2000 else 0)
            v = max(0, sum(max(0, p) for p in prices)-coupon)
            return v + (300 if 0 < v < 2000 else 0)

        differences = set()
        for args, expected in ITEMS["code-010"]["reference"]["cases"]:
            self.assertEqual(fee(*args), expected, args)
            prices, member, coupon = args
            if member:
                net = max(0, sum(max(0, p) for p in prices)*9//10-coupon)
                wrong = net + (300 if 0 < net < 2000 else 0)
                if wrong != expected:
                    differences.add((expected, wrong))
        self.assertTrue({(480, 481), (0, 301), (2299, 2000), (2000, 2001)} <= differences)

    def test_hidden_test_output_with_unicode_separator(self):
        text = "一\u2028二"
        item = {"language": "ts", "reference": {"function": "sample", "cases": [([text], text)]}}
        output = json.dumps({"value": text}, ensure_ascii=False) + "\n"
        with patch.object(coding, "isolated", side_effect=[(0, ""), (0, output)]), \
                patch.object(coding, "compiler_path", return_value=self.root / "bin/tsc"), \
                patch.object(coding.shutil, "which", return_value=str(self.root / "node")):
            self.assertTrue(coding.execute(item, b"", self.root)["passed"])

    def test_time_to_correct(self):
        item = ITEMS["code-001"]
        repair = {**item, "id": "code-001-repair-1", "suite": "coding_repair"}
        rows = [row(item, "前回") | {"client": {"total_s": 3}},
                row(repair, "修正後") | {"client": {"total_s": 4}}]
        self.write_rows("raw.jsonl", rows)
        results = [{"passed": False, "test_pass_rate": .5, "failures": "不一致"},
                   {"passed": True, "test_pass_rate": 1, "failures": ""}]
        with patch.object(coding, "code_metrics", side_effect=results):
            evaluate.score_run(self.root, evaluate.entries(self.root))
        first, last = coding.read_rows(self.root / "scores.jsonl")
        self.assertIsNone(first["metrics"]["time_to_correct_s"])
        self.assertEqual(last["metrics"]["time_to_correct_s"], 7)
        self.assertEqual(last["metrics"]["repairs"], 1)

    def test_sandbox_all_code(self):
        # 隔離不可でもskipしない。模範解答と誤答を同じ承認経路で照合する。
        pairs = []
        for item in dataset.load_items(["coding"]):
            wrong = WRONG[item["id"]]
            pairs.extend([(item, row(item, ANSWERS[item["id"]])), (item, row(item, wrong, "wrong"))])
        coding.export_code(self.root, pairs)
        coding.approve(self.root, [], True)
        for item, raw in pairs:
            with self.subTest(item=item["id"], kind=raw["engine"]):
                score = evaluate.score_item(item, raw, self.root)
                self.assertFalse(score["static_only"], score["metrics"])
                if raw["engine"] == "fake":
                    self.assertEqual(score["score"], 1, score)
                    self.assertTrue(score["metrics"]["compiled"])
                    self.assertTrue(score["metrics"]["passed"])
                else:
                    self.assertLess(score["score"], 1, score)
                    self.assertFalse(score["metrics"]["passed"])

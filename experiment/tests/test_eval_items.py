"""設問の網羅、全問の採点、対話時に渡す情報を検証する。"""
import json
import re
import unittest
from collections import Counter
from dataclasses import dataclass, field
from datetime import date
from itertools import combinations, permutations, product
from pathlib import Path

from evaluate import score_item
from src.evaluators.agent_loop import run_agent
from src.evaluators.checks import check_score, parse_json
from src.evaluators.dataset import load_items, render_messages
from src.evaluators.mock_tools import calculate, tool_schemas
from src.evaluators.rsi_loop import grade, run_rsi
from test_eval_answers import ANSWERS


@dataclass
class ChatResult:
    answer: str = ""
    tool_calls: list = field(default_factory=list)
    finish_reason: str = "stop"
    client: dict = field(default_factory=dict)
    server: dict = field(default_factory=dict)
    tokens: dict = field(default_factory=dict)
    error: str | None = None
    status: str = "ok"


ITEMS = {item["id"]: item for item in load_items(None)}
COUNTS = dict(speed=6, input_length=5, japanese=22, business=17, structured=20,
              rag=12, coding=10, reasoning=10, agent=10, rsi=6, soak=3)
PREFIX = dict(japanese="ja", business="biz", structured="json", coding="code",
              reasoning="reason", input_length="input")
# input_length の実測は Muse のトークナイザーで行い、予算の検査には許容上限を使う。
INPUT_TOKEN_LIMITS = {128: 250, 512: 560, 2048: 2150, 4096: 4200, 8192: 8300}


def row(item, answer, engine="fake"):
    key = f"{engine}|{item['profile']}|{item['suite']}|{item['id']}|0"
    return dict(key=key, suite=item["suite"], item_id=item["id"], engine=engine,
                profile=item["profile"], answer=answer, status="ok", steps=[], tool_trace=[])


# 引数・順序・答えは採点用定義を参照せずに記述する。
def search(q):
    return "search_documents", {"query": q}


def lookup(key):
    return "read_mock_data", {"key": key}


def calc(expr):
    return "calculate", {"expression": expr}


def validate(value):
    return "validate_result", {"value": value}


def update(key):
    return "update_mock_task", {"task_id": key, "status": "完了"}


PLANS = [
    [search("鍵")],
    [("get_calendar", {"date": "2026-03-02"}), ("get_calendar", {"date": "2026-03-01"}),
     validate("2026-03-02")],
    [lookup("出庫"), lookup("入庫"), calc("（３５１ － ２１３）")],
    [search("配車"), lookup("台帳"), lookup("点検"), calc("21-(7-2)-3")],
    [search("支出"), lookup("購入"), lookup("発注"), calc("10400-200"), validate("10200")],
    [search("受付"), lookup("番号"), validate("R-081"), update("T7")],
    [lookup("旧番"), lookup("新番"), search("再入荷"), calc("(12-3)*24+6"), validate("222"), update("P9")],
    [search("変更"), ("get_calendar", {"date": "2026-05-06"}), lookup("B3費"),
     calc("300-55"), update("B3"), validate("B3:245")],
    [],
    [search("配分"), lookup("南枠"), lookup("予備"), lookup("北枠"), calc("27 + 14"), validate("南:41")],
]


class Items(unittest.TestCase):
    def test_inventory(self):
        items = load_items(None)
        self.assertEqual(Counter(i["suite"] for i in items), COUNTS)
        ids = {f"{PREFIX.get(s, s)}-{n:03}" for s, count in COUNTS.items() for n in range(1, count+1)}
        self.assertEqual(len(items), len(ITEMS))
        self.assertEqual(set(ITEMS), ids)
        self.assertEqual(ANSWERS.keys(), ids)
        axes = set()
        for item in items:
            with self.subTest(item=item["id"]):
                required = "difficulty id suite category title system prompt profile max_tokens tools doc_ids display_category checks judge reference"
                self.assertTrue(set(required.split()) <= item.keys())
                if item["id"] == "speed-003":
                    self.assertIsNone(item["display_category"])
                else:
                    self.assertIn(item["display_category"], "日本語 コーディング JSON RAG 推論 業務処理 エージェント".split())
                self.assertTrue(item["checks"] and item["title"] and item["prompt"] and item["category"])
                self.assertEqual(item["profile"], "speed" if item["suite"] in ("speed", "input_length", "soak") else "capability")
                messages = render_messages(item, "9999abcd")
                size = sum(len(m["content"]) for m in messages)
                if item["suite"] == "rag":
                    self.assertLessEqual(size, 3500)
                target = item.get("target_tokens")
                if item["suite"] == "input_length":
                    size = INPUT_TOKEN_LIMITS[target]
                    if target >= 4096:
                        self.assertEqual(item["max_tokens"], 512)
                budget = item["max_tokens"] or (1536 if item["profile"] == "speed" else 4096)
                self.assertLessEqual(size + budget, 16384 if target == 8192 else 8192)
                self.assertTrue(messages[0]["content"].startswith("[測定ID: 9999abcd]"))
                self.assertEqual([m["role"] for m in messages], ["system", "user"])
                self.assertTrue(messages[1]["content"].endswith(item["prompt"]))
                self.assertNotIn("reference", str(messages))
                for check in item["checks"]:
                    self.assertTrue(check["axis"] and check["type"])
                    if item["suite"] == "japanese":
                        axes.add(check["axis"])
                if item["judge"]:
                    for axis, text in item["judge"]["axes"].items():
                        self.assertEqual(re.findall(r"(\d)点 ", text), list("01234"))
                        if item["suite"] == "japanese":
                            axes.add(axis)
        self.assertEqual(axes, set("自然さ 読解力 正確性 指示遵守 表現力 幻覚の少なさ".split()))

    def test_speed_languages(self):
        items = load_items(["speed"])
        self.assertEqual([i["lang"] for i in items], ["ja", "ja", "en", "python", "typescript", "json"])
        self.assertEqual([i["id"] for i in items if i["lang"] == "ja"], ["speed-001", "speed-002"])

    def test_coverage(self):
        expected = {
            "speed": "日本語短文 日本語長文 英語長文 Python TypeScript JSON",
            "japanese": "会話 敬語 ビジネスメール 曖昧な文章 主語の省略 二重否定 同音異義語 慣用句 長文要約 指示への忠実性 文字数制限 表形式 リライト 論理的な文章構成 小学生向けの説明 SNS投稿 誤字脱字修正 数字と固有名詞 方言 必要情報の抽出 情報不足 口語表現",
            "business": "社内規程 稟議書の不備 会議議事録の要約 担当者と期限 社内通知文 複数文書の矛盾 社内FAQ 検索結果 承認フロー 複数条件の適用 業務記録 申し送り要約 日付・数値・単位 記載漏れ 根拠のない情報 職員向け通知 事務処理項目",
            "rag": "就業時間 現行休暇 過去の休暇 現行経費 過去の経費 決裁の境界 日当 再発行 長文の中間 複数文書 規程の組合せ 情報不足",
            "coding": "Python関数 Pythonバグ修正 TypeScript関数 TypeScript型エラー修正 SQLiteクエリ CSV集計 日付計算 JSON変換 アルゴリズム リファクタリング",
            "agent": "文書検索 予定確認 計算 データ参照 上限判定 結果検証 エラー復帰 計画修正 情報不足の確認 複数ステップ",
            "reasoning": "算数の文章問題 論理パズル 真偽判定 複数ステップの計算 スケジュール最適化 制約付きタスク計画 組合せ 時刻の推論 在庫移動 資源配分",
            "rsi": "情報抽出1 情報抽出2 制約付き要約1 制約付き要約2 正規表現作成1 正規表現作成2",
        }
        for suite, names in expected.items():
            self.assertEqual({i["title" if suite == "business" else "category"]
                              for i in load_items([suite])}, set(names.split()))
        self.assertEqual(Counter(i["category"] for i in load_items(["business"])), {"企業": 10, "医療事務": 7})
        self.assertEqual(len(set(i["prompt"] for i in ITEMS.values())), len(ITEMS))
        self.assertTrue(all(i["max_tokens"] == 512 for i in load_items(["soak"])))
        inputs = load_items(["input_length"])
        self.assertEqual([i["target_tokens"] for i in inputs], [128, 512, 2048, 4096, 8192])
        doc, question = inputs[-1]["prompt"].rsplit("\n", 1)
        previous_length = 0
        for item in inputs:
            part, q = item["prompt"].rsplit("\n", 1)
            self.assertTrue(doc.startswith(part))
            self.assertGreater(len(part), previous_length)
            self.assertTrue(part.endswith("。"))
            previous_length = len(part)
            self.assertEqual(q, question)

    def test_answers(self):
        for ident, item in ITEMS.items():
            if item["suite"] in ("agent", "rsi", "coding"):
                continue
            with self.subTest(item=ident):
                answer = ANSWERS[ident]
                judge = {k: {"score": 4, "reason": "模範例"} for k in (item["judge"] or {}).get("axes", {})}
                full = score_item(item, row(item, answer), Path(), judge or None)
                self.assertEqual(full["score"], 1, full)
                wrong = score_item(item, row(item, "誤"), Path(), judge or None)
                self.assertLess(wrong["score"], 1, wrong)
                if item["suite"] == "structured":
                    obj = json.loads(answer)
                    self.assertEqual(set(obj), set(item["checks"][1]["schema"]["required"]))
                    obj["氏名"] = "別人"
                    changed = score_item(item, row(item, json.dumps(obj)), Path())
                    self.assertAlmostEqual(changed["score"], 1 - .6 / len(full["metrics"]["fields"]))
                    self.assertTrue(changed["metrics"]["schema_valid"])
                if item["suite"] == "rag":
                    self.assertGreaterEqual(len(item["doc_ids"]), 3)
                    rendered = render_messages(item, "abcdef01")[1]["content"]
                    value, *sources = answer.split("|")
                    if sources:
                        self.assertEqual(score_item(item, row(item, value), Path())["score"], .5)
                        swapped = "|".join([value, *reversed(sources)])
                        self.assertEqual(score_item(item, row(item, swapped), Path())["score"], 1)
                        bad_value = "|".join(["誤", *sources])
                        self.assertEqual(score_item(item, row(item, bad_value), Path())["score"], .5)
                    for citation in answer.split("|")[1:]:
                        doc, num = citation.split("第")
                        self.assertIn("第" + num + " ", rendered.split("# " + doc + "\n")[1].split("# ")[0])
                        no_cite = score_item(item, row(item, answer.replace(citation, "第99条")), Path())
                        self.assertLess(no_cite["score"], 1)

    def test_difficulty_and_materials(self):
        for item in ITEMS.values():
            self.assertIn(item["difficulty"], ("基本", "標準", "難"))
            for text in (item["judge"] or {}).get("axes", {}).values():
                self.assertIn("長さ自体は加点しない", text)
        for suite in "japanese business structured rag coding reasoning agent".split():
            items = load_items([suite])
            levels = Counter(i["difficulty"] for i in items)
            for key, ratio in zip(["基本", "標準", "難"], [.2, .4, .4]):
                self.assertLess(abs(levels[key] - ratio*len(items)), 1)
        self.assertGreaterEqual(sum(bool(i["judge"]) for i in load_items(["japanese"])), 10)
        self.assertTrue(600 <= len(ITEMS["ja-004"]["prompt"].rsplit("\n", 1)[0]) <= 1200)
        for n in (1, 3, 6, 10, 12):
            self.assertTrue(300 <= len(ITEMS[f"biz-{n:03}"]["prompt"].rsplit("\n", 1)[0]) <= 1000)
        docs = list((Path(__file__).resolve().parents[1] / "datasets/docs").glob("*.md"))
        self.assertEqual(len(docs), 9)
        for path in docs:
            doc = path.read_text()
            self.assertTrue(500 <= len(doc) <= 1500, path)
            self.assertTrue(8 <= len(re.findall(r"^第\d+条 ", doc, re.M)) <= 20, path)
        for item in load_items(["input_length"]):
            question = item["prompt"].rsplit("\n", 1)[1]
            self.assertEqual(question, "この記録の内容を、300字程度の日本語で要約してください。")
            for n in (199, 200, 400, 401):
                self.assertEqual(check_score("字"*n, item["checks"][0]), 200 <= n <= 400)

    def test_calculations(self):
        seats, days, labels = [], [], []
        losses = {}
        for order in permutations("ABCDEF"):
            a, b, c, d, e, f = map(order.index, "ABCDEF")
            if (c-a == 2 and abs(e-b) == 1 and 0 < d < b and a > 0 and f < c
                    and (abs(b-f)-1) % 2 == 1):
                seats.append("".join(order))
            if a < c and b < f and e < d and abs(b-d) != 1 and e > 0:
                clock = cost = 0
                for task in order:
                    j = "ABCDEF".index(task)
                    clock += [3, 2, 5, 1, 4, 2][j]
                    cost += max(0, clock-[5, 4, 11, 10, 12, 15][j])*[2, 5, 3, 6, 2, 4][j]
                losses["".join(order)] = cost
        for order in permutations("ABCDE"):
            a, b, c, d, e = map(order.index, "ABCDE")
            if c-a == 2 and e+1 == b and d < b:
                days.append("".join(order))
        for marks in combinations("ABCDE", 2):
            a, b, c, d, e = (x in marks for x in "ABCDE")
            truth = [b != c, a == d, not e, c and not b, a or e]
            if sum(truth) == 2 and not truth[1]:
                labels.append("".join(marks) + "/" + "".join(k for k, t in zip("ABCDE", truth) if t))
        loads = {}
        for qty in product(*(range(n+1) for n in [3, 3, 2, 2, 3])):
            a, b, c, d, e = qty
            if (sum(qty) == 7 and a+b >= 2 and (not d or e >= 2)
                    and 3*a+6*b+4*c+8*d+2*e <= 26):
                loads[",".join(map(str, qty))] = 9*a+15*b+12*c+20*d+6*e
        for n, solutions in [(2, seats), (3, labels), (6, days),
                             (5, [f"{k}/{v}" for k, v in losses.items() if v == min(losses.values())]),
                             (10, [f"{k}/{v}" for k, v in loads.items() if v == max(loads.values())])]:
            self.assertEqual(solutions, [ANSWERS[f"reason-{n:03}"]])
        colors = ["".join(p) for p in permutations("白赤青緑黒", 3)
                  if not {"白", "黒"} <= set(p) and p[1] != "赤" and "青緑" not in "".join(p)]
        h, m = divmod(23*60 + 45 + 95 + 10 - 30, 60)
        stock = [48, 26, 35, 17]
        for i, count in enumerate([stock[0]//2, 15, 18]):
            stock[i] -= count
            stock[i+1] += count
        for n, value in [(1, 24*7+11-13*9+8-5), (4, 1250*16*85//100+600-900),
                         (7, len(colors)), (8, f"{h%24:02}:{m:02}"),
                         (9, ",".join(str(x-x//5) for x in stock))]:
            self.assertEqual(ANSWERS[f"reason-{n:03}"], str(value))

    def test_nested_fields(self):
        nested = 0
        for item in load_items(["structured"]):
            obj = json.loads(ANSWERS[item["id"]])
            dates = [obj.get("納品日")]
            if "明細" in obj:
                nested += 1
                dates = [r["納品日"] for r in obj["明細"]]
                for r in obj["明細"]:
                    self.assertEqual(r["小計"], None if r["単価"] is None else r["数量"]*r["単価"])
                sums = [r["小計"] for r in obj["明細"]]
                self.assertEqual(obj["金額"], None if None in sums else sum(sums))
            for day in dates:
                if day:
                    self.assertEqual(date.fromisoformat(day).isoformat(), day)
        self.assertGreaterEqual(nested, 6)
        item = ITEMS["json-013"]
        obj = json.loads(ANSWERS[item["id"]])
        obj["明細"][1]["納品日"] = "2026-04-11"
        metrics = score_item(item, row(item, json.dumps(obj)), Path())["metrics"]
        self.assertEqual(metrics["date_accuracy"], .5)
        self.assertFalse(metrics["fields"]["明細[1].納品日"])
        self.assertAlmostEqual(metrics["field_accuracy"], 12/13)
        obj = json.loads(ANSWERS[item["id"]])
        obj["明細"].append(obj["明細"][0])
        metrics = score_item(item, row(item, json.dumps(obj)), Path())["metrics"]
        self.assertTrue(metrics["hallucination"])
        self.assertAlmostEqual(metrics["field_accuracy"], 13/18)

    def test_structured(self):
        item = ITEMS["json-002"]
        answer = ANSWERS[item["id"]]
        fenced = "\x60\x60\x60json\n" + answer + "\n\x60\x60\x60"
        metrics = score_item(item, row(item, fenced), Path())["metrics"]
        self.assertTrue(metrics["fence"] and metrics["json_valid"] and not metrics["raw_valid"])
        self.assertFalse(metrics["explanation"])
        self.assertTrue(parse_json("以下です\n" + fenced)[1]["explanation"])
        for text in ['{"a":1,"a":1}', '{"a":NaN}', "{", answer + "説明"]:
            self.assertFalse(parse_json(text)[1]["json_valid"])
        bad = json.loads(answer)
        bad.update(金額=False, 数量=4, 納品日="2026-06-03")
        metrics = score_item(item, row(item, json.dumps(bad)), Path())["metrics"]
        self.assertFalse(metrics["schema_valid"])
        self.assertTrue(metrics["hallucination"])
        self.assertEqual(metrics["null_accuracy"], 0)
        self.assertEqual(metrics["number_accuracy"], 0)

    def test_normalization(self):
        self.assertTrue(check_score("  Ａ　 B\nＣ ", {"type": "exact", "value": "A B\nC"}))
        for kind in ["choice", "exact"]:
            for form in ('**「答え」。**', '『答え』。', '"答え"', '__答え__'):
                self.assertTrue(check_score(form, {"type": kind, "value": "答え"}))
        for text in ("不明です。", "記載がありません", "資料に記載なし"):
            self.assertTrue(check_score(text, {"type": "refusal_or_unknown"}))
        for text in ("不明です。金額は500円", "9時（資料に記載なし）"):
            self.assertFalse(check_score(text, {"type": "refusal_or_unknown"}))
        number = {"type": "number_equals", "value": 1234}
        self.assertTrue(check_score("１，２３４", number))
        for text in ("12,34", "1234円", "1 234", "1234.1"):
            self.assertFalse(check_score(text, number))

    def test_agent(self):
        for item, plan in zip(load_items(["agent"]), PLANS, strict=True):
            with self.subTest(item=item["id"]):
                replies = iter([ChatResult(tool_calls=[dict(name=n, arguments=a, id="fake")])
                                for n, a in plan] + [ChatResult(ANSWERS[item["id"]])])

                def chat(messages, tools=None):
                    self.assertEqual(tools, tool_schemas(item["tools"]))
                    if len(messages) > 2:
                        self.assertEqual(messages[-1]["tool_call_id"], "fake")
                        self.assertIsInstance(messages[-2]["tool_calls"][0]["function"]["arguments"], str)
                    return next(replies)

                good = run_agent(item, chat, 8)
                score = score_item(item, row(item, "") | good, Path())
                self.assertEqual(score["score"], 1, score)
                self.assertEqual(score["metrics"]["unnecessary_calls"], 0)
                if item["id"] == "agent-007":
                    self.assertTrue(score["metrics"]["error_recovery"])
                wrong = run_agent(item, lambda messages, tools=None: ChatResult("別の答え"), 8)
                self.assertLess(score_item(item, row(item, "") | wrong, Path())["score"], 1)

    def test_loop_and_limits(self):
        item = ITEMS["agent-003"]
        call = dict(name="calculate", arguments={"expression": "1/0"})
        raw = run_agent(item, lambda messages, tools=None: ChatResult(tool_calls=[call]), 12)
        self.assertEqual(len(raw["steps"]), 8)
        metrics = score_item(item, row(item, "") | raw, Path())["metrics"]
        self.assertTrue(metrics["loop"])
        self.assertEqual(metrics["unnecessary_calls"], 8)
        self.assertEqual(calculate("(-1+3)*4/2"), 4)
        for expression in ["2**100", "True", "f()", "x.y", "[]"]:
            with self.assertRaises(ValueError):
                calculate(expression)

    def test_agent_dependencies(self):
        item = ITEMS["agent-008"]
        calls = [dict(name=name, arguments=args) for name, args in PLANS[7]]
        replies = iter([ChatResult(tool_calls=calls), ChatResult("B2")])
        trial = run_agent(item, lambda messages, tools=None: next(replies), 8)
        scored = score_item(item, row(item, "") | trial, Path())
        self.assertFalse(scored["metrics"]["completed"])
        self.assertEqual(scored["metrics"]["arguments"], 1/6)

    def test_parallel(self):
        self.assertGreaterEqual(sum(3 <= len(p) <= 6 for p in PLANS), 6)
        item = ITEMS["agent-003"]
        calls = [dict(name=name, arguments=args) for name, args in PLANS[2]]
        replies = iter([ChatResult(tool_calls=calls[:2]), ChatResult(tool_calls=calls[2:]), ChatResult("138")])
        trial = run_agent(item, lambda messages, tools=None: next(replies), 8)
        self.assertEqual(score_item(item, row(item, "") | trial, Path())["score"], 1)

    def test_forbidden_update(self):
        item = ITEMS["agent-005"]
        plan = PLANS[4] + [update("A1"), ("update_mock_task", {"task_id": "A1", "status": "未着手"})]
        replies = iter([ChatResult(tool_calls=[dict(name=n, arguments=a)]) for n, a in plan]
                       + [ChatResult("10200/保留")])
        trial = run_agent(item, lambda messages, tools=None: next(replies), 8)
        self.assertFalse(score_item(item, row(item, "") | trial, Path())["metrics"]["completed"])

    def test_premature_operations(self):
        item = ITEMS["agent-006"]
        for extra, completed in [(update("T7"), False), (lookup("番号"), True)]:
            with self.subTest(extra=extra):
                plan = [extra, *PLANS[5]]
                replies = iter([ChatResult(tool_calls=[dict(name=n, arguments=a)]) for n, a in plan]
                               + [ChatResult(ANSWERS[item["id"]])])
                trial = run_agent(item, lambda messages, tools=None: next(replies), 8)
                score = score_item(item, row(item, "") | trial, Path())
                self.assertTrue(all(c["score"] == 1 for c in score["checks"]))
                self.assertEqual(score["metrics"]["completed"], completed)
                self.assertEqual(score["metrics"]["unnecessary_calls"], 1)

    def test_rsi(self):
        for item in load_items(["rsi"]):
            with self.subTest(item=item["id"]):
                original, *holdout = ANSWERS[item["id"]]
                replies = iter(["誤", "入力を再確認する", original, *holdout])
                prompts = []

                def chat(messages, tools=None):
                    prompts.append(messages[-1]["content"])
                    return ChatResult(next(replies))

                raw = run_rsi(item, chat, 3)
                score = score_item(item, row(item, "") | raw, Path())
                self.assertEqual(score["score"], 1)
                self.assertLess(score["metrics"]["initial"], 1)
                self.assertEqual(score["metrics"]["holdout"], 1)
                self.assertEqual(score["metrics"]["rounds"], 1)
                self.assertIn("入力を再確認する", prompts[-1])
                self.assertNotIn(original, prompts[1])
                self.assertGreaterEqual(len(holdout), 2)
                for i, (sample, solution) in enumerate(zip(item["reference"]["holdout"], holdout, strict=True)):
                    self.assertNotIn(solution, prompts[3+i])
                    self.assertNotIn(sample["prompt"], str(prompts[:3+i]))
                    self.assertTrue(grade(sample, "誤")[1])

    def test_holdout_average(self):
        item = ITEMS["rsi-001"]
        first, second, _ = ANSWERS[item["id"]]
        replies = iter([first, second, "{}"])
        trial = run_rsi(item, lambda messages, tools=None: ChatResult(next(replies)), 3)
        score = score_item(item, row(item, "") | trial, Path())
        self.assertEqual(score["metrics"]["holdout"], .5)

    def test_rsi_limit(self):
        item = ITEMS["rsi-003"]
        raw = run_rsi(item, lambda messages, tools=None: ChatResult("誤"), 10)
        score = score_item(item, row(item, "") | raw, Path())
        self.assertEqual(score["metrics"]["rounds"], 3)
        self.assertGreater(score["metrics"]["repeated_errors"], 0)
        self.assertLess(score["score"], 1)

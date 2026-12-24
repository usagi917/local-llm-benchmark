"""反復改善への適性。採点用データを会話に混ぜず、未使用例は独立した会話で試す。"""
import json
import subprocess
import sys
import time
from statistics import mean

from .checks import check_score, fields, parse_json, plain, result
from .dataset import render_messages

_REGEX = """
import json, re, sys
pattern, samples = json.load(sys.stdin)
rx = re.compile(pattern)
print(json.dumps([bool(rx.fullmatch(s)) for s in samples]))
"""


def regex_test(pattern, check):
    samples = check["positive"] + check["negative"]
    try:
        run = subprocess.run([sys.executable, "-I", "-B", "-c", _REGEX],
                             input=json.dumps([pattern.strip(), samples]), text=True, timeout=1,
                             stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)
        if run.returncode:
            return 0, ["正規表現の構文"]
        errors = [f"判定の誤り（{check['locations'][i]}、例{i+1}）" for i, ok in enumerate(json.loads(run.stdout))
                  if ok != (i < len(check["positive"]))]
        return 1 - len(errors) / len(samples), errors
    except subprocess.TimeoutExpired:
        return 0, ["正規表現の時間超過"]


def grade(task, answer):
    checks, errors = [], []
    for check in task["checks"]:
        kind = check["type"]
        if kind == "regex_cases":
            score, problems = regex_test(answer, check)
        elif kind == "json_fields":
            values = fields(parse_json(answer)[0], check["value"])
            score = mean(values.values())
            problems = [f"抽出誤り（{k}欄）" for k, ok in values.items() if not ok]
        elif kind == "exact":
            separator = "\n" if "\n" in check["value"] else "、"
            actual = plain(answer).split(separator)
            expected = plain(check["value"]).split(separator)
            score = actual == expected
            problems = [f"要約の内容または語順（{i+1}件目）"
                        for i, text in enumerate(expected) if i >= len(actual) or actual[i] != text]
            if len(actual) != len(expected):
                problems.append("要約の件数または区切り")
        else:
            score = check_score(answer, check)
            problems = [] if score else [{"json_schema": "JSONの形式", "char_count": "要約の文字数"}[kind]]
        checks.append(result(check, score, "、".join(problems)))
        errors.extend(problems)
    return checks, errors


def run_rsi(item, chat, max_rounds) -> dict:
    start = time.perf_counter()
    steps = []
    nonce = item.get("nonce", "")
    instruction = ""
    answer = ""
    status = "ok"

    def ask(task, phase, extra=""):
        nonlocal status
        messages = render_messages({**item, "prompt": task["prompt"]}, nonce)
        if extra:
            messages[-1]["content"] += "\n" + extra
        response = chat(messages)
        status = response.status
        text = response.answer or ""
        step = {"phase": phase, "answer": text, "status": status, "elapsed_s": time.perf_counter() - start}
        if phase != "proposal" and status == "ok":
            checks, errors = grade(task, text)
            step.update(errors=errors, score=mean(c["score"] for c in checks), checks=checks)
        steps.append(step)
        return text

    answer = ask(item, "initial")
    for _ in range(min(3, max_rounds)):
        if status != "ok" or not steps[-1]["errors"]:
            break
        feedback = "、".join(steps[-1]["errors"])
        instruction = ask(item, "proposal", f"前回の回答：{answer}\n誤り：{feedback}\n"
                          f"前回の追加指示：{instruction}\n改善案を別の入力にも使える追加指示として書いてください。回答自体は不要です。")
        if status != "ok":
            break
        answer = ask(item, "revised", "追加指示：" + instruction)
    for task in item["reference"]["holdout"]:
        if status != "ok":
            break
        ask(task, "holdout", "追加指示：" + instruction if instruction else "")
    return {"answer": answer, "tool_trace": [], "steps": steps, "status": status}


def rsi_scores(item, row):
    attempts = [s for s in row["steps"] if s["phase"] in ("initial", "revised")]
    # 再集計時も回答から採点し直す。
    scores, errors, checks = [], [], []
    for step in attempts:
        checks, problems = grade(item, step["answer"])
        scores.append(mean(c["score"] for c in checks))
        errors.append(set(problems))
    hold = []
    samples = [s for s in row["steps"] if s["phase"] == "holdout"]
    for task, step in zip(item["reference"]["holdout"], samples, strict=True):
        judged, _ = grade(task, step["answer"])
        hold.append(mean(c["score"] for c in judged))
    changes = list(zip(errors, errors[1:]))
    improvement = next((step["elapsed_s"] for step, score in zip(attempts, scores)
                        if score > scores[0]), None)
    return checks, {"initial": scores[0], "final": scores[-1], "gain": scores[-1] - scores[0],
                    "holdout": mean(hold), "rounds": len(changes),
                    "time_to_improve_s": improvement,
                    "repeated_errors": sum(len(a & b) for a, b in changes),
                    "new_error_rate": mean(bool(b - a) for a, b in changes) if changes else None}

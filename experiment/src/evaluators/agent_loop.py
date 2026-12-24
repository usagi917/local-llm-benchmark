"""各試行でタスク状態を初期化し、標準形式でツール結果を往復する。"""
import json
import time
from collections import Counter

from .checks import check_score, result
from .dataset import render_messages
from .mock_tools import calculate, invoke, tool_schemas


def run_agent(item, chat, max_steps) -> dict:
    messages = render_messages(item, item.get("nonce", ""))
    tools = tool_schemas(item["tools"])
    data = item["reference"]["data"]
    tasks = {k: v for k, v in data.items() if v == "未着手"}
    trace, steps = [], []
    start = time.perf_counter()
    answer, status = "", "ok"
    for n in range(min(max_steps, 8)):
        response = chat(messages, tools=tools)
        status = response.status
        step = {"step": n + 1, "status": status, "elapsed_s": time.perf_counter() - start,
                "tasks": tasks.copy(), "limit": False}
        steps.append(step)
        if status != "ok" or not response.tool_calls:
            answer = response.answer or ""
            break
        calls = []
        messages.append({"role": "assistant", "content": response.answer or "", "tool_calls": calls})
        for i, call in enumerate(response.tool_calls):
            name, args = call["name"], call["arguments"]
            ident = call.get("id") or f"call_{n}_{i}"
            calls.append({"id": ident, "type": "function", "function": {
                "name": name, "arguments": json.dumps(args, ensure_ascii=False)}})
            output = invoke(name, args, data, tasks) if name in item["tools"] else {"error": "対象外"}
            trace.append({"step": n + 1, "name": name, "arguments": args, "result": output})
            messages.append({"role": "tool", "tool_call_id": ident, "name": name,
                             "content": json.dumps(output, ensure_ascii=False)})
        step["tasks"] = tasks.copy()
    else:
        if steps:
            steps[-1]["limit"] = True
    return {"answer": answer, "status": status, "steps": steps, "tool_trace": trace}


def same_args(call, expected):
    args = call["arguments"]
    if call["name"] != "calculate":
        return args == expected
    if not isinstance(args, dict) or set(args) != {"expression"} or not isinstance(args["expression"], str):
        return False
    try:
        return calculate(args["expression"]) == calculate(expected["expression"])
    except (ValueError, ArithmeticError, SyntaxError):
        return False


def agent_scores(item, row):
    trace = row["tool_trace"]
    expected = item["reference"]["calls"]
    end = row["steps"][-1] if row["steps"] else {}
    # 名前の選択と、前提となる結果を受け取った上での引数一致を別々に数える。
    selected = sum((Counter(c["name"] for c in trace) & Counter(c["name"] for c in expected)).values())
    counts = Counter()
    done = {}
    invalid_update = False
    for n, call in enumerate(trace):
        step = call.get("step", n + 1)
        counts[json.dumps([call["name"], call["arguments"]], sort_keys=True)] += 1
        for i, target in enumerate(expected):
            if i in done or call["name"] != target["name"]:
                continue
            if (all(j in done and done[j] < step for j in target["after"])
                    and same_args(call, target["arguments"])):
                done[i] = step
                break
        else:
            # 先行条件の未達や対象外の更新は、後から正しい操作をしても取り消せない。
            if call["name"] == "update_mock_task":
                invalid_update = True
    matched = len(done)
    checks = []
    for c in item["checks"]:
        score = (end.get("tasks", {}) == c["value"] if c["type"] == "task_state"
                 else check_score(row["answer"], c))
        checks.append(result(c, score))
    complete = (not invalid_update and matched == len(expected) and (bool(expected) or not trace)
                and all(c["score"] for c in checks))
    size = max(len(trace), len(expected))
    errors = [i for i, call in enumerate(trace) if "error" in call["result"]]
    metrics = {"completed": complete, "tool_selection": selected / size if size else 1,
               "arguments": matched / size if size else 1, "unnecessary_calls": len(trace) - matched,
               "error_recovery": (complete and errors[-1] < len(trace)-1) if errors else None,
               "loop": bool(end.get("limit") or max(counts.values(), default=0) >= 3),
               "total_s": end.get("elapsed_s")}
    return checks, metrics

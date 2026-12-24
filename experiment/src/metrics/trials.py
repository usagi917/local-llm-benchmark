import hashlib
import time
from dataclasses import dataclass
from datetime import datetime, timezone

from src.engines.base import ChatResult
from src.monitoring.environment import power
from src.monitoring.sample import Sampler


def now():
    return datetime.now(timezone.utc).isoformat()


@dataclass
class Trial:
    engine: str
    profile: str
    suite: str
    item: dict
    rep: int

    @property
    def key(self):
        return f"{self.engine}|{self.profile}|{self.suite}|{self.item['id']}|{self.rep}"

    def nonce(self, run_id):
        value = f"{run_id}|{self.suite}|{self.item['id']}|{self.rep}"
        return hashlib.sha256(value.encode()).hexdigest()[:8]


def schedule(config, names, items, quick, repairs):
    """同じ起動で処理できる試行をまとめ、ラウンドごとに構成順を回す。"""
    short = config["serve_defaults"]["context"]
    long = config["ctx16k"]
    by_suite = {}
    for item in items:
        by_suite.setdefault(item["suite"], []).append(item)
    order = config["capability_order"]
    capability = [n for n in order if n in names] + [n for n in names if n not in order]
    for name in capability:
        group = []
        for suite, questions in by_suite.items():
            if suite in ("soak", "input_length") or (suite == "speed" and not quick):
                continue
            if quick and suite in config["quick"].get("skip", []):
                continue
            if quick:
                questions = questions[:config["quick"]["speed" if suite == "speed" else "per_suite"]]
            for pos, item in enumerate(questions, 1):
                profile = item.get("profile") or ("speed" if suite == "speed" else "capability")
                group.append(Trial(name, profile, suite, item, 1))
                if not quick and pos in config["recommended_positions"].get(suite, []):
                    group.append(Trial(name, "recommended", suite, item, 1))
        for item in repairs.get(name, []):
            rep = item.get("rep", item.get("attempt", 1))
            if 1 <= rep <= config["repair_rounds"]:
                group.append(Trial(name, item.get("profile", "capability"), "coding_repair", item, rep))
        if group:
            yield name, short, group

    if quick:
        return
    for i in range(config["rounds"]):
        offset = i % len(names)
        for name in names[offset:] + names[:offset]:
            groups = {short: [], long: []}
            for suite in ("speed", "input_length"):
                for pos, item in enumerate(by_suite.get(suite, []), 1):
                    ctx = short
                    if suite == "input_length":
                        if pos == config["long_input_position"]:
                            ctx = long
                        if limit := config["input_limits"].get(str(pos)):
                            item = dict(item, max_tokens=limit)
                    groups[ctx].append(Trial(name, "speed", suite, item, i + 1))
                    if not i and config["engines"][name]["type"] == "muse":
                        groups[ctx].append(Trial(name, "speed", "speed_server", item, 1))
            for context, group in groups.items():
                if group:
                    yield name, context, group


def marked(messages, nonce):
    prefix = f"[測定ID: {nonce}]"
    messages = [m.copy() for m in messages]
    if not messages or messages[0]["role"] != "system":
        messages.insert(0, {"role": "system", "content": prefix})
    elif not messages[0]["content"].startswith(prefix):
        messages[0]["content"] = prefix + "\n" + messages[0]["content"]
    return messages


def measure(engine, trial, config, manifest, soak=None):
    from src.evaluators.dataset import render_messages

    item, suite = trial.item, trial.suite
    nonce = trial.nonce(manifest["run_id"])
    settings = config["engines"][trial.engine]
    profile = config["profiles"][trial.profile] | settings.get("profiles", {}).get(trial.profile, {})
    limit = item.get("max_tokens") or profile["max_tokens"]
    if suite in ("warmup", "soak"):
        limit = config[suite]["max_tokens"]
    if manifest["quick"]:
        limit = min(limit, config["quick"]["max_tokens"])
    calls = []
    retries = 0
    loop = {}

    def chat(messages, tools=None):
        nonlocal retries
        if calls and calls[-1].status != "ok":
            return calls[-1]
        if tools and isinstance(tools[0], str):
            from src.evaluators.mock_tools import tool_schemas
            tools = tool_schemas(tools)
        result = engine.chat(marked(messages, nonce), profile, tools, limit, suite != "speed_server")
        calls.append(result)
        retries += getattr(engine, "retry_count", 0)
        return result

    power_source = power()
    with Sampler(engine, config, soak) as sampler:
        started = now()
        start = time.perf_counter()
        if sampler.reason:
            calls.append(ChatResult(status="error", error=sampler.reason))
        elif suite == "agent":
            from src.evaluators.agent_loop import run_agent
            loop = run_agent(item, chat, config["agent_steps"])
        elif suite == "rsi":
            from src.evaluators.rsi_loop import run_rsi
            loop = run_rsi(item, chat, config["rsi_rounds"])
        elif suite == "warmup":
            chat([{"role": "user", "content": item["prompt"]}])
        else:
            chat(render_messages(item, nonce))
        elapsed = time.perf_counter() - start
    last = calls[-1] if calls else ChatResult(status="error", error="応答なし")
    status = last.status if last.status != "ok" else loop.get("status", "ok")
    client, tokens, server = last.client.copy(), last.tokens.copy(), last.server.copy()
    if len(calls) > 1:
        # 複数ターンの速度を単一ストリームの速度として扱わない。
        client = ChatResult().client
        client.update(total_s=elapsed, ttft_any_s=calls[0].client.get("ttft_any_s"),
                      ttft_visible_s=calls[0].client.get("ttft_visible_s"),
                      visible_chars=sum(len(c.answer) for c in calls))
        server = ChatResult().server
        durations = [c.server.get("total_s") for c in calls]
        if None not in durations:
            server.update(source="ollama_api", total_s=sum(durations))
        for key in tokens:
            values = [c.tokens.get(key) for c in calls]
            tokens[key] = sum(values) if None not in values else None
    cached = [c.tokens.get("cached") for c in calls]
    threshold = settings["cache_limit"]
    warning = any(n is not None and n > threshold for n in cached)
    if not warning and (not cached or None in cached):
        warning = None
    if soak is not None and sampler.reason:
        soak["reason"] = sampler.reason
        status = "error"
    return dict(schema=1, run_id=manifest["run_id"], key=trial.key, engine=trial.engine,
                profile=trial.profile, suite=suite, item_id=item["id"], rep=trial.rep,
                phase=manifest["phase"], started_at=started, status=status,
                error=sampler.reason or last.error or loop.get("error"), retry_count=retries,
                answer=loop.get("answer", last.answer), tool_trace=loop.get("tool_trace", []),
                finish_reason=last.finish_reason, truncated=any(c.finish_reason == "length" for c in calls),
                client=client, server=server, tokens=tokens, mem=sampler.mem, thermal=sampler.state,
                power=power_source, cache_warning=warning, steps=loop.get("steps", []))

import json
import re

from src.engines.base import HttpEngine, ResponseError, api
from src.metrics.generation import ratio
from src.monitoring.processes import processes, tree, wait_until


def native_messages(messages):
    names = {}
    output = []
    for msg in messages:
        copy = {"role": msg["role"], "content": msg.get("content") or ""}
        for call in msg.get("tool_calls") or []:
            fn = call["function"].copy()
            names[call["id"]] = fn["name"]
            if isinstance(fn["arguments"], str):
                fn["arguments"] = json.loads(fn["arguments"])
            copy.setdefault("tool_calls", []).append({"function": fn})
        if msg["role"] == "tool":
            copy["tool_name"] = names[msg["tool_call_id"]]
        output.append(copy)
    return output


def runners(table):
    return {pid for pid, proc in table.items() if re.search(r"(?:^|/)ollama runner(?: |$)", proc.command.lower())}


class Ollama(HttpEngine):
    def control(self, path, data=None):
        return api(self.url, path, self.config["control_timeout_s"], data)

    def loaded(self):
        models = self.control("/api/ps")["models"]
        loaded = {m.get("name", m.get("model")) for m in models}
        known = dict.fromkeys(s["model"] for s in self.config["engines"].values()
                              if s["type"] == "ollama" and s["url"] == self.url)
        if loaded - known.keys():
            raise RuntimeError("Ollama に別のモデルがロードされています")
        return [name for name in known if name in loaded]

    def start(self, context):
        if self.loaded() or runners(processes()):
            raise RuntimeError("Ollama の解放を確認できません")
        self.context = context

    def stop(self, wait_runners=True):
        requested = set()

        def released():
            loaded = self.loaded()
            if not loaded:
                return not wait_runners or not runners(processes())
            if requested.isdisjoint(loaded):
                self.control("/api/generate", {"model": loaded[0], "keep_alive": 0})
                requested.add(loaded[0])
            return False

        wait_until(released, self.defaults["shutdown_s"], self.defaults["poll_s"], "Ollama の解放待ち")

    def pids(self):
        table = processes()
        return tree(table, runners(table))

    def metadata(self):
        row = next((m for m in self.control("/api/tags")["models"] if m["name"] == self.model), {})
        return dict(model=self.model, version=self.control("/api/version")["version"],
                    model_hash=row.get("digest"), size_bytes=row.get("size"),
                    details=self.control("/api/show", {"model": self.model}).get("details"),
                    context=self.context, url=self.url)

    def payload(self, messages, profile, tools, max_tokens, stream):
        options = {k: profile[k] for k in ("temperature", "top_p", "top_k", "seed") if k in profile}
        options.update(num_ctx=self.context, num_predict=max_tokens)
        body = dict(model=self.model, messages=native_messages(messages), options=options,
                    think=profile["think"], keep_alive=self.settings["keep_alive"], stream=stream)
        if tools:
            body["tools"] = tools
        return "/api/chat", body, {}

    def receive(self, response, generation):
        r = generation.result
        for line in response:
            if not line.strip():
                continue
            chunk = json.loads(line)
            if "error" in chunk:
                raise ResponseError("Ollama 応答エラー")
            generation.event(chunk.get("message", {}))
            if chunk.get("done"):
                r.finish_reason = chunk.get("done_reason")
                cached = chunk.get("prompt_eval_cached_count")
                r.tokens.update(prompt=chunk.get("prompt_eval_count"), completion=chunk.get("eval_count"),
                                cached=cached)
                r.server.update(source="ollama_api", load_s=ratio(chunk.get("load_duration"), 1e9),
                                total_s=ratio(chunk.get("total_duration"), 1e9),
                                gen_tps=ratio(r.tokens["completion"], ratio(chunk.get("eval_duration"), 1e9)))
                if cached is not None and cached <= self.settings["cache_limit"]:
                    # prompt_eval_count はキャッシュ済みを含むため、実際に処理した分だけで割る。
                    r.server["prompt_tps"] = ratio(r.tokens["prompt"] - cached,
                                                   ratio(chunk.get("prompt_eval_duration"), 1e9))
                return
        raise ConnectionError("応答が途中で切れました")

"""イベントの到着時刻とサーバーが返したトークン数を分けて扱う。"""

import json
from time import perf_counter


def ratio(n, d):
    return n / d if n is not None and d and d > 0 else None


class Generation:
    def __init__(self, result, stream):
        self.result = result
        self.stream = stream
        self.first = self.last = self.visible = self.first_text = self.end_text = None
        self.calls = {}
        self.start = perf_counter()

    def event(self, message):
        now = perf_counter()
        text = message.get("content") or ""
        tools = message.get("tool_calls") or []
        # 思考本文は受け取った時点で破棄し、差分の有無だけを見る。
        thinking = bool(message.pop("thinking", None) or message.pop("reasoning_content", None))
        if self.stream and (text or thinking or tools):
            if self.first is None:
                self.first = now
            self.last = now
            if text:
                if self.first_text is None:
                    self.first_text = now
                if self.visible is None and text.strip():
                    self.visible = now
                self.end_text = now
        self.result.answer += text
        for i, call in enumerate(tools):
            fn = call["function"]
            args = fn.get("arguments")
            index = call.get("index")
            if index is None:
                index = len(self.calls) if isinstance(args, dict) else i
            entry = self.calls.setdefault(index, {"id": f"call_{index}", "name": "", "arguments": ""})
            if call.get("id"):
                entry["id"] = call["id"]
            if fn.get("name"):
                entry["name"] = fn["name"]
            if isinstance(args, dict):
                entry["arguments"] = args
            elif args:
                entry["arguments"] += args

    def finish(self):
        r = self.result
        count = r.tokens["completion"]
        chars = len(r.answer)
        speed = ratio(chars, self.end_text - self.first_text) if self.first_text is not None else None
        r.client.update(
            ttft_any_s=self.first - self.start if self.first is not None else None,
            ttft_visible_s=self.visible - self.start if self.visible is not None else None,
            total_s=perf_counter() - self.start,
            gen_tps=ratio(count - 1, self.last - self.first) if count and self.first is not None else None,
            visible_chars=chars, ja_chars_per_s=speed, sec_per_1000_chars=ratio(1000, speed),
        )
        for entry in self.calls.values():
            if isinstance(entry["arguments"], str):
                entry["arguments"] = json.loads(entry["arguments"] or "{}")
            if not isinstance(entry["arguments"], dict):
                raise ValueError("ツール引数が辞書ではありません")
            r.tool_calls.append(entry)

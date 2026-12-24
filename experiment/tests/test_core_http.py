import json
import socket
import threading
import time
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from unittest.mock import patch

from benchmark import ROOT
from src.engines.muse import Muse, TIMINGS
from src.engines.ollama import Ollama


def delta(**fields):
    return {"choices": [{"delta": fields}]}


def finish(reason):
    return {"choices": [{"delta": {}, "finish_reason": reason}]}


def usage(count):
    return {"choices": [], "usage": {"completion_tokens": count, "prompt_tokens": 20,
                                     "prompt_tokens_details": {"cached_tokens": 0}}}


def sse(*events):
    return ["data: " + json.dumps(e) + "\n\n" for e in events] + ["data: [DONE]\n\n"]


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def do_GET(self):
        fixture = self.server.fixture
        fixture.requests.append((self.path, None, self.headers))
        self.send_response(200)
        self.end_headers()
        self.wfile.write(json.dumps(fixture.routes[self.path]).encode())

    def do_POST(self):
        fixture = self.server.fixture
        body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        fixture.requests.append((self.path, body, self.headers))
        if fixture.drop:
            fixture.drop -= 1
            self.connection.shutdown(socket.SHUT_RDWR)
            return
        self.send_response(fixture.code)
        if fixture.timing:
            self.send_header(TIMINGS, json.dumps(fixture.timing))
        self.end_headers()
        for line in fixture.lines:
            try:
                self.wfile.write(line.encode())
                self.wfile.flush()
            except OSError:
                return
            if fixture.delay:
                time.sleep(fixture.delay)


class LocalServer(unittest.TestCase):
    def setUp(self):
        with patch("socket.getfqdn", return_value="localhost"):
            server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        server.fixture = self
        thread = threading.Thread(target=server.serve_forever, args=(0.01,), daemon=True)
        thread.start()
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        self.config = json.loads((ROOT / "config.json").read_text())
        self.config["timeout_s"] = 2
        self.profile = self.config["profiles"]["recommended"]
        self.requests = []
        self.drop = self.delay = 0
        self.code = 200
        self.timing = None
        self.lines = []
        self.muse = Muse(ROOT, self.config, "muse_on")
        self.muse.model = "fake"
        self.ollama = Ollama(ROOT, self.config, "gemma")
        self.ollama.context = 8192
        self.ollama.url = self.muse.url = f"http://127.0.0.1:{server.server_port}"

    def test_muse_usage_after_finish(self):
        self.lines = sse(delta(role="assistant"), delta(reasoning_content="内心は非公開"),
                         delta(content=" "), delta(content="あいう"), delta(content="え"),
                         finish("stop"), usage(17))
        with patch("src.metrics.generation.perf_counter", side_effect=[0, 1, 2, 3, 4, 6, 7, 9]):
            r = self.muse.chat([], self.profile, None, 128, True)
        self.assertEqual(r.status, "ok")
        self.assertEqual(r.answer, " あいうえ")
        self.assertNotIn("内心", repr(r))
        self.assertEqual(r.tokens, dict(completion=17, reasoning=None, cached=0, prompt=20))
        self.assertEqual(r.client, dict(ttft_any_s=2, ttft_visible_s=4, gen_tps=4, total_s=9,
                                        visible_chars=5, ja_chars_per_s=5 / 3, sec_per_1000_chars=600))
        self.assertIsNone(r.server["source"])
        path, body, _ = self.requests[0]
        self.assertEqual(path, "/v1/chat/completions")
        self.assertEqual(body["stream_options"], {"include_usage": True})
        self.assertEqual(body["reasoning_effort"], "medium")
        self.assertNotIn("think", body)

    def test_only_reasoning(self):
        end = usage(128)
        end["usage"]["completion_tokens_details"] = {"reasoning_tokens": 128}
        self.lines = sse(delta(reasoning_content="非公開"), finish("length"), end)
        r = self.muse.chat([], self.profile, None, 128, True)
        self.assertEqual((r.answer, r.finish_reason, r.tokens["reasoning"]), ("", "length", 128))
        self.assertIsNotNone(r.client["ttft_any_s"])
        for key in ("ttft_visible_s", "ja_chars_per_s", "gen_tps"):
            self.assertIsNone(r.client[key])
        self.assertNotIn("非公開", repr(r))

    def test_muse_header_and_missing_usage(self):
        self.timing = dict(ttft_ms=125, decode_tok_s=56.7, prefill_tok_s=90)
        self.lines = [json.dumps({"choices": [{"message": {"content": "答", "reasoning_content": "極秘"},
                                               "finish_reason": "stop"}]})]
        r = self.muse.chat([], self.profile, None, 64, False)
        self.assertEqual(self.requests[0][2][TIMINGS], "1")
        self.assertEqual(r.server, dict(ttft_s=0.125, load_s=None, gen_tps=56.7, prompt_tps=90, source="muse_header"))
        self.assertIsNone(r.client["ttft_any_s"])
        self.assertNotIn("極秘", repr(r))
        self.lines = sse(delta(content="a"), delta(content="bc"), finish("stop"))
        r = self.muse.chat([], self.profile, None, 64, True)
        self.assertIsNone(r.tokens["completion"])
        self.assertIsNone(r.client["gen_tps"])

    def test_ollama(self):
        last = dict(done=True, eval_count=11, eval_duration=500000000, load_duration=300000000,
                    total_duration=2450000000,
                    prompt_eval_cached_count=17, prompt_eval_duration=1000000000, prompt_eval_count=20,
                    done_reason="stop")
        self.lines = [json.dumps(c) + "\n" for c in [
            {"message": {"thinking": "秘密"}}, {"message": {"content": "回答"}}, last]]
        with patch("src.metrics.generation.perf_counter", side_effect=[1, 2, 4, 6, 8]):
            r = self.ollama.chat([], self.profile, None, 123, True)
        self.assertEqual(self.requests[0][1]["options"]["num_predict"], 123)
        self.assertEqual(r.server["gen_tps"], 22)
        self.assertEqual(r.server["load_s"], 0.3)
        self.assertEqual(r.server["total_s"], 2.45)
        self.assertEqual(r.client["total_s"], 7)
        self.assertIsNone(r.server["prompt_tps"])
        self.assertEqual(r.client["gen_tps"], 5)
        self.assertEqual(r.client["ttft_visible_s"], 3)
        self.assertNotIn("秘密", repr(r))
        self.lines = [json.dumps(dict(last, prompt_eval_cached_count=8))]
        # キャッシュ済み 8 を除いた 12 トークンを 1 秒で処理。
        self.assertEqual(self.ollama.chat([], self.profile, None, 123, True).server["prompt_tps"], 12)

    def test_tools(self):
        self.lines = sse(delta(tool_calls=[dict(index=0, id="x", function=dict(name="f", arguments='{"a":'))]),
                         delta(tool_calls=[dict(index=0, function=dict(arguments='1}'))]), finish("tool_calls"))
        r = self.muse.chat([], self.profile, [{"type": "function"}], 64, True)
        self.assertEqual(r.tool_calls, [dict(id="x", name="f", arguments={"a": 1})])
        calls = [dict(id="x", type="function", function=dict(name="f", arguments='{"a":1}'))]
        messages = [dict(role="assistant", tool_calls=calls), dict(role="tool", tool_call_id="x", content="成功")]
        self.lines = [json.dumps(dict(done=True, message=dict(tool_calls=[dict(function=dict(name="g", arguments={}))])))]
        r = self.ollama.chat(messages, self.profile, None, 64, True)
        native = self.requests[-1][1]["messages"]
        self.assertEqual(native[0]["tool_calls"][0]["function"]["arguments"], {"a": 1})
        self.assertEqual(native[1], dict(role="tool", tool_name="f", content="成功"))
        self.assertEqual(r.tool_calls[0]["name"], "g")

    def test_timeout_despite_stream(self):
        self.config["timeout_s"] = 0.1
        self.delay = 0.02
        self.lines = sse(*([delta(content="遅")] * 30), finish("stop"))
        r = self.muse.chat([], self.profile, None, 64, True)
        self.assertEqual((r.status, len(self.requests)), ("timeout", 1))

    def test_retry_only_connection(self):
        self.drop = 1
        self.lines = sse(delta(content="答"), finish("stop"))
        r = self.muse.chat([], self.profile, None, 64, True)
        self.assertEqual((r.status, self.muse.retry_count, len(self.requests)), ("ok", 1, 2))
        self.code = 400
        self.lines = ["秘密"]
        r = self.muse.chat([], self.profile, None, 64, True)
        self.assertEqual((r.status, self.muse.retry_count, len(self.requests)), ("error", 0, 3))
        self.assertNotIn("秘密", repr(r))

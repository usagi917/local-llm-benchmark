import http.client
import json
import socket
import threading
import time
from abc import ABC, abstractmethod
from contextlib import contextmanager
from dataclasses import dataclass, field
from urllib.parse import urlsplit

from src.metrics.generation import Generation


@dataclass
class ChatResult:
    answer: str = ""
    tool_calls: list[dict] = field(default_factory=list)
    finish_reason: str | None = None
    client: dict = field(default_factory=lambda: dict.fromkeys(
        "ttft_any_s ttft_visible_s total_s gen_tps visible_chars ja_chars_per_s sec_per_1000_chars".split()))
    server: dict = field(default_factory=lambda: dict.fromkeys(
        "gen_tps prompt_tps load_s ttft_s source".split()))
    tokens: dict = field(default_factory=lambda: dict.fromkeys("prompt completion reasoning cached".split()))
    error: str | None = None
    status: str = "ok"


class ResponseError(Exception):
    pass


def disconnect(sock):
    try:
        sock.shutdown(socket.SHUT_RDWR)
    except OSError:
        pass


@contextmanager
def request(url, path, timeout, data=None, headers=None, owner=None):
    # プロキシ・リダイレクトを介さずループバックだけに接続する。
    base = urlsplit(url)
    if base.scheme != "http" or base.hostname not in ("127.0.0.1", "::1", "localhost"):
        raise ValueError("ローカル HTTP のみ使用できます")
    body = json.dumps(data, ensure_ascii=False).encode() if data is not None else None
    conn = http.client.HTTPConnection(base.hostname, base.port, timeout=timeout)
    deadline = time.monotonic() + timeout
    conn.connect()
    sock = conn.sock
    # ソケットの無通信タイムアウトとは別に、ストリーム全体にも期限を設ける。
    timer = threading.Timer(deadline - time.monotonic(), disconnect, (sock,))
    timer.start()
    try:
        if owner:
            owner.socket = sock
            if owner.cancelled:
                raise ResponseError("負荷試験中止")
        conn.request("GET" if body is None else "POST", path, body,
                     {"Content-Type": "application/json", **(headers or {})})
        with conn.getresponse() as response:
            if response.status != 200:
                raise ResponseError(f"HTTP {response.status}")
            yield response
    finally:
        timer.cancel()
        if owner:
            owner.socket = None
        conn.close()
        if time.monotonic() >= deadline:
            raise TimeoutError


def api(url, path, timeout, data=None):
    with request(url, path, timeout, data) as response:
        return json.load(response)


class Engine(ABC):
    def __init__(self, root, config, name):
        self.root, self.config, self.name = root, config, name
        self.settings = config["engines"][name]
        self.defaults = config["serve_defaults"]
        self.url = self.settings.get("url")
        self.model = self.settings.get("model")
        self.socket = None
        self.cancelled = False
        self.retry_count = 0

    @abstractmethod
    def start(self, context): ...

    @abstractmethod
    def stop(self): ...

    @abstractmethod
    def pids(self): ...

    @abstractmethod
    def metadata(self): ...

    @abstractmethod
    def chat(self, messages, profile, tools, max_tokens, stream) -> ChatResult: ...


class HttpEngine(Engine):
    @abstractmethod
    def payload(self, messages, profile, tools, max_tokens, stream): ...

    @abstractmethod
    def receive(self, response, generation): ...

    def cancel(self):
        self.cancelled = True
        sock = self.socket
        if sock is not None:
            disconnect(sock)

    def chat(self, messages, profile, tools, max_tokens, stream) -> ChatResult:
        self.retry_count = 0
        while True:
            result = ChatResult()
            gen = Generation(result, stream)
            self.sent_at = gen.start
            try:
                path, body, headers = self.payload(messages, profile, tools, max_tokens, stream)
                with request(self.url, path, self.config["timeout_s"], body, headers, self) as response:
                    self.receive(response, gen)
                gen.finish()
                return result
            except TimeoutError:
                result.status, result.error = "timeout", "応答期限超過"
            except (ConnectionError, http.client.IncompleteRead) as exc:
                if (not self.cancelled and gen.first is None
                        and self.retry_count < self.config["connection_retries"]):
                    self.retry_count += 1
                    continue
                result.error = type(exc).__name__
            except ResponseError as exc:
                result.error = str(exc)
            except (OSError, http.client.HTTPException, ValueError, KeyError, TypeError, AttributeError) as exc:
                # 生の応答や例外文には思考・入力が含まれる可能性がある。
                result.error = type(exc).__name__
            if result.status != "timeout":
                result.status = "error"
            result.client["total_s"] = time.perf_counter() - gen.start
            return result

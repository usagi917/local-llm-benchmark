import errno
import hashlib
import http.client
import importlib.metadata
import json
import os
import re
import signal
import socket
import subprocess
from datetime import datetime
from pathlib import Path

from src.engines.base import HttpEngine, ResponseError, api, request
from src.metrics.generation import ratio
from src.monitoring.processes import processes, tree, wait_until, write_json

TIMINGS = "x-muse-inference-timings"


def free_port(host, first):
    if host != "127.0.0.1":
        raise ValueError("Muse は 127.0.0.1 限定です")
    for port in range(first, 65536):
        with socket.socket() as sock:
            try:
                sock.bind((host, port))
                return port
            except OSError as exc:
                if exc.errno != errno.EADDRINUSE:
                    raise
    raise RuntimeError("空きポートがありません")


def muse_pids(table):
    return {pid for pid, p in table.items()
            if re.search(r"(?:^|[ /])(?:muse-inference serve|muse_inference serve|muse_glimmer_batching_worker)(?: |$)", p.command)}


def model_info():
    # serve が参照する、公式 pull の選択ファイル。HF の blob 名は LFS の SHA-256。
    selection = Path.home() / "Library/Application Support/muse-inference/default-model"
    if not selection.is_file():
        return {}
    value = selection.read_text().strip()
    path = Path(json.loads(value)["path"] if value.startswith("{") else value)
    if not path.is_file():
        return {}
    digest = path.resolve().name
    if not re.fullmatch("[0-9a-f]{64}", digest):
        with path.open("rb") as f:
            digest = hashlib.file_digest(f, "sha256").hexdigest()
    return dict(model_hash=digest, size_bytes=path.stat().st_size, checkpoint=path.name,
                variant=path.parent.name)


class Muse(HttpEngine):
    child = None
    state = None

    @property
    def record(self):
        return self.root / "run/muse.json"

    def identity(self, table):
        if not self.record.exists():
            return None
        state = json.loads(self.record.read_text())
        pid = state["pid"]
        proc = table.get(pid)
        if proc is None:
            return None
        # 起動直後の Python は同じ PID のまま実行パスだけが変わるため、引数部分で照合する。
        if (type(pid) is not int or pid <= 1 or proc.group != pid
                or proc.started != state["started"]
                or not proc.command.endswith(" ".join(state["argv"]))
                or state["argv"][:2] != [str(self.root / ".venv/bin/muse-inference"), "serve"]):
            raise RuntimeError("Muse の PID・開始時刻・コマンドが一致しません。停止しません")
        return state

    def ready(self):
        if self.child and self.child.poll() is not None:
            raise RuntimeError("Muse の起動に失敗しました。ログを確認してください")
        try:
            timeout = self.config["control_timeout_s"]
            with request(self.url, "/health", timeout):
                pass
            self.model = api(self.url, "/v1/models", timeout)["data"][0]["id"]
        except (OSError, ResponseError, http.client.HTTPException):
            return False
        if self.model != self.defaults["model_id"]:
            raise RuntimeError("Muse の選択モデルが設定と一致しません")
        return self.identity(processes()) == self.state

    def start(self, context):
        d = self.defaults
        table = processes()
        state = self.identity(table)
        if state:
            if state["engine"] != self.name or state["context"] != context:
                raise RuntimeError("別設定の Muse が起動中です。./stop_muse.sh で停止してください")
            self.state = state
        else:
            if muse_pids(table):
                raise RuntimeError("管理外の Muse が起動中です")
            port = free_port(d["host"], d["port"])
            argv = [str(self.root / ".venv/bin/muse-inference"), "serve",
                    "--host", d["host"], "--port", str(port), "--context", str(context),
                    "--concurrency", str(d["concurrency"]), "--prefix-cache-entries", str(d["prefix_cache_entries"]),
                    "--dflash" if self.settings["dflash"] else "--no-dflash", *self.settings.get("args", [])]
            log = self.root / "logs" / f"muse-{datetime.now():%Y%m%d-%H%M%S-%f}.log"
            log.parent.mkdir(exist_ok=True)
            env = dict(os.environ, HF_HUB_CACHE=str(self.root / d["cache"]), HF_HUB_OFFLINE="1")
            with log.open("xb") as out:
                self.child = subprocess.Popen(argv, cwd=self.root, env=env, stdin=subprocess.DEVNULL,
                                              stdout=out, stderr=out, start_new_session=True)
            pid = self.child.pid
            try:
                proc = processes()[pid]
                if proc.group != pid or not proc.command.endswith(" ".join(argv)):
                    raise RuntimeError("起動した Muse を照合できません")
                self.state = dict(pid=pid, started=proc.started, command=proc.command, argv=argv,
                                  engine=self.name, context=context, log=str(log),
                                  url=f"http://{d['host']}:{port}")
                write_json(self.record, self.state)
            except BaseException:
                self.child.terminate()
                self.child.wait(timeout=d["shutdown_s"])
                raise
        self.url = self.state["url"]
        try:
            wait_until(self.ready, d["startup_s"], d["poll_s"], "Muse 起動待ち")
        except BaseException:
            if self.child:
                self.stop()
            raise

    def stop(self):
        if self.child:
            self.child.poll()
        table = processes()
        state = self.identity(table)
        if not state:
            if muse_pids(table):
                raise RuntimeError("管理外の Muse は停止できません")
            self.record.unlink(missing_ok=True)
            return
        if self.state and self.state != state:
            raise RuntimeError("Muse の記録が変化したため停止しません")
        pid = state["pid"]
        members = set(tree(table, {pid}))
        signalled = {pid}
        # まず親に正常終了を要求。専用グループと子の消滅を確認するまで次に進まない。
        os.kill(pid, signal.SIGTERM)

        def released():
            if self.child:
                self.child.poll()
            current = processes()
            if pid not in current:
                # 親が先に終了した場合も、停止開始時と同一の子だけを対象にする。
                for child in (members & current.keys()) - signalled:
                    before, after = table[child], current[child]
                    if (before.group == after.group == pid and before.started == after.started
                            and before.command == after.command):
                        try:
                            os.kill(child, signal.SIGTERM)
                        except ProcessLookupError:
                            pass
                        signalled.add(child)
            return not (members & current.keys() or any(p.group == pid for p in current.values()))

        wait_until(released, self.defaults["shutdown_s"], self.defaults["poll_s"], "Muse 解放待ち")
        self.record.unlink()

    def pids(self):
        table = processes()
        if self.state and self.identity(table) == self.state:
            return tree(table, {self.state["pid"]})
        return []

    def metadata(self):
        evidence = None
        with Path(self.state["log"]).open(errors="replace") as log:
            for line in log:
                match = re.search(r"draft block \d+, up to \d+ proposals per round", line)
                if match:
                    evidence = match.group()
                    break
        return dict(**self.state, model=self.model, version=importlib.metadata.version("muse-inference"),
                    dflash_evidence=evidence, **model_info())

    def payload(self, messages, profile, tools, max_tokens, stream):
        body = {k: profile[k] for k in ("temperature", "seed", "top_p", "top_k", "reasoning_effort") if k in profile}
        body.update(model=self.model, messages=messages, max_tokens=max_tokens, stream=stream)
        if stream:
            body["stream_options"] = {"include_usage": True}
        if tools:
            body["tools"] = tools
        return "/v1/chat/completions", body, {} if stream else {TIMINGS: "1"}

    def receive(self, response, generation):
        r = generation.result
        if not generation.stream and TIMINGS in response.headers:
            timing = json.loads(response.headers[TIMINGS])
            r.server.update(source="muse_header", ttft_s=ratio(timing.get("ttft_ms"), 1000),
                            gen_tps=timing.get("decode_tok_s"), prompt_tps=timing.get("prefill_tok_s"))
        for line in response if generation.stream else [response.read()]:
            if generation.stream:
                if not line.startswith(b"data:"):
                    continue
                line = line[5:].strip()
                if line == b"[DONE]":
                    if not r.finish_reason:
                        raise ResponseError("終了理由がありません")
                    return
            chunk = json.loads(line)
            if "error" in chunk:
                raise ResponseError("Muse 応答エラー")
            for choice in chunk["choices"]:
                generation.event(choice.get("delta" if generation.stream else "message", {}))
                if choice.get("finish_reason"):
                    r.finish_reason = choice["finish_reason"]
            if usage := chunk.get("usage"):
                r.tokens.update(prompt=usage.get("prompt_tokens"), completion=usage.get("completion_tokens"),
                                cached=(usage.get("prompt_tokens_details") or {}).get("cached_tokens"),
                                reasoning=(usage.get("completion_tokens_details") or {}).get("reasoning_tokens"))
        if generation.stream:
            raise ConnectionError("応答が途中で切れました")

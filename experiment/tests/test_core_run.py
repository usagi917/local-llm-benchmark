import json
import os
import subprocess
import sys
import tempfile
import threading
import unittest
from argparse import Namespace
from contextlib import ExitStack
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

import benchmark as b
from src.engines.base import ChatResult
from src.metrics.trials import schedule
from src.monitoring.environment import memory
from src.monitoring.processes import Process, tree, write_json
from src.monitoring.sample import danger
import test_core_http as http


def question(suite, index=1):
    return dict(suite=suite, id=f"{suite}-{index}", prompt="質問", title="題")


def arguments(**kwargs):
    return Namespace(**dict(dict(phase=None, engines=["gemma"], suites=None, resume=None, quick=True), **kwargs))


class RunTests(unittest.TestCase):
    def setUp(self):
        stack = ExitStack()
        self.addCleanup(stack.close)
        self.root = Path(stack.enter_context(tempfile.TemporaryDirectory(dir=b.ROOT / "tests")))
        self.config = json.loads((b.ROOT / "config.json").read_text())
        self.config["cooldown_s"] = self.config["soak"]["cooldown_s"] = 0
        self.items = [question("speed", i) for i in range(1, 4)] + [question("business")]
        self.dataset = SimpleNamespace(
            verify_frozen=Mock(return_value=(True, "")),
            load_items=lambda suites: [q for q in self.items if not suites or q["suite"] in suites],
            render_messages=lambda item, nonce: [dict(role="user", content=item["prompt"])])
        self.modules = {"src.evaluators.dataset": self.dataset}
        stack.enter_context(patch.dict(sys.modules, self.modules))
        for obj, name, value in [
            (b, "processes", {}), (b, "unload", None), (b, "thermal", "nominal"),
            (b, "physical_mb", 32768), (b.Muse, "start", None), (b.Muse, "stop", None),
            (b.Muse, "metadata", {"model_hash": "xyz", "version": "v1"}), (b.Muse, "pids", []),
            (b.Ollama, "start", None), (b.Ollama, "stop", None), (b.Ollama, "pids", []),
            (b.Ollama, "metadata", {"model_hash": "abc", "version": "v1"})]:
            stack.enter_context(patch.object(obj, name, return_value=value))
        stack.enter_context(patch("src.metrics.trials.power", return_value="AC"))
        stack.enter_context(patch("src.monitoring.sample.thermal", return_value="nominal"))
        self.memory = stack.enter_context(patch("src.monitoring.sample.memory", return_value=dict(
            proc_footprint_peak_mb=5, system_used_mb=30, swap_used_mb_after=0, free_pct_min=50)))
        stack.enter_context(patch("builtins.print"))

    def execute(self, args):
        folder, manifest = b.prepare(self.root, self.config, args)
        self.exit_code = b.Run(self.root, self.config, folder, manifest).execute(args)
        return folder, list(b.history(folder / "raw.jsonl"))

    def progress(self):
        return json.loads((self.root / "run/progress.json").read_text())

    def test_pin_model_before_warmup(self):
        with patch.object(b.Ollama, "chat", return_value=ChatResult()) as chat:
            folder, _ = self.execute(arguments(suites=["business"]))
            original = (folder / "manifest.json").read_bytes()
            raw = (folder / "raw.jsonl").read_bytes()
            chat.reset_mock()
            for change in ({"model_hash": "changed"}, {"version": "v2"}, {"model_hash": None}):
                with self.subTest(change=change):
                    b.Ollama.metadata.return_value = {"version": "v1", "model_hash": "abc", **change}
                    with self.assertRaisesRegex(RuntimeError, "モデル"):
                        self.execute(arguments(resume=folder.name, suites=["speed"]))
                    chat.assert_not_called()
                    self.assertEqual((folder / "manifest.json").read_bytes(), original)
                    self.assertEqual((folder / "raw.jsonl").read_bytes(), raw)
            b.Ollama.metadata.return_value = dict(model_hash="abc", version="v1", pid=456)
            self.execute(arguments(resume=folder.name, suites=["speed"]))
            self.assertEqual((folder / "manifest.json").read_bytes(), original)
            self.assertEqual(chat.call_args.args[3], 256)

    def test_latest_full_by_raw_mtime(self):
        def create(name, quick, mtime):
            folder = self.root / "results/runs" / name
            write_json(folder / "manifest.json", {"quick": quick})
            raw = folder / "raw.jsonl"
            raw.touch()
            os.utime(raw, (mtime, mtime))
            return folder
        quick = create("quick", True, 300)
        self.assertEqual(b.resolve_run(self.root, "latest"), quick)
        older = create("20250101", False, 200)
        newer = create("20260101", False, 100)
        self.assertEqual(b.resolve_run(self.root, "latest"), older)
        self.assertEqual(b.resolve_run(self.root, "quick"), quick)
        self.assertEqual(b.resolve_run(self.root, "latest", quick=True), quick)
        os.utime(newer / "raw.jsonl", (400, 400))
        self.assertEqual(b.resolve_run(self.root, "latest"), newer)

    def test_unknown_suite_does_not_create_run(self):
        for names in (["speeed"], ["speed", "speeed"]):
            with self.assertRaisesRegex(ValueError, "speeed"):
                self.execute(arguments(suites=names))
        self.assertFalse((self.root / "results").exists())
        b.Ollama.start.assert_not_called()

    def test_all_failed_cli_then_resume(self):
        write_json(self.root / "config.json", self.config)
        argv = ["benchmark.py", "run", "--quick", "--engines", "gemma"]
        with patch.object(b, "ROOT", self.root), patch.object(b.signal, "signal"), \
                patch.object(b.shutil, "which", return_value=None), patch.object(sys, "argv", argv), \
                patch.object(b.Ollama, "chat", return_value=ChatResult(status="error", error="失敗")) as chat:
            self.assertEqual(b.main(), 3)
            failed = self.progress()
            self.assertEqual((failed["completed"], failed["percent"], failed["retry_pending"]), (0, 0, 3))
            self.assertEqual(failed["warmup_errors"], 2)
            chat.return_value = ChatResult()
            argv.extend(["--resume", "latest"])
            self.assertEqual(b.main(), 0)
            self.assertEqual(self.progress()["retry_pending"], 0)
            self.assertEqual(self.progress()["ok"], 3)

    def test_resume_and_private_data(self):
        server = http.LocalServer("test_only_reasoning")
        server.setUp()
        self.addCleanup(server.doCleanups)
        self.config["engines"]["muse_on"]["url"] = server.muse.url
        server.lines = http.sse(http.delta(reasoning_content="絶対に保存しない"), http.finish("length"), http.usage(12))
        folder, rows = self.execute(arguments(engines=["muse_on"]))
        self.assertEqual(len(rows), 5)
        self.assertTrue(all(row["answer"] == "" and row["truncated"] for row in rows))
        self.assertTrue(all(row["tokens"]["completion"] == 12 for row in rows))
        self.assertTrue(all("絶対に保存しない" not in p.read_text() for p in self.root.rglob("*") if p.is_file()))
        self.assertEqual((self.root / "results/benchmark_raw.jsonl").read_bytes(), (folder / "raw.jsonl").read_bytes())
        with (folder / "raw.jsonl").open("ab") as f:
            f.write(b'{"partial":')
        _, resumed = self.execute(arguments(engines=None, quick=False, resume="latest"))
        self.assertEqual(rows, resumed)
        self.assertEqual(len(server.requests), 5)
        self.assertTrue(json.loads((folder / "manifest.json").read_text())["quick"])
        self.dataset.verify_frozen.assert_not_called()
        for _, body, _ in server.requests:
            self.assertRegex(body["messages"][0]["content"], r"^\[測定ID: [a-f0-9]{8}\]")

    def test_errors_only_retried_on_resume(self):
        results = ["ok", "ok", "ok", "timeout", "error"]
        def fake(messages, profile, tools, max_tokens, stream):
            return ChatResult(status=results.pop(0) if results else "ok")
        with patch.object(b.Ollama, "chat", side_effect=fake):
            folder, rows = self.execute(arguments())
            self.assertEqual(self.exit_code, b.PARTIAL_RUN)
            result = self.progress()
            self.assertEqual([result[k] for k in ("ok", "timeout", "retry_pending", "completed")], [1, 1, 1, 2])
            _, resumed = self.execute(arguments(resume=folder.name))
            self.assertEqual(self.exit_code, 0)
            self.assertEqual(self.progress()["timeout"], 1)
        self.assertEqual([r["status"] for r in rows], ["ok", "ok", "ok", "timeout", "error"])
        work = [r["key"] for r in resumed if r["suite"] != "warmup"]
        self.assertEqual(work, [rows[2]["key"], rows[3]["key"], rows[4]["key"], rows[4]["key"]])
        self.assertEqual(len(set(r["key"] for r in resumed if r["suite"] == "warmup")), 4)
        self.assertEqual(json.loads((self.root / "run/progress.json").read_text())["percent"], 100)

    def test_ollama_private_data_and_cache(self):
        server = http.LocalServer()
        server.setUp()
        self.addCleanup(server.doCleanups)
        self.config["engines"]["gemma"]["url"] = server.ollama.url
        server.lines = [json.dumps(row) + "\n" for row in (
            dict(message=dict(thinking="漏らさない")),
            dict(message=dict(content="完了"), done=True, done_reason="stop", eval_count=7, total_duration=500000000,
                 prompt_eval_cached_count=17))]
        def start(engine, context):
            engine.context = context
        with patch.object(b.Ollama, "start", start):
            folder, rows = self.execute(arguments())
        self.assertTrue(all(r["answer"] == "完了" and r["cache_warning"] for r in rows))
        self.assertTrue(all(r["server"]["total_s"] == 0.5 for r in rows))
        self.assertTrue(all("漏らさない" not in p.read_text() for p in self.root.rglob("*") if p.is_file()))
        session = next(b.history(folder / "sessions.jsonl"))
        self.assertEqual(session["load_s"], rows[0]["client"]["ttft_any_s"])

    def test_interrupt_stops_engine(self):
        with patch.object(b.Ollama, "chat", side_effect=KeyboardInterrupt):
            with self.assertRaises(KeyboardInterrupt):
                self.execute(arguments())
        b.Ollama.stop.assert_called_once_with()

    def test_repairs(self):
        with patch.object(b.Ollama, "chat", return_value=ChatResult()):
            folder, rows = self.execute(arguments(quick=False))
            def repair_items(run_dir, engine):
                self.assertEqual((run_dir, engine), (folder, "gemma"))
                return [dict(question("coding_repair"), rep=i) for i in range(1, 4)]
            sys.modules["src.evaluators.coding"] = SimpleNamespace(repair_items=repair_items)
            _, repaired = self.execute(arguments(quick=False, suites=["coding_repair"]))
            self.assertEqual([r["rep"] for r in repaired if r["suite"] == "coding_repair"], [1, 2])
            _, resumed = self.execute(arguments(quick=False, suites=["coding_repair"]))
            self.assertEqual(repaired, resumed)

    def test_frozen(self):
        self.dataset.verify_frozen.return_value = (False, "不一致")
        with self.assertRaisesRegex(ValueError, "不一致"):
            self.execute(arguments(quick=False))
        self.assertFalse((self.root / "results/runs").exists())

    def test_rotation(self):
        _, manifest = b.prepare(self.root, self.config, arguments(quick=False, engines=None))
        names = manifest["engines"]
        self.assertEqual(names, ["gemma", "qwen", "muse_off", "muse_on"])
        items = [question("speed")] + [question("input_length", i) for i in range(1, 6)]
        for suite, positions in self.config["recommended_positions"].items():
            items += [question(suite, pos) for pos in range(1, max(positions) + 1)]
        groups = list(schedule(self.config, names, items, False, {}))
        self.assertEqual([n for n, _, _ in groups[:4]], ["gemma", "qwen", "muse_on", "muse_off"])
        self.assertEqual([n for n, ctx, _ in groups[4:] if ctx == 8192],
                         names + names[1:] + names[:1] + names[2:] + names[:2])
        all_trials = [t for _, _, g in groups for t in g]
        self.assertEqual(len([t for t in all_trials if t.profile == "recommended"]), 48)
        self.assertEqual(len([t for t in all_trials if t.suite == "speed_server"]), 12)
        self.assertEqual(len({t.key for t in all_trials}), len(all_trials))
        self.assertTrue(all(t.item["max_tokens"] == 512 for t in all_trials
                            if t.item["id"] in ("input_length-4", "input_length-5")))
        self.assertTrue(all(t.item["id"] == "input_length-5" for _, ctx, g in groups if ctx == 16384 for t in g))
        nonces = [t.nonce("a") for t in all_trials if t.suite == "speed" and t.rep == 1]
        self.assertEqual(len(set(nonces)), 1)
        self.assertNotEqual(nonces[0], all_trials[0].nonce("b"))

    def test_supplement_selection_and_profiles(self):
        _, quick = b.prepare(self.root, self.config, arguments(engines=None))
        self.assertEqual(quick["engines"], ["gemma", "qwen", "muse_off", "muse_on"])
        with self.assertRaisesRegex(ValueError, "簡易測定"):
            b.prepare(self.root, self.config, arguments(engines=["gemma_nothink"]))
        self.items = [question("business"), question("soak")]
        self.config["warmup"]["count"] = 0
        self.config["soak"]["duration_s"] = 0.000001
        original = json.dumps(self.config["profiles"])
        names = ["gemma_nothink", "qwen", "gemma"]
        with patch.object(b.Ollama, "chat", return_value=ChatResult()) as chat:
            _, rows = self.execute(arguments(quick=False, engines=names))
        self.assertEqual([r["engine"] for r in rows if r["suite"] == "soak"], names)
        profiles = {(r["engine"], r["profile"]): call.args[1]
                    for r, call in zip(rows, chat.call_args_list, strict=True)}
        for name in names:
            self.assertEqual(profiles[name, "capability"], self.config["profiles"]["capability"] |
                             {"think": name != "gemma_nothink"})
            self.assertEqual(profiles[name, "recommended"], self.config["profiles"]["recommended"] |
                             {"top_k": 20 if name == "qwen" else 64})
            self.assertEqual(profiles[name, "speed"], self.config["profiles"]["speed"])
        self.assertEqual(json.dumps(self.config["profiles"]), original)

    def test_loops(self):
        self.items = [question("agent"), question("rsi")]
        def loop(item, chat, limit):
            self.assertEqual(limit, 8 if item["suite"] == "agent" else 3)
            for i in range(2):
                chat([{"role": "user", "content": "質問"}], tools=[])
            return dict(answer="最終", steps=[1, 2], tool_trace=[], status="ok")
        sys.modules["src.evaluators.agent_loop"] = SimpleNamespace(run_agent=loop)
        sys.modules["src.evaluators.rsi_loop"] = SimpleNamespace(run_rsi=loop)
        result = ChatResult()
        result.tokens.update(completion=10, cached=17)
        with patch.object(b.Ollama, "chat", return_value=result) as chat:
            _, rows = self.execute(arguments())
        for row in rows[2:]:
            self.assertEqual(row["answer"], "最終")
            self.assertTrue(row["cache_warning"])
            self.assertEqual(row["tokens"]["completion"], 20)
        for call in chat.call_args_list:
            self.assertTrue(call.args[0][0]["content"].startswith("[測定ID: "))

    @patch("src.monitoring.environment.command", return_value="")
    @patch("src.monitoring.environment.resident_and_footprint", side_effect=[(1, 20), (10, 2), None])
    def test_memory_same_instant(self, sample, command):
        mem = memory([123, 124])
        self.assertEqual(mem["proc_footprint_peak_mb"], 22)
        self.assertEqual(mem["proc_rss_peak_mb"], 11)
        self.assertEqual(mem["proc_mem_peak_mb"], 30)
        self.assertIsNone(memory([123])["proc_mem_peak_mb"])

    def test_soak_guard(self):
        self.items = [question("soak")]
        self.memory.return_value["free_pct_min"] = 4
        with patch.object(b.Ollama, "chat", return_value=ChatResult()) as chat:
            folder, rows = self.execute(arguments(quick=False))
        self.assertEqual(chat.call_count, 2)
        self.assertEqual(rows[-1]["error"], "空きメモリ不足")
        self.assertEqual(self.exit_code, b.PARTIAL_RUN)
        self.assertEqual(self.progress()["completed"], 0)
        self.assertIn("空きメモリ不足", (folder / "sessions.jsonl").read_text())
        limits = self.config["soak"]
        mem = dict(free_pct_min=5, swap_used_mb_after=6145)
        self.assertIsNone(danger(mem, "nominal", limits, 1))
        self.assertEqual(danger(mem, "nominal", limits, 0), "スワップ増加")
        self.assertEqual(danger(mem, "serious", limits, 1), "高温")

    def test_soak_monitor_failure_during_stream(self):
        server = http.LocalServer()
        server.setUp()
        self.addCleanup(server.doCleanups)
        server.lines = [json.dumps(dict(message=dict(content="途中"))) + "\n"] * 200
        server.delay = 0.05
        self.config["engines"]["gemma"]["url"] = server.ollama.url
        self.config.update(timeout_s=2, sample_s=0.01)
        self.config["warmup"]["count"] = 0
        self.items = [question("soak")]
        def monitor(pids):
            if server.requests and threading.current_thread() is not threading.main_thread():
                raise OSError("例外本文を保存しない")
            return self.memory.return_value
        def start(engine, context):
            engine.context = context
        self.memory.side_effect = monitor
        with patch.object(b.Ollama, "start", start):
            folder, rows = self.execute(arguments(quick=False))
        self.assertEqual(len(server.requests), 1)
        self.assertEqual(rows[0]["status"], "error")
        self.assertLess(rows[0]["client"]["total_s"], 1.5)
        self.assertEqual(rows[0]["error"], "監視失敗 (OSError)")
        self.assertEqual(self.progress()["retry_pending"], 1)
        self.assertEqual(self.exit_code, b.PARTIAL_RUN)
        events = list(b.history(folder / "sessions.jsonl"))
        self.assertEqual(events[-2]["event"], "soak_error")
        self.assertEqual(events[-2]["reason"], rows[0]["error"])
        b.Ollama.stop.assert_called_once()

    def test_soak_initial_pid_failure_prevents_request(self):
        self.items = [question("soak")]
        self.config["warmup"]["count"] = 0
        b.Ollama.pids.side_effect = RuntimeError("取得失敗")
        with patch.object(b.Ollama, "chat") as chat:
            _, rows = self.execute(arguments(quick=False))
        chat.assert_not_called()
        self.assertEqual(self.exit_code, b.PARTIAL_RUN)
        self.assertEqual(rows[0]["error"], "監視失敗 (RuntimeError)")
        self.assertIsNone(rows[0]["mem"]["proc_mem_peak_mb"])
        self.assertIsNone(rows[0]["mem"]["swap_used_mb_before"])

    def test_soak_interruption_and_new_windows(self):
        self.config["warmup"]["count"] = 0
        self.items = [question("soak", i) for i in range(3)]
        args = arguments(quick=False, suites=["soak"])
        with patch.object(b, "time", wraps=b.time) as clock, patch.object(b.Ollama, "chat") as chat:
            clock.monotonic.return_value = 0
            def run_at_times(times):
                def answer(*args):
                    clock.monotonic.return_value += next(times)
                    return ChatResult(client={"total_s": 1})
                return answer
            chat.side_effect = [ChatResult(client={"total_s": 700}), KeyboardInterrupt()]
            with self.assertRaises(KeyboardInterrupt):
                self.execute(args)
            args.resume = "latest"
            clock.monotonic.return_value = 86400
            chat.side_effect = run_at_times(iter([300, 300, 270, 30]))
            folder, rows = self.execute(args)
            self.assertEqual(self.exit_code, 0)
            self.assertEqual([r["soak_session"] for r in rows], [1, 2, 2, 2, 2])
            self.assertEqual([r["soak_elapsed_s"] for r in rows], [0, 0, 300, 600, 870])
            self.assertEqual([r["item_id"] for r in rows], ["soak-0", "soak-0", "soak-1", "soak-2", "soak-0"])
            self.assertEqual(len({r["key"] for r in rows}), len(rows))
            sessions = [r for r in b.history(folder / "sessions.jsonl") if "soak_session" in r]
            self.assertEqual([(r["event"], r["soak_session"]) for r in sessions],
                             [("soak_start", 1), ("soak_start", 2), ("soak_end", 2)])
            self.assertEqual(sessions[-1]["elapsed_s"], 900)
            chat.reset_mock()
            self.execute(args)
            chat.assert_not_called()

    def test_soak_error_is_retried(self):
        self.items = [question("soak")]
        self.config["warmup"]["count"] = 0
        self.config["soak"]["duration_s"] = 0.000001
        with patch.object(b.Ollama, "chat", return_value=ChatResult(status="error", error="接続失敗")) as chat:
            folder, _ = self.execute(arguments(quick=False))
            self.assertEqual(self.exit_code, b.PARTIAL_RUN)
            self.assertEqual(self.progress()["percent"], 0)
            chat.return_value = ChatResult()
            _, rows = self.execute(arguments(quick=False, resume=folder.name))
            self.assertEqual(self.exit_code, 0)
            self.assertEqual(self.progress()["percent"], 100)
            self.assertEqual([r["soak_session"] for r in rows], [1, 2])


class OptimizeTests(unittest.TestCase):
    def test_override(self):
        config = json.loads((b.ROOT / "config.json").read_text())
        before = json.dumps(config)
        for name, variant in json.loads((b.ROOT / "optimize.json").read_text()).items():
            with self.subTest(name=name):
                changed = b.override(config, variant["config"])
                self.assertEqual(json.dumps(config), before)
                self.assertEqual(changed["scoring"], config["scoring"])
                self.assertEqual(changed["engines"].keys(), config["engines"].keys())
                self.assertEqual(changed["engines"]["muse_on"]["type"], "muse")
                self.assertNotEqual(changed, config)
                self.assertLessEqual(set(variant["engines"]), config["engines"].keys())
        self.assertEqual(changed["serve_defaults"]["port"], config["serve_defaults"]["port"])

    def test_values(self):
        config = json.loads((b.ROOT / "config.json").read_text())
        variants = json.loads((b.ROOT / "optimize.json").read_text())
        value = lambda name: b.override(config, variants[name]["config"])
        self.assertEqual(value("kv_q4")["engines"]["muse_on"]["args"], ["--kv-storage", "q4_gs32_zpf16"])
        self.assertTrue(value("kv_q4")["engines"]["muse_on"]["dflash"])
        self.assertEqual(value("prefix4")["serve_defaults"]["prefix_cache_entries"], 4)
        self.assertEqual(value("effort_low")["profiles"]["capability"]["reasoning_effort"], "low")

    def test_wrong_engine(self):
        out = subprocess.run([sys.executable, "benchmark.py", "run", "--phase", "optimize:kv_q4",
                              "--engines", "gemma", "--suites", "speed"], cwd=b.ROOT, capture_output=True,
                             text=True, timeout=30)
        self.assertEqual(out.returncode, 2)
        self.assertIn("--engines muse_on", out.stderr)


class SafetyTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory(dir=b.ROOT / "tests")
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        config = json.loads((b.ROOT / "config.json").read_text())
        self.muse = b.Muse(self.root, config, "muse_on")
        self.ollama = b.Ollama(self.root, config, "gemma")
        argv = [str(self.root / ".venv/bin/muse-inference"), "serve", "--dflash"]
        self.command = "python " + " ".join(argv)
        write_json(self.muse.record, dict(pid=123, started="昨日", command=self.command, argv=argv,
                                         engine="muse_on", context=8192, url="http://127.0.0.1:8000"))

    @patch("src.engines.muse.os.kill")
    @patch("src.engines.muse.processes")
    def test_no_foreign_signal(self, ps, kill):
        for p in [Process(1, 123, "今日", self.command), Process(1, 123, "昨日", "別のコマンド"),
                  Process(1, 234, "昨日", self.command)]:
            ps.return_value = {123: p}
            with self.assertRaises(RuntimeError):
                self.muse.stop()
        kill.assert_not_called()
        ps.side_effect = [{123: Process(1, 123, "昨日", self.command), 124: Process(123, 123, "", "子")}, {}]
        self.muse.stop()
        kill.assert_called_once_with(123, b.signal.SIGTERM)
        self.assertFalse(self.muse.record.exists())

    @patch("src.engines.muse.os.kill")
    @patch("src.engines.muse.processes")
    def test_python_path_changes_after_exec(self, ps, kill):
        # 記録後に実行パスだけが .venv/bin/python から Python.app 内の本体へ変わる。
        moved = "/opt/homebrew/Python.app/Contents/MacOS/Python " + self.command.removeprefix("python ")
        ps.side_effect = [{123: Process(1, 123, "昨日", moved)}, {}]
        self.muse.stop()
        kill.assert_called_once_with(123, b.signal.SIGTERM)

    @patch("src.engines.muse.os.kill")
    @patch("src.engines.muse.processes")
    def test_orphan_and_pid_reuse(self, ps, kill):
        self.muse.defaults["poll_s"] = 0
        ps.side_effect = [
            {123: Process(1, 123, "昨日", self.command), 124: Process(123, 123, "昨日", "子"),
             125: Process(123, 123, "昨日", "子2")},
            {124: Process(1, 123, "昨日", "子"), 125: Process(1, 123, "今日", "子2")}, {}]
        self.muse.stop()
        self.assertEqual([c.args[0] for c in kill.call_args_list], [123, 124])

    def test_launch_and_health(self):
        server = http.LocalServer()
        server.setUp()
        self.addCleanup(server.doCleanups)
        server.routes = {"/health": {}, "/v1/models": {"data": [{"id": "glimmer_1_5"}]}}
        port = int(server.muse.url.rsplit(":", 1)[1])
        table = {}

        def launch(argv, **kwargs):
            table[123] = Process(1, 123, "今日", "python " + " ".join(argv))
            return SimpleNamespace(pid=123, poll=lambda: None)

        with patch("src.engines.muse.processes", return_value=table), \
                patch("src.engines.muse.free_port", return_value=port), \
                patch("src.engines.muse.subprocess.Popen", side_effect=launch) as popen:
            self.muse.start(16384)
        argv = popen.call_args.args[0]
        self.assertIn("--dflash", argv)
        self.assertNotIn("--kv-storage", argv)
        self.assertEqual(argv[argv.index("--context") + 1], "16384")
        self.assertEqual(popen.call_args.kwargs["env"]["HF_HUB_OFFLINE"], "1")
        self.assertEqual([r[0] for r in server.requests], ["/health", "/v1/models"])
        self.assertEqual(self.muse.model, "glimmer_1_5")

    def test_existing(self):
        with patch("src.engines.muse.processes", return_value={123: Process(1, 123, "昨日", self.command)}), \
                patch.object(self.muse, "ready", return_value=True), patch("src.engines.muse.subprocess.Popen") as popen:
            self.muse.start(8192)
            self.muse.name = "muse_off"
            with self.assertRaisesRegex(RuntimeError, "stop_muse"):
                self.muse.start(8192)
            popen.assert_not_called()

    def test_no_other_model_unload(self):
        with patch.object(self.ollama, "control", return_value={"models": [{"name": "other"}]}) as control:
            with self.assertRaises(RuntimeError):
                self.ollama.stop()
            control.assert_called_once_with("/api/ps")
        self.assertEqual(tree({2: Process(1, 1, "", ""), 3: Process(2, 1, "", ""),
                               4: Process(1, 1, "", "")}, {2}), [2, 3])

    @patch("src.engines.ollama.processes")
    def test_unload_configured_models(self, processes):
        config = self.ollama.config
        self.ollama.defaults["poll_s"] = 0
        gemma, qwen = self.ollama.model, "qwen4:35b-a3b-nvfp4"
        runner = {1: Process(0, 1, "", "ollama runner")}
        for loaded in ([qwen], [gemma, qwen], []):
            with self.subTest(loaded=loaded):
                pending = loaded.copy()
                sent = []
                def control(path, data=None):
                    if path == "/api/ps":
                        return {"models": [{"name": m} for m in pending]}
                    self.assertEqual(path, "/api/generate")
                    self.assertEqual(data, {"model": pending[0], "keep_alive": 0})
                    sent.append(pending.pop(0))
                processes.side_effect = [runner, {}]
                with patch.object(b.Ollama, "control", side_effect=control):
                    b.unload(self.root, config)
                self.assertEqual(sent, loaded)
                self.assertFalse(pending)
        config["engines"]["qwen"]["url"] = "http://127.0.0.1:9999"
        with patch.object(b.Ollama, "control", return_value={"models": [{"name": gemma}, {"name": qwen}]}) as api:
            with self.assertRaisesRegex(RuntimeError, "別のモデル"):
                b.unload(self.root, config)
            api.assert_called_once_with("/api/ps")

    def test_env_only_selected_fields(self):
        def fake_command(cmd, *args):
            if cmd == "system_profiler":
                return json.dumps({"SPDisplaysDataType": [{"sppci_cores": 10, "serial": "非公開の番号"}]})
            return ""
        with patch("src.monitoring.environment.command", side_effect=fake_command), \
                patch("src.monitoring.environment.thermal", return_value=None), \
                patch("src.engines.muse.model_info", return_value={}), \
                patch("src.monitoring.processes.processes", return_value={}), \
                patch.object(b.Ollama, "control", side_effect=[{"models": []}, {"version": "test"}, {"details": {}}] * 3):
            b.environment(self.root, self.ollama.config)
        content = (self.root / "results/environment.json").read_text()
        self.assertNotIn("非公開の番号", content)
        self.assertEqual(json.loads(content)["gpu_cores"], [10])
        self.assertEqual(json.loads(content)["qwen"]["model"], "qwen4:35b-a3b-nvfp4")

    def test_shell_from_another_directory(self):
        python = self.root / ".venv/bin/python"
        python.parent.mkdir(parents=True)
        python.write_text('#!/bin/bash\nset -eu\ntest "$PWD" = "$(dirname "$1")"\necho "$@"\n')
        python.chmod(0o755)
        for script, command in dict(start_muse="start muse_on", start_muse_no_dflash="start muse_off",
                                    stop_muse="stop", check_status="status", run_quick="run --quick",
                                    run_all="run").items():
            src = b.ROOT / (script + ".sh")
            subprocess.run(["bash", "-n", src], check=True)
            copy = self.root / src.name
            b.shutil.copy(src, copy)
            out = subprocess.check_output([copy], cwd=b.ROOT / "src", text=True)
            self.assertIn(f"{self.root}/benchmark.py {command}\n", out)
            if script == "run_all":
                self.assertIn("generate_report.py", out)
                self.assertNotIn("evaluate.py code-approve --all-listed", out)
                python.write_text('#!/bin/bash\necho "$@"\nif [[ $1 == */benchmark.py ]]; then exit "$CODE"; fi\n')
                for code in (1, 3):
                    result = subprocess.run([copy], cwd=b.ROOT / "src", text=True, capture_output=True,
                                            env={**os.environ, "CODE": str(code)})
                    self.assertEqual(result.returncode, code)
                    self.assertEqual("generate_report.py" in result.stdout, code == 3)

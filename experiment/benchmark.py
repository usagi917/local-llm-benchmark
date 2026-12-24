"""ローカル推論の計測と再開。採点・集計は別工程で行う。"""

import argparse
import fcntl
import http.client
import json
import os
import platform
import re
import shutil
import signal
import subprocess
import sys
import time
from collections import Counter
from contextlib import contextmanager
from datetime import datetime
from pathlib import Path

from src.engines.base import ResponseError
from src.engines.muse import Muse, muse_pids
from src.engines.ollama import Ollama
from src.metrics.trials import Trial, measure, now, schedule
from src.monitoring.environment import environment, physical_mb, thermal
from src.monitoring.processes import processes, write_json

ROOT = Path(__file__).resolve().parent
ENGINES = {"ollama": Ollama, "muse": Muse}
PARTIAL_RUN = 3  # run_all.sh はこの場合だけ、失敗を保持したまま集計に進む。


def append(path, row):
    with path.open("a", encoding="utf-8") as f:
        f.write(json.dumps(row, ensure_ascii=False, allow_nan=False) + "\n")
        f.flush()
        os.fsync(f.fileno())


def history(path):
    # 改行前で途切れた末尾だけを除去。途中の破損行は黙って飛ばさない。
    if path.exists():
        with path.open("rb+") as f:
            while line := f.readline():
                if not line.endswith(b"\n"):
                    f.truncate(f.tell() - len(line))
                    break
                yield json.loads(line)


def resolve_run(root, run_id, quick=False):
    runs = root / "results/runs"
    if run_id == "latest":
        candidates = []
        for raw in runs.glob("*/raw.jsonl"):
            path = raw.parent / "manifest.json"
            if not path.is_file():
                continue
            manifest = json.loads(path.read_text())
            if manifest.get("merged_from"):
                continue
            is_quick = manifest["quick"]
            if not quick or is_quick:
                candidates.append((not is_quick, raw.stat().st_mtime_ns, raw.parent))
        if not candidates:
            raise ValueError("再開できる測定がありません")
        return max(candidates)[2]
    if not re.fullmatch(r"[\w-]+", run_id):
        raise ValueError("測定 ID が不正です")
    return runs / run_id


def selected_engines(config, args, manifest):
    engines = config["engines"]
    if args.engines:
        if manifest["quick"] and any(engines[n].get("supplement") for n in args.engines):
            raise ValueError("簡易測定では補足構成を指定できません")
        return args.engines
    names = [n for n in manifest.get("engines", engines) if not engines[n].get("supplement")]
    if not names:
        raise ValueError("補足構成の測定には --engines を指定してください")
    return names


def override(base, changes):
    """optimize.json の変更点だけを、元の設定を書き換えずに重ねる。"""
    return base | {k: override(base[k], v) if isinstance(v, dict) and isinstance(base.get(k), dict) else v
                   for k, v in changes.items()}


def prepare(root, config, args):
    from src.evaluators.dataset import load_items, verify_frozen

    if args.suites:
        unknown = set(args.suites) - {"coding_repair"} - {q["suite"] for q in load_items(None)}
        if unknown:
            raise ValueError("不明なスイート " + ", ".join(sorted(unknown)))

    resume = args.resume or ("latest" if args.suites == ["coding_repair"] else None)
    if resume:
        folder = resolve_run(root, resume, args.quick)
        manifest = json.loads((folder / "manifest.json").read_text())
        if manifest.get("merged_from"):
            raise ValueError("統合した測定は再開できません。元の測定 ID を指定してください")
        if (manifest["config"] != config or (args.phase and manifest["phase"] != args.phase)
                or (args.quick and not manifest["quick"])):
            raise ValueError("測定条件が異なります。別の測定として開始してください")
    else:
        folder = resolve_run(root, datetime.now().strftime("%Y%m%d-%H%M%S-%f"))
        manifest = dict(schema=1, run_id=folder.name, started_at=now(), quick=args.quick,
                        phase=args.phase or "baseline", config=config,
                        suites=args.suites, python=platform.python_version(), macos=platform.mac_ver()[0],
                        physical_memory_mb=physical_mb(), models={})
    names = selected_engines(config, args, manifest)
    if not resume:
        manifest["engines"] = names
    if manifest["quick"] and set(args.suites or ()) & {"input_length", "soak"}:
        raise ValueError("簡易測定で実行できないスイートです")
    if not manifest["quick"]:
        ok, reason = verify_frozen(root)
        if not ok:
            raise ValueError(f"採点条件が未確定です。{reason}。evaluate.py freeze を確認してください")
        frozen = root / "results/frozen.json"
        if frozen.exists():
            snapshot = json.loads(frozen.read_text())
            if resume and manifest.get("frozen") != snapshot:
                raise ValueError("採点条件が開始時と異なります")
            manifest["frozen"] = snapshot
    if not resume:
        folder.mkdir(parents=True)
        write_json(folder / "manifest.json", manifest)
    return folder, manifest


def cool(config, seconds):
    time.sleep(seconds)
    deadline = time.monotonic() + config["thermal_wait_s"]
    while thermal() not in (None, "nominal") and time.monotonic() < deadline:
        time.sleep(config["serve_defaults"]["poll_s"])


def ollama_servers(root, config):
    seen = set()
    for name, settings in config["engines"].items():
        if settings["type"] == "ollama" and settings["url"] not in seen:
            seen.add(settings["url"])
            yield Ollama(root, config, name)


def unload(root, config):
    servers = list(ollama_servers(root, config))
    for server in servers:
        server.stop(wait_runners=server is servers[-1])


class Run:
    def __init__(self, root, config, folder, manifest):
        self.root, self.config, self.folder, self.manifest = root, config, folder, manifest
        self.raw = folder / "raw.jsonl"
        self.sessions = folder / "sessions.jsonl"
        self.latest = root / "results/benchmark_raw.jsonl"
        self.outcomes = {}
        self.warmups = {}
        self.warmup_errors = 0
        self.soak_sessions = {}
        self.soak_reps = {}
        for row in history(self.raw):
            name = row["engine"]
            if name not in manifest["models"] and row["suite"] != "warmup":
                raise ValueError(f"{name} の初回モデル情報がありません。再開できません")
            if row["suite"] == "warmup":
                self.warmups[name] = max(row["rep"], self.warmups.get(name, 0))
            elif row["suite"] == "soak":
                self.soak_reps[name] = max(row["rep"], self.soak_reps.get(name, 0))
                self.soak_sessions[name] = max(row.get("soak_session", 1), self.soak_sessions.get(name, 0))
            else:
                self.outcomes[row["key"]] = row["status"]
        for row in history(self.sessions):
            name = row["engine"]
            event = row["event"]
            if event in ("soak_start", "soak_end", "soak_error"):
                number = row.get("soak_session", 1)
                if number < self.soak_sessions.get(name, 0):
                    continue
                self.soak_sessions[name] = number
                key = ("soak", name)
                if event == "soak_end" and not row.get("reason"):
                    self.outcomes[key] = row.get("status", "ok")
                else:
                    self.outcomes[key] = "error"
        if not self.raw.exists():
            self.raw.touch()
        if not self.sessions.exists():
            self.sessions.touch()
        self.copied = False
        self.start = time.monotonic()
        self.switched = False

    def completed(self, key):
        return self.outcomes.get(key) in ("ok", "timeout")

    def progress(self):
        elapsed = time.monotonic() - self.start
        counts = Counter(self.outcomes.get(key) for key in self.keys)
        total = len(self.keys)
        count = counts["ok"] + counts["timeout"]
        completed = count - self.previous
        left = total - count
        eta = elapsed * left / completed if completed else (None if left else 0)
        pct = 100 * count / total if total else 0
        data = dict(run_id=self.folder.name, quick=self.manifest["quick"], completed=count,
                    ok=counts["ok"], timeout=counts["timeout"], retry_pending=counts["error"],
                    warmup_errors=self.warmup_errors, total=total, percent=pct,
                    elapsed_s=elapsed, remaining_s=eta)
        write_json(self.root / "run/progress.json", data)
        print(f"{count}/{total} ({pct:.1f}%) 成功 {counts['ok']} タイムアウト {counts['timeout']} "
              f"再試行待ち {counts['error']} 経過 {elapsed:.0f}秒 "
              f"残り {round(eta) if eta is not None else '未定'}秒", flush=True)

    def record(self, engine, trial, soak=None):
        row = measure(engine, trial, self.config, self.manifest, soak)
        if soak is not None:
            row.update(soak_session=soak["number"], soak_elapsed_s=soak["elapsed"])
        elif trial.suite == "warmup":
            self.warmup_errors += row["status"] == "error"
        else:
            self.outcomes[trial.key] = row["status"]
        append(self.raw, row)
        if self.copied:
            append(self.latest, row)
        else:
            shutil.copyfile(self.raw, self.latest)
            self.copied = True
        if row["status"] != "ok":
            log = self.root / "logs" / (self.folder.name + ".jsonl")
            log.parent.mkdir(exist_ok=True)
            append(log, {k: row[k] for k in ("started_at", "key", "status", "error")})
        return row

    @contextmanager
    def session(self, name, context, soak=False):
        config = self.config
        settings = config["engines"][name]
        engine = ENGINES[settings["type"]](self.root, config, name)

        def check_unloaded():
            if muse_pids(processes()):
                raise RuntimeError("Muse が起動中です。管理下のものは ./stop_muse.sh で停止してください")
            unload(self.root, config)

        check_unloaded()
        if soak or self.switched:
            timing = config["soak"] if soak else config["quick"] if self.manifest["quick"] else config
            cool(config, timing["cooldown_s"])
            check_unloaded()
        self.switched = True
        started = now()
        start = time.perf_counter()
        engine.start(context)
        try:
            # ウォームアップを含め、異なるモデルの行は一切追記しない。
            meta = dict(size_bytes=None, dflash_evidence=None, details=None)
            meta.update(engine.metadata())
            models = self.manifest["models"]
            if not meta.get("model_hash") or not meta.get("version"):
                raise RuntimeError(f"{name} のモデルハッシュまたはバージョンを取得できません")
            if name in models:
                if any(models[name].get(k) != meta.get(k) for k in ("model", "model_hash", "version")):
                    raise RuntimeError(f"{name} のモデルまたはバージョンが初回と異なります")
            else:
                models[name] = meta
                write_json(self.folder / "manifest.json", self.manifest)
            load_s = reported = None
            for i in range(config["warmup"]["count"]):
                rep = self.warmups.get(name, 0) + 1
                self.warmups[name] = rep
                trial = Trial(name, "speed", "warmup", dict(id="warmup", prompt=config["warmup"]["prompt"]), rep)
                row = self.record(engine, trial)
                if i == 0:
                    load_s = row["client"]["ttft_any_s"]
                    if load_s is not None and settings["type"] == "muse":
                        sent = getattr(engine, "sent_at", None)
                        load_s = load_s + sent - start if sent is not None else None
                    reported = row["server"]["load_s"]
            append(self.sessions, dict(event="start", started_at=started, engine=name, context=context,
                                       load_s=load_s, server_load_s=reported, metadata=meta))
            yield engine
        finally:
            engine.stop()
            append(self.sessions, dict(event="stop", engine=name, stopped_at=now()))

    def soak(self, name, items):
        config = self.config
        with self.session(name, config["serve_defaults"]["context"], True) as engine:
            number = self.soak_sessions.get(name, 0) + 1
            state = {"number": number}
            # rep は履歴全体で一意に保ち、出題順と時間はセッションごとにリセットする。
            rep = self.soak_reps.get(name, 0)
            info = dict(engine=name, soak_session=number)
            append(self.sessions, dict(event="soak_start", started_at=now(), **info))
            start = time.monotonic()
            elapsed = 0
            index = 0
            status = "ok"
            while elapsed < config["soak"]["duration_s"]:
                state["elapsed"] = elapsed
                item = items[index % len(items)]
                index += 1
                row = self.record(engine, Trial(name, "speed", "soak", item, rep + index), state)
                if row["status"] == "error":
                    append(self.sessions, dict(event="soak_error", stopped_at=now(),
                                               reason=row["error"], **info))
                    self.outcomes[("soak", name)] = "error"
                    return
                if row["status"] == "timeout":
                    status = "timeout"
                self.progress()
                elapsed = time.monotonic() - start
            append(self.sessions, dict(event="soak_end", stopped_at=now(),
                                       elapsed_s=elapsed, status=status, reason=None, **info))
            self.outcomes[("soak", name)] = status

    def execute(self, args):
        from src.evaluators.dataset import load_items

        names = selected_engines(self.config, args, self.manifest)
        suites = args.suites or self.manifest["suites"]
        normal = [s for s in suites if s != "coding_repair"] if suites else None
        items = load_items(normal) if normal != [] else []
        repairs = {}
        if suites and "coding_repair" in suites:
            from src.evaluators.coding import repair_items
            repairs = {n: repair_items(self.folder, n) for n in names}
        groups = list(schedule(self.config, names, items, self.manifest["quick"], repairs))
        soak = [q for q in items if q["suite"] == "soak"] if not self.manifest["quick"] else []
        self.keys = {t.key for _, _, group in groups for t in group}
        if soak:
            self.keys.update(("soak", name) for name in names)
        self.previous = sum(self.completed(key) for key in self.keys)
        self.progress()
        seen = set()
        for name, context, group in groups:
            pending = {t.key: t for t in group if not self.completed(t.key) and t.key not in seen}
            if pending:
                with self.session(name, context) as engine:
                    for trial in pending.values():
                        self.record(engine, trial)
                        seen.add(trial.key)
                        self.progress()
        if soak:
            for name in names:
                key = ("soak", name)
                if not self.completed(key):
                    self.soak(name, soak)
                    self.progress()
                    if not self.completed(key):
                        break
        if self.warmup_errors or "error" in self.outcomes.values():
            print("エラーが残っています。ログを確認して --resume で再開してください。", file=sys.stderr)
            return PARTIAL_RUN
        return 0


def interrupt(signum, frame):
    signal.signal(signal.SIGINT, signal.SIG_IGN)
    signal.signal(signal.SIGTERM, signal.SIG_IGN)
    raise KeyboardInterrupt


def status(root, config):
    progress = root / "run/progress.json"
    if progress.exists():
        print(progress.read_text())
    table = processes()
    muse = Muse(root, config, "muse_on")
    state = muse.identity(table)
    if state:
        muse.state, muse.url = state, state["url"]
        print(state["engine"], muse.url, muse.model if muse.ready() else "準備中")
    else:
        print("Muse", "管理外" if muse_pids(table) else "停止中")
    for server in ollama_servers(root, config):
        rows = server.control("/api/ps")["models"]
        print("Ollama", [m["name"] for m in rows])


def main():
    config = json.loads((ROOT / "config.json").read_text())
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(required=True, dest="cmd")
    run = sub.add_parser("run")
    run.add_argument("--suites", nargs="+")
    run.add_argument("--engines", nargs="+")
    run.add_argument("--phase", type=str)
    run.add_argument("--quick", action="store_true")
    run.add_argument("--resume")
    sub.add_parser("env")
    sub.add_parser("status")
    sub.add_parser("start").add_argument("name", choices=[n for n, s in config["engines"].items() if s["type"] == "muse"])
    sub.add_parser("stop")
    args = parser.parse_args()
    if args.cmd == "status":
        return status(ROOT, config)
    if args.cmd == "env":
        return environment(ROOT, config)
    (ROOT / "run").mkdir(exist_ok=True)
    with (ROOT / "run/lock").open("a") as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            raise RuntimeError("別の計測または起動・停止処理が進行中です") from None
        signal.signal(signal.SIGTERM, interrupt)
        signal.signal(signal.SIGINT, interrupt)
        if args.cmd == "stop":
            return Muse(ROOT, config, "muse_on").stop()
        if args.cmd == "start":
            engine = Muse(ROOT, config, args.name)
            if not engine.identity(processes()):
                unload(ROOT, config)
            engine.start(config["serve_defaults"]["context"])
            print(engine.url, engine.model)
            return
        if args.phase and not re.fullmatch(r"baseline|optimize:[\w.-]+", args.phase):
            parser.error("phase は baseline または optimize:名前 です")
        if args.phase and args.phase != "baseline":
            variants = json.loads((ROOT / "optimize.json").read_text())
            name = args.phase.removeprefix("optimize:")
            if name not in variants:
                parser.error(f"optimize.json に {name} がありません")
            config = override(config, variants[name]["config"])
        for field in ("engines", "suites"):
            values = getattr(args, field)
            if values:
                parts = [part for value in values for part in value.split(",") if part]
                if not parts or (field == "engines" and set(parts) - config["engines"].keys()):
                    parser.error(f"--{field} の指定を確認してください")
                setattr(args, field, list(dict.fromkeys(parts)))
        if args.phase and args.phase != "baseline" and args.engines != variants[name]["engines"]:
            parser.error(f"optimize:{name} は --engines {' '.join(variants[name]['engines'])} で測ってください")
        folder, manifest = prepare(ROOT, config, args)
        print("簡易測定 (quick)" if manifest["quick"] else "測定", folder.name, flush=True)
        guard = None
        if shutil.which("caffeinate"):
            guard = subprocess.Popen(["caffeinate", "-i", "-w", str(os.getpid())])
        try:
            return Run(ROOT, config, folder, manifest).execute(args)
        finally:
            if guard:
                guard.terminate()
                guard.wait()


if __name__ == "__main__":
    try:
        sys.exit(main())
    except KeyboardInterrupt:
        sys.exit("測定を中断しました")
    except (ValueError, RuntimeError, OSError, ResponseError, http.client.HTTPException, subprocess.SubprocessError) as exc:
        sys.exit(f"実行できませんでした。{exc}")

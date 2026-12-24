import threading
import time

from src.monitoring.environment import memory, thermal


def danger(mem, state, limits, initial):
    swap = mem["swap_used_mb_after"]
    if swap is not None and initial is not None and swap - initial > limits["swap_limit_mb"]:
        return "スワップ増加"
    if mem["free_pct_min"] is not None and mem["free_pct_min"] < limits["free_min_pct"]:
        return "空きメモリ不足"
    if state in ("serious", "critical"):
        return "高温"


class Sampler:
    def __init__(self, engine, config, soak=None):
        self.engine, self.config, self.soak = engine, config, soak
        self.mem = dict.fromkeys(("proc_footprint_peak_mb", "proc_rss_peak_mb", "proc_mem_peak_mb",
                                  "system_used_mb", "swap_used_mb_after", "free_pct_min"))
        self.done = threading.Event()
        self.thread = threading.Thread(target=self.run, daemon=True)
        self.reason = self.state = None

    def sample(self):
        if self.reason:
            return
        try:
            self.collect()
        except Exception as exc:
            # スレッド内の例外を握りつぶさず、本文を含み得る例外文は保存しない。
            self.reason = f"監視失敗 ({type(exc).__name__})"
            self.mem.setdefault("swap_used_mb_before", None)
            self.mem["swap_used_mb_after"] = None
        if self.reason:
            self.engine.cancel()

    def collect(self):
        sample = memory(self.engine.pids())
        self.state = thermal() if self.state not in ("serious", "critical") else self.state
        self.mem.setdefault("swap_used_mb_before", sample["swap_used_mb_after"])
        for key, value in sample.items():
            previous = self.mem.get(key)
            if key != "swap_used_mb_after" and previous is not None:
                choose = min if key == "free_pct_min" else max
                value = previous if value is None else choose(value, previous)
            self.mem[key] = value
        if self.soak is not None:
            initial = self.soak.setdefault("initial", self.mem["swap_used_mb_before"])
            self.reason = danger(self.mem, self.state, self.config["soak"], initial)

    def run(self):
        deadline = time.monotonic() + self.config["sample_s"]
        while not self.done.wait(max(0, deadline - time.monotonic())):
            self.sample()
            if self.reason:
                break
            deadline += self.config["sample_s"]

    def __enter__(self):
        self.sample()
        self.thread.start()
        return self

    def __exit__(self, *exc):
        self.done.set()
        self.thread.join()
        self.sample()
        if self.reason and self.soak is None and exc[0] is None:
            raise RuntimeError(self.reason)

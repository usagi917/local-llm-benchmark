"""macOS の非特権で読める値だけを記録する。"""

import ctypes as ct
import importlib.metadata
import json
import os
import platform
import re
import shutil
import subprocess
import sys
from functools import cache

from src.engines.base import ResponseError
from src.monitoring.processes import write_json


def command(*args):
    try:
        return subprocess.check_output(args, text=True, stderr=subprocess.DEVNULL, timeout=5).strip()
    except (OSError, subprocess.SubprocessError):
        return ""


@cache
def physical_mb():
    size = command("sysctl", "-n", "hw.memsize")
    if size.isdigit():
        return int(size) / 2**20
    match = re.search(r"system has (\d+)", command("memory_pressure", "-Q"))
    return int(match[1]) / 2**20 if match else None


def resident_and_footprint(pid):
    if sys.platform != "darwin":
        return None
    # rusage_info_v4 の先頭は UUID(16) + 7個の uint64_t + ri_phys_footprint。
    buf = (ct.c_uint64 * 128)()
    if ct.CDLL(None).proc_pid_rusage(pid, 4, ct.byref(buf)) == 0:
        return buf[8] / 2**20, buf[9] / 2**20


def memory(pids):
    samples = [resident_and_footprint(pid) for pid in pids]
    rss = footprint = combined = None
    if samples and None not in samples:
        rss = sum(r for r, _ in samples)
        footprint = sum(f for _, f in samples)
        # 先にプロセス別の大きい方を取り、同一時点の合計をピーク候補とする。
        combined = sum(max(pair) for pair in samples)
    vm = command("vm_stat")
    page = re.search(r"page size of (\d+)", vm)
    pages = {k: int(v) for k, v in re.findall(r"^([^:\n]+):\s*(\d+)", vm, re.M)}
    used = None
    if page and physical_mb() and {"Pages free", "Pages inactive"} <= pages.keys():
        used = physical_mb() - (pages["Pages free"] + pages["Pages inactive"]) * int(page[1]) / 2**20
    free = re.search(r"free percentage:\s*(\d+)%", command("memory_pressure", "-Q"))
    swap = re.search(r"used\s*=\s*([\d.]+)([KMGT])", command("sysctl", "vm.swapusage"))
    return dict(proc_footprint_peak_mb=footprint, proc_rss_peak_mb=rss, proc_mem_peak_mb=combined,
                system_used_mb=used, free_pct_min=int(free[1]) if free else None,
                swap_used_mb_after=float(swap[1]) * 1024 ** ("KMGT".index(swap[2]) - 1) if swap else None)


@cache
def objc():
    lib = ct.CDLL("/System/Library/Frameworks/Foundation.framework/Foundation")
    for fn in (lib.objc_getClass, lib.sel_registerName):
        fn.argtypes = [ct.c_char_p]
        fn.restype = ct.c_void_p
    lib.objc_msgSend.argtypes = [ct.c_void_p, ct.c_void_p]
    lib.objc_msgSend.restype = ct.c_void_p
    info = lib.objc_msgSend(lib.objc_getClass(b"NSProcessInfo"), lib.sel_registerName(b"processInfo"))
    return lib, info


def thermal():
    try:
        lib, info = objc()
        if info:
            state = lib.objc_msgSend(info, lib.sel_registerName(b"thermalState"))
            return ("nominal", "fair", "serious", "critical")[state or 0]
    except (OSError, AttributeError, IndexError):
        pass


def power():
    return next(iter(command("pmset", "-g", "batt").splitlines()), None)


def environment(root, config):
    from src.engines.muse import model_info
    from src.engines.ollama import Ollama
    from src.monitoring.processes import processes

    try:
        table = processes()
    except (OSError, subprocess.SubprocessError, RuntimeError):
        table = {}
    machine = command("system_profiler", "SPDisplaysDataType", "-json")
    displays = json.loads(machine or "{}").get("SPDisplaysDataType", [])
    ports = command("lsof", "-nP", "-iTCP", "-sTCP:LISTEN", "-Fn")
    data = dict(macos=platform.mac_ver()[0], arch=platform.machine(), cpu=command("sysctl", "-n", "machdep.cpu.brand_string") or None,
                cpu_cores=os.cpu_count(), gpu_cores=[g.get("sppci_cores") for g in displays], gpu_usage=None,
                physical_memory_mb=physical_mb(), memory=memory([]), disk_free_bytes=shutil.disk_usage(root).free,
                python=platform.python_version(), uv=command("uv", "--version") or None, brew=bool(shutil.which("brew")),
                power=power(), thermal=thermal(), pmset=command("pmset", "-g", "therm") or None,
                ports=sorted(set(map(int, re.findall(r"^n.*:(\d+)$", ports, re.M)))) if ports else None,
                muse=dict(model_info(), cache=config["serve_defaults"]["cache"],
                          version=importlib.metadata.version("muse-inference")))
    for name, settings in config["engines"].items():
        if settings["type"] == "ollama":
            engine = Ollama(root, config, name)
            try:
                models = engine.control("/api/tags")["models"]
                row = next((m for m in models if m["name"] == engine.model), {})
                data[name] = dict(version=engine.control("/api/version")["version"], model=engine.model,
                                  models=[m["name"] for m in models], details=engine.control("/api/show", {"model": engine.model}).get("details"),
                                  model_hash=row.get("digest"), size_bytes=row.get("size"),
                                  storage=os.environ.get("OLLAMA_MODELS", "~/.ollama/models"),
                                  backend="mlx" if any("mlx" in p.command.lower() and "ollama runner" in p.command.lower()
                                                       for p in table.values()) else None)
            except (OSError, ResponseError):
                data[name] = None
    write_json(root / "results/environment.json", data)

import json
import os
import subprocess
import time
from dataclasses import dataclass


@dataclass(frozen=True)
class Process:
    parent: int
    group: int
    started: str
    command: str


def processes():
    data = subprocess.check_output(
        ["ps", "-axww", "-o", "pid=", "-o", "ppid=", "-o", "pgid=", "-o", "lstart=", "-o", "command="],
        env={**os.environ, "LC_ALL": "C"}, text=True, errors="replace")
    table = {}
    for line in data.splitlines():
        fields = line.split(None, 8)
        if len(fields) == 9:
            pid, parent, group = map(int, fields[:3])
            table[pid] = Process(parent, group, " ".join(fields[3:8]), fields[8])
    if os.getpid() not in table:
        raise RuntimeError("プロセス一覧が取得できません")
    return table


def tree(table, roots):
    found = set(roots)
    while more := {pid for pid, p in table.items() if p.parent in found} - found:
        found.update(more)
    return sorted(found)


def wait_until(test, timeout, poll, description):
    deadline = time.monotonic() + timeout
    while not test():
        if time.monotonic() >= deadline:
            raise TimeoutError(description)
        time.sleep(poll)


def write_json(path, obj):
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(obj, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    tmp.replace(path)

"""コードの匿名書き出しと承認、隔離した隠しテスト、再提出の準備。"""
import _sqlite3
import hashlib
import io
import json
import re
import resource
import shutil
import signal
import subprocess
import sys
import tempfile
import time
from pathlib import Path

from .dataset import load_items


def read_rows(path):
    if path.exists():
        with path.open(encoding="utf-8") as stream:
            for line in stream:
                if line.strip():
                    yield json.loads(line)


def code_bytes(answer):
    match = re.fullmatch(r"\s*\x60{3}[\w+-]*[ \t]*\r?\n(.*?)\r?\n\x60{3}\s*", answer, re.S)
    return (match[1] if match else answer).encode()


def digest(code):
    return hashlib.sha256(code).hexdigest()


def export_code(run_dir, entries):
    folder = run_dir / "code_review"
    folder.mkdir(exist_ok=True)
    listed = set()
    for item, row in entries:
        if row["status"] != "ok" or item["suite"] not in ("coding", "coding_repair"):
            continue
        code = code_bytes(row["answer"])
        name = f"{digest(code)}.{item['language']}"
        path = folder / name
        if not path.exists():
            path.write_bytes(code)
        if path.is_symlink() or path.read_bytes() != code:
            raise ValueError("レビュー対象の内容が一致しません")
        listed.add(name)
    (run_dir / "code_list.json").write_text(json.dumps(sorted(listed)))
    return sorted(listed)


def approve(run_dir, hashes, all_listed=False):
    listed = json.loads((run_dir / "code_list.json").read_text())
    wanted = {Path(n).stem for n in listed} if all_listed else set(hashes)
    if not wanted or not wanted <= {Path(n).stem for n in listed}:
        raise ValueError("書き出し済みのSHA-256を指定してください")
    path = run_dir / "approved.json"
    approved = set(json.loads(path.read_text())) if path.exists() else set()
    for name in listed:
        if Path(name).stem in wanted:
            target = run_dir / "code_review" / name
            if (not re.fullmatch(r"[0-9a-f]{64}\.(py|ts|sql)", name) or target.is_symlink()
                    or digest(target.read_bytes()) != target.stem):
                raise ValueError("確認用コードが変更されています")
            approved.add(name)
    path.write_text(json.dumps(sorted(approved)))


def base_id(item_id):
    return item_id.split("-repair-")[0]


def repair_items(run_dir, engine) -> list[dict]:
    run_dir = Path(run_dir)
    scores = {s["key"]: s for s in read_rows(run_dir / "scores.jsonl")}
    attempts = {}
    for row in read_rows(run_dir / "raw.jsonl"):
        if (row["engine"] == engine and row["suite"] in ("coding", "coding_repair")
                and row["profile"] == "capability"):
            attempts[row["item_id"]] = row
    items = []
    for item in load_items(["coding"]):
        previous = item["id"]
        for n in (1, 2):
            row = attempts.get(previous)
            if not row or row["status"] != "ok":
                break
            metrics = scores.get(row["key"], {}).get("metrics", {})
            if metrics.get("passed") is not False:
                break
            current = f"{item['id']}-repair-{n}"
            if current not in attempts or attempts[current]["status"] == "error":
                prompt = (f"{item['prompt']}\n前回のコード：\n{row['answer']}\n"
                          f"失敗したテスト：\n{metrics['failures']}\n修正したコード全文を返してください。")
                items.append({**item, "id": current, "suite": "coding_repair", "prompt": prompt})
                break
            previous = current
    return items


# 正解値は子プロセスに渡さず親側で照合する。
_PY_TEST = """
import json, sqlite3, sys
fn, inputs = json.load(sys.stdin)
src = open('answer.py' if fn else 'answer.sql', encoding='utf-8').read()
if fn:
    ns = {}
    exec(compile(src, 'answer.py', 'exec'), ns)
    run = ns[fn]
else:
    def run(rows):
        db = sqlite3.connect(':memory:')
        db.execute('CREATE TABLE sales(team TEXT, amount INTEGER)')
        db.executemany('INSERT INTO sales VALUES (?, ?)', rows)
        db.execute('PRAGMA query_only = ON')
        return db.execute(src).fetchall()
for args in inputs:
    try:
        print(json.dumps({'value': run(*args) if fn else run(args)}, allow_nan=False))
    except Exception as e:
        print(json.dumps({'error': type(e).__name__ + ': ' + str(e)[:200]}))
"""
_TS_TEST = """
import * as solution from './answer.mts';
import {readFileSync} from 'node:fs';
const [fn, inputs] = JSON.parse(readFileSync(0, 'utf8'));
for (const args of inputs) {
  try { console.log(JSON.stringify({value:solution[fn](...args)})); }
  catch (e) { console.log(JSON.stringify({error:String(e).slice(0,200)})); }
}
"""


def compiler_path():
    # pnpm のシェルラッパーは実行せず、対応する TypeScript 本体だけを許可する。
    tsc = Path(shutil.which("tsc") or "").resolve()
    if tsc.parent.name == "bin" and (tsc.parent.parent / "lib/tsc.js").is_file():
        return tsc
    if tsc.is_file():
        match = re.search(r'\$basedir/([^"\n]+/typescript/bin/tsc)"', tsc.read_text())
        if match and (tsc.parent / match[1]).is_file():
            return (tsc.parent / match[1]).resolve()
    raise OSError("tsc が見つかりません")


def policy(folder, exe, libraries):
    reads = ["/System/Library", "/usr/lib", "/usr/share/icu", "/private/var/db/dyld", folder, *libraries]
    rules = " ".join(f"(subpath {json.dumps(str(p), ensure_ascii=False)})" for p in reads)
    executable = json.dumps(str(exe), ensure_ascii=False)
    work = json.dumps(str(folder), ensure_ascii=False)
    # 処理系のパス解決用に親ディレクトリ自体の属性だけを読めるようにする。
    parents = {p for path in [folder, exe, *libraries] for p in path.parents}
    attrs = " ".join(f"(literal {json.dumps(str(p), ensure_ascii=False)})" for p in sorted(parents))
    return f"""(version 1)
(deny default)
(deny network*)
(allow process-exec (literal {executable}))
(allow sysctl-read)
(allow file-read-metadata {attrs})
(allow file-read* (literal "/"))
(allow file-read* file-map-executable (literal {executable}) (literal "/dev/null") (literal "/dev/urandom") {rules})
(allow file-write* (subpath {work}))
"""


def limits():
    resource.setrlimit(resource.RLIMIT_CPU, (10, 10))
    resource.setrlimit(resource.RLIMIT_FSIZE, (65536, 65536))
    resource.setrlimit(resource.RLIMIT_NOFILE, (64, 64))
    resource.setrlimit(resource.RLIMIT_CORE, (0, 0))


def isolated(folder, exe, libraries, args, payload, deadline):
    sandbox = shutil.which("sandbox-exec")
    if not sandbox:
        raise OSError("sandbox-exec がありません")
    command = [sandbox, "-p", policy(folder, exe, libraries), str(exe), *args]
    env = {"HOME": str(folder), "TMPDIR": str(folder), "LC_ALL": "C", "TZ": "UTC"}
    with tempfile.TemporaryFile(dir=folder) as log:
        proc = subprocess.run(command, input=payload, cwd=folder, env=env, stdout=log, stderr=log,
                              preexec_fn=limits, timeout=max(0, deadline - time.monotonic()))
        log.seek(0)
        output = log.read(65536).decode(errors="replace")
    # dyld が隔離下で起動できないと無出力で SIGABRT になる。回答の不正解とは区別する。
    if ((proc.returncode == -signal.SIGABRT and not output) or "sandbox-exec:" in output or "dyld[" in output or "Operation not permitted" in output
            or "Fatal Python error:" in output):
        raise OSError(output[:300])
    return proc.returncode, output


def execute(item, code, folder):
    lang = item["language"]
    fn = item["reference"]["function"]
    cases = item["reference"]["cases"]
    payload = json.dumps([fn, [args for args, _ in cases]]).encode()
    deadline = time.monotonic() + 10
    failures = []
    passed = 0
    (folder / f"answer.{lang}").write_bytes(code)
    if lang == "ts":
        node = shutil.which("node")
        if not node:
            raise OSError("node がありません")
        exe = Path(node).resolve()
        tsc = compiler_path()
        rc, output = isolated(folder, exe, [tsc.parent.parent],
                              [str(tsc), "--noEmit", "--strict", "--target", "es2022",
                               "--module", "esnext", "answer.ts"], b"", deadline)
        if not rc:
            (folder / "answer.ts").rename(folder / "answer.mts")
            rc, output = isolated(folder, exe, [], ["--disable-warning=ExperimentalWarning",
                                                    "--input-type=module", "-e", _TS_TEST], payload, deadline)
    else:
        exe = Path(sys._base_executable).resolve()
        prefix = Path(sys.base_prefix).resolve()
        # macOS の framework 版 python は Python.app 内の本体を起動し直すため、本体を直接使う。
        app = prefix / "Resources/Python.app/Contents/MacOS/Python"
        exe = app if app.is_file() else exe
        libraries = [prefix]
        # _sqlite3 が参照する共有ライブラリ（Homebrew 版など）だけを追加で許可する。
        linked = subprocess.run(["/usr/bin/otool", "-L", _sqlite3.__file__], capture_output=True, text=True).stdout
        for name in re.findall(r"^\s+(/\S*libsqlite3\S*\.dylib)", linked, re.M):
            libraries.extend([Path(name), Path(name).resolve().parent])
        rc, output = isolated(folder, exe, libraries,
                              ["-I", "-B", "-S", "-X", "utf8", "-c", _PY_TEST], payload, deadline)
    compiled = not rc
    lines = [line.rstrip("\r\n") for line in io.StringIO(output)]
    if rc or len(lines) != len(cases):
        failures.append(output[:800] or f"異常終了 ({rc})")
    else:
        for n, (line, (_, expected)) in enumerate(zip(lines, cases), 1):
            try:
                actual = json.loads(line)
            except (ValueError, RecursionError):
                actual = {}
            if isinstance(actual, dict) and "value" in actual and equal(actual["value"], expected):
                passed += 1
            else:
                failures.append(f"テスト{n} 不一致：{line[:240]}")
                if lang == "sql" and "OperationalError" in line:
                    compiled = False
    api_error = bool(re.search(r"NameError|AttributeError|ReferenceError|ModuleNotFoundError|"
                               r"no such function|TS2304|TS2339|is not a function", output))
    return {"compiled": compiled, "passed": passed == len(cases), "test_pass_rate": passed / len(cases),
            "api_error": api_error, "failures": "\n".join(failures)}


def equal(value, expected):
    if isinstance(value, dict) and isinstance(expected, dict):
        return value.keys() == expected.keys() and all(equal(value[k], v) for k, v in expected.items())
    if isinstance(value, list) and isinstance(expected, list):
        return len(value) == len(expected) and all(equal(a, b) for a, b in zip(value, expected))
    return value == expected and isinstance(value, bool) == isinstance(expected, bool)


def code_metrics(run_dir, item, answer):
    code = code_bytes(answer)
    name = f"{digest(code)}.{item['language']}"
    path = run_dir / "approved.json"
    review = run_dir / "code_review" / name
    if not (path.exists() and name in json.loads(path.read_text()) and review.is_file()
            and not review.is_symlink() and review.read_bytes() == code):
        return {"reason": "静的評価のみ（未承認または内容不一致）"}
    try:
        with tempfile.TemporaryDirectory(dir=run_dir) as tmp:
            return execute(item, code, Path(tmp).resolve())
    except subprocess.TimeoutExpired:
        return {"compiled": None, "passed": False, "test_pass_rate": 0,
                "api_error": None, "failures": "制限時間超過"}
    except (OSError, subprocess.SubprocessError) as exc:
        return {"reason": f"静的評価のみ（{exc}）"}

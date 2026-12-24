"""同じ条件で別々に測定した構成を、採点・比較用の新しい測定にまとめる。"""

import argparse
import json
import re
from datetime import datetime
from pathlib import Path
from tempfile import TemporaryDirectory

from src.evaluators.coding import digest, read_rows
from src.monitoring.processes import write_json

ROOT = Path(__file__).resolve().parent


def source(runs, run_id):
    folder = runs / run_id
    if (not re.fullmatch(r"[\w-]+", run_id) or folder.is_symlink()
            or not (folder / "manifest.json").is_file() or not (folder / "raw.jsonl").is_file()):
        raise ValueError(f"測定が見つかりません（{run_id}）")
    manifest = json.loads((folder / "manifest.json").read_text())
    if manifest["quick"]:
        raise ValueError(f"簡易測定（quick）は統合できません（{run_id}）")
    if not manifest.get("frozen"):
        raise ValueError(f"frozen がありません（{run_id}）")
    return folder, manifest


def common(config):
    return {k: v for k, v in config.items() if k not in ("engines", "capability_order")}


def combine(sources, run_id):
    first = sources[0][1]
    engines, models, settings = [], {}, {}
    for folder, manifest in sources:
        # 凍結の日時は違ってよい。内容のハッシュだけを比べる。
        if manifest["frozen"]["sha256"] != first["frozen"]["sha256"]:
            raise ValueError(f"frozen が一致しません（{folder.name}）")
        for key in ("phase", "macos", "physical_memory_mb"):
            if manifest[key] != first[key]:
                raise ValueError(f"{key} が一致しません（{folder.name}）")
        config = manifest["config"]
        if common(config) != common(first["config"]):
            raise ValueError(f"config の共通設定が一致しません（{folder.name}）")
        # 各測定の設定には未使用の構成も含まれる。実際に使用した側の設定を優先する。
        for name, value in config["engines"].items():
            settings.setdefault(name, value)
        for name in manifest["engines"]:
            if name in engines:
                raise ValueError(f"構成が重複しています（{name}）")
            engines.append(name)
            settings[name] = config["engines"][name]
        models.update(manifest["models"])
    return dict(first, run_id=run_id, merged_from=[p.name for p, _ in sources],
                engines=engines, models=models, config=dict(first["config"], engines=settings))


def concatenate(sources, target):
    keys = set()
    for name in ("raw.jsonl", "sessions.jsonl"):
        with (target / name).open("wb") as output:
            for folder, _ in sources:
                # 再試行（error → ok）は同じ測定の中で同じキーになる。測定間の衝突だけを拒否する。
                own = set()
                with (folder / name).open("rb") as stream:
                    for line in stream:
                        row = json.loads(line) if line.strip() else None
                        if row is not None and name == "raw.jsonl":
                            key = row["key"]
                            if key in keys:
                                raise ValueError(f"raw のキーが重複しています（{key}）")
                            own.add(key)
                        output.write(line if line.endswith(b"\n") else line + b"\n")
                keys |= own
    with (target / "scores.jsonl").open("w", encoding="utf-8") as output:
        for folder, _ in sources:
            for score in read_rows(folder / "scores.jsonl"):
                # 主観点を含む合計は再採点まで欠測。修正回数・実行結果は残す。
                if score.get("judge") is not None:
                    score.update(judge=None, score=None)
                print(json.dumps(score, ensure_ascii=False, allow_nan=False), file=output)


def reviews(sources, target):
    review = target / "code_review"
    review.mkdir()
    approved = set()
    listed = set()
    for folder, _ in sources:
        path = folder / "approved.json"
        names = set(json.loads(path.read_text())) if path.exists() else set()
        path = folder / "code_list.json"
        files = set(json.loads(path.read_text())) if path.exists() else set()
        for name in names | files:
            path = folder / "code_review" / name
            if (not re.fullmatch(r"[0-9a-f]{64}\.(py|ts|sql)", name)
                    or path.is_symlink() or not path.is_file()
                    or digest(code := path.read_bytes()) != path.stem):
                raise ValueError(f"確認用コードが一致しません（{folder.name}、{name}）")
            (review / name).write_bytes(code)
        approved.update(names)
        listed.update(files)
    write_json(target / "approved.json", sorted(approved))
    write_json(target / "code_list.json", sorted(listed))


def merge(root, run_ids):
    if len(run_ids) < 2:
        raise ValueError("測定 ID を2つ以上指定してください")
    runs = root / "results/runs"
    sources = [source(runs, name) for name in run_ids]
    target = runs / datetime.now().strftime("%Y%m%d-%H%M%S-%f-merged")
    manifest = combine(sources, target.name)
    # 完成するまで履歴や latest の候補に入れない。
    with TemporaryDirectory(dir=runs.parent) as tmp:
        staging = Path(tmp) / target.name
        staging.mkdir()
        concatenate(sources, staging)
        reviews(sources, staging)
        write_json(staging / "manifest.json", manifest)
        if target.exists():
            raise ValueError(f"測定 ID が既に存在します（{target.name}）")
        staging.rename(target)
    return target


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("run_ids", metavar="run_id", nargs="+")
    args = parser.parse_args()
    try:
        print(merge(ROOT, args.run_ids).name)
    except (ValueError, OSError, KeyError, TypeError) as error:
        parser.error(f"統合できませんでした。{error}")

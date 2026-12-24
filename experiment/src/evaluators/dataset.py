"""設問の読み込み、公開部分だけの描画、採点条件の固定。"""
import hashlib
import json
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]


def load_items(suites: list[str] | None = None) -> list[dict]:
    items = []
    for path in sorted((ROOT / "datasets").glob("*.jsonl")):
        with path.open(encoding="utf-8") as stream:
            for line in stream:
                item = json.loads(line)
                if suites is None or item["suite"] in suites:
                    items.append(item)
    return items


def render_messages(item, nonce: str) -> list[dict]:
    system = item.get("system") or (ROOT / "prompts/system.txt").read_text().strip()
    prompt = item["prompt"]
    if item.get("doc_ids"):
        docs = [(ROOT / "datasets/docs" / f"{name}.md").read_text() for name in item["doc_ids"]]
        prompt = "\n\n".join([*docs, prompt])
    return [{"role": "system", "content": f"[測定ID: {nonce}]\n{system}" if nonce else system},
            {"role": "user", "content": prompt}]


def hashes(root):
    paths = [root / "evaluate.py"]
    for folder in ("datasets", "prompts", "src/evaluators"):
        paths.extend(p for p in (root / folder).rglob("*")
                     if p.is_file() and "__pycache__" not in p.parts and p.name != ".DS_Store")
    scoring = json.loads((root / "config.json").read_text())["scoring"]
    values = {str(p.relative_to(root)): hashlib.sha256(p.read_bytes()).hexdigest()
              for p in sorted(paths)}
    values["config.json#scoring"] = hashlib.sha256(json.dumps(scoring, sort_keys=True).encode()).hexdigest()
    return values


def freeze(root=ROOT):
    path = root / "results/frozen.json"
    data = {"timestamp": datetime.now(timezone.utc).isoformat(), "sha256": hashes(root)}
    path.parent.mkdir(exist_ok=True)
    path.write_text(json.dumps(data, indent=2) + "\n")


def verify_frozen(project_root) -> tuple[bool, str]:
    root = Path(project_root)
    try:
        saved = json.loads((root / "results/frozen.json").read_text())["sha256"]
        if saved == hashes(root):
            return True, "採点条件は固定時と一致"
    except (OSError, KeyError, ValueError, TypeError):
        return False, "固定情報または採点設定を読み込めません"
    return False, "固定後に採点条件が変わりました"

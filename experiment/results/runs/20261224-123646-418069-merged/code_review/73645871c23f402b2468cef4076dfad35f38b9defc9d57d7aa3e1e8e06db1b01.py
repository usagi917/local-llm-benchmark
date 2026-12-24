import json


def latest(text: str) -> list[str]:
    """JSON配列文字列を受け、idごとの最後のオブジェクトのnameを最終出現順に返す。

    - id が文字列のオブジェクトのみを対象にする。
    - 同一 id は最後の出現位置のオブジェクトを採用する。
    - 採用されたオブジェクトの name が文字列でない／欠落している id は出力しない。
    - 空文字列の id・name は有効として扱う。
    """
    items = json.loads(text)
    if not isinstance(items, list):
        raise ValueError("text must be a JSON array")

    last_position: dict[str, int] = {}
    last_name: dict[str, object] = {}

    for position, item in enumerate(items):
        if not isinstance(item, dict):
            continue
        key = item.get("id")
        if not isinstance(key, str):
            continue
        last_position[key] = position
        last_name[key] = item.get("name")

    ordered_ids = sorted(last_position, key=last_position.__getitem__)
    return [last_name[key] for key in ordered_ids if isinstance(last_name[key], str)]
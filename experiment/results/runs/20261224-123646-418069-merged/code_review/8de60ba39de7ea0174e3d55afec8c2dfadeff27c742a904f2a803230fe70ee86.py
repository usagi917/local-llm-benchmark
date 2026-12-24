import json

def latest(text):
    try:
        data = json.loads(text)
    except Exception:
        return []
    if not isinstance(data, list):
        return []
    last = {}
    for idx, item in enumerate(data):
        if not isinstance(item, dict):
            continue
        id_val = item.get("id")
        if not isinstance(id_val, str):
            continue
        last[id_val] = (idx, item)
    result = []
    for _, item in sorted(last.values(), key=lambda x: x[0]):
        name = item.get("name")
        if isinstance(name, str):
            result.append(name)
    return result
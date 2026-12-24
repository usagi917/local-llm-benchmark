import json


def latest(text):
    try:
        data = json.loads(text)
    except (TypeError, ValueError):
        return []

    if not isinstance(data, list):
        return []

    last = {}
    for index, item in enumerate(data):
        if not isinstance(item, dict):
            continue
        id_value = item.get("id")
        if not isinstance(id_value, str):
            continue
        last[id_value] = (index, item.get("name"))

    result = []
    for _, (_, name) in sorted(last.items(), key=lambda kv: kv[1][0]):
        if isinstance(name, str):
            result.append(name)
    return result
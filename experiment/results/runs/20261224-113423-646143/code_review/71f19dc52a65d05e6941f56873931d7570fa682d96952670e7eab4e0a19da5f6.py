import json

def latest(text):
    if not text:
        return []
    try:
        data = json.loads(text)
        if not isinstance(data, list):
            return []
    except (json.JSONDecodeError, TypeError):
        return []

    last_occurrence = {}
    # 順序を維持するため、出現順にIDを記録
    order = []
    seen_ids = set()

    for item in data:
        if isinstance(item, dict) and "id" in item and isinstance(item["id"], str):
            item_id = item["id"]
            if item_id not in seen_ids:
                order.append(item_id)
                seen_ids.add(item_id)
            last_occurrence[item_id] = item

    result = []
    for item_id in order:
        item = last_occurrence[item_id]
        name = item.get("name")
        if isinstance(name, str):
            result.append(name)
            
    return result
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

    seen_ids = set()
    result = []
    
    # 最後の出現位置を保持する辞書
    last_occurrence = {}
    
    for item in data:
        if isinstance(item, dict) and "id" in item and isinstance(item["id"], str):
            item_id = item["id"]
            last_occurrence[item_id] = item
            
    for item_id, item in last_occurrence.items():
        name = item.get("name")
        if isinstance(name, str):
            result.append(name)
            
    return result
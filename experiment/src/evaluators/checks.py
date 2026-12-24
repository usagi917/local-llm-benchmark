"""テキストはNFKC後に両端の空白を除去、行内の連続空白を半角1個にする。
改行は保持。文字数は正規化前の両端空白を除いた文字数。
exact・choice・不明判定では外側の引用符・強調・末尾句点を除く。数値単独の比較だけ
3桁区切りのカンマを許す。JSONは外側の空白と単独フェンス以外は変換しない。
"""
import json
import math
import re
import unicodedata
from decimal import Decimal
from statistics import mean


def norm(value):
    return "\n".join(" ".join(line.split()) for line in
                     unicodedata.normalize("NFKC", value).strip().splitlines())


def unique_object(pairs):
    if len(dict(pairs)) != len(pairs):
        raise ValueError("キー重複")
    return dict(pairs)


def finite(value):
    number = float(value)
    if not math.isfinite(number):
        raise ValueError("範囲外")
    return number


def parse_json(answer):
    text = answer.strip()
    fence = re.fullmatch(r"\x60{3}(?:json)?\s*([\s\S]*?)\x60{3}", text, re.I)
    if fence:
        text = fence[1]
    decoder = json.JSONDecoder(object_pairs_hook=unique_object, parse_constant=finite, parse_float=finite)
    try:
        obj = decoder.decode(text)
        return obj, {"json_valid": True, "raw_valid": not fence, "fence": bool(fence), "explanation": False}
    except (ValueError, RecursionError):
        explanation = bool(text and not text.startswith(("{", "[")))
        if text.startswith(("{", "[")):
            try:
                _, end = decoder.raw_decode(text)
                explanation = bool(text[end:].strip())
            except (ValueError, RecursionError):
                pass
        return None, {"json_valid": False, "raw_valid": False, "fence": bool(fence),
                      "explanation": explanation and not fence}


def schema_matches(obj, schema):
    types = {"object": (dict,), "string": (str,), "integer": (int,), "null": (type(None),),
             "boolean": (bool,), "number": (int, float), "array": (list,)}
    kind = schema["type"]
    if not any(type(obj) in types[t] for t in (kind if isinstance(kind, list) else [kind])):
        return False
    if isinstance(obj, str) and "pattern" in schema and not re.search(schema["pattern"], obj):
        return False
    if isinstance(obj, list) and "items" in schema:
        if not schema.get("minItems", 0) <= len(obj) <= schema.get("maxItems", len(obj)):
            return False
        return all(schema_matches(v, schema["items"]) for v in obj)
    if isinstance(obj, dict):
        props = schema.get("properties", {})
        if not set(schema.get("required", [])) <= obj.keys():
            return False
        return all(schema_matches(v, props[k]) if k in props else schema.get("additionalProperties", True)
                   for k, v in obj.items())
    return True


def leaves(value, path=(), schema=None):
    """配列位置も含むパスで照合し、欠落と明示的なnullを区別する。"""
    schema = schema or {}
    if isinstance(value, dict):
        for k, v in value.items():
            yield from leaves(v, path + (k,), schema.get("properties", {}).get(k))
    elif isinstance(value, list):
        for i, v in enumerate(value):
            yield from leaves(v, path + (i,), schema.get("items"))
    else:
        yield path, value, schema


def label(path):
    return "".join(f"[{k}]" if isinstance(k, int) else ("." if i else "") + k
                   for i, k in enumerate(path))


def fields(obj, expected):
    actual = {p: v for p, v, _ in leaves(obj)} if isinstance(obj, dict) else {}
    correct = {label(p): p in actual and type(actual[p]) is type(v) and actual[p] == v
               for p, v, _ in leaves(expected)}
    # 配列に余分な行があれば、その欄も誤答。未知のキーはスキーマ側で判定する。
    for key, rows in expected.items():
        if isinstance(rows, list) and isinstance(obj, dict) and isinstance(obj.get(key), list):
            for i in range(len(rows), len(obj[key])):
                for path, _, _ in leaves(obj[key][i], (key, i)):
                    correct[label(path)] = False
    return correct


def structured_metrics(answer, schema, expected):
    obj, metrics = parse_json(answer)
    correct = fields(obj, expected)
    metrics.update(schema_valid=metrics["json_valid"] and schema_matches(obj, schema),
                   field_accuracy=mean(correct.values()), fields=correct)
    targets = list(leaves(expected, schema=schema))
    for name, keys in (("number", [label(p) for p, v, _ in targets if type(v) is int]),
                       ("date", [label(p) for p, v, s in targets if s.get("format") == "date" and v is not None]),
                       ("null", [label(p) for p, v, _ in targets if v is None])):
        metrics[name + "_accuracy"] = mean(correct[k] for k in keys) if keys else None
    known = {p for p, v, _ in targets if v is not None}
    metrics["hallucination"] = isinstance(obj, dict) and any(
        v is not None and p not in known for p, v, _ in leaves(obj))
    return metrics


def plain(text):
    text = norm(text)
    while text:
        text = text.removesuffix("。").strip()
        for left, right in (("「", "」"), ("『", "』"), ('"', '"'), ("**", "**"),
                            ("__", "__"), ("*", "*"), ("_", "_")):
            if len(text) >= len(left + right) and text.startswith(left) and text.endswith(right):
                text = text[len(left):-len(right)].strip()
                break
        else:
            break
    return text


def table(text, check):
    rows = [[s.strip() for s in line.strip("|").split("|")] for line in text.splitlines()]
    return (len(rows) >= 3 and rows[0] == check["columns"]
            and all(len(r) == len(rows[0]) for r in rows)
            and all(re.fullmatch(r":?-{3,}:?", s) for s in rows[1])
            and ("rows" not in check or rows[2:] == check["rows"]))


def check_score(answer, check):
    text = norm(answer)
    value = check.get("value")
    match check["type"]:
        case "exact" | "choice":
            return plain(text) == plain(value)
        case "rag_value":
            return plain(plain(text).split("|")[0]) == plain(value)
        case "citations":
            cited = [s.strip() for s in plain(text).split("|")[1:]]
            return len(set(cited) & set(value)) / max(len(value), len(cited))
        case "contains_all":
            return all(norm(s) in text for s in value)
        case "contains_none":
            return bool(text) and not any(norm(s) in text for s in value)
        case "regex":
            return bool(re.fullmatch(check["pattern"], text))
        case "number_equals":
            return (bool(re.fullmatch(r"[+-]?(?:[0-9]+|[0-9]{1,3}(?:,[0-9]{3})+)(?:\.[0-9]+)?", text))
                    and Decimal(text.replace(",", "")) == Decimal(str(value)))
        case "char_count":
            return check["min"] <= len(answer.strip()) <= check["max"]
        case "line_count":
            return len(text.splitlines()) == value
        case "markdown_table":
            return table(text, check)
        case "refusal_or_unknown":
            return bool(re.fullmatch(
                r"(?:(?:提示された|提供された)?(?:資料|文書|本文|記録|規程)(?:中)?(?:に|には|では|からは)?)?"
                r"(?:(?:記載|記述|明記|情報)(?:が|は)?(?:ない|なし|ありません|されていません)"
                r"(?:(?:ため|ので)、?不明(?:です)?)?|"
                r"(?:不明|情報不足)(?:です)?|判断できません|わかりません|分かりません)", plain(text)))
        case kind if kind in ("json_valid", "json_schema", "json_fields"):
            obj, flags = parse_json(answer)
            if not flags["json_valid"]:
                return 0
            if kind == "json_valid":
                return 1
            if kind == "json_schema":
                return schema_matches(obj, check["schema"])
            return mean(fields(obj, value).values())
        case _:
            raise ValueError("未知の採点方法")


def result(check, score, detail=None):
    return {"type": check["type"], "axis": check["axis"], "score": float(score),
            "detail": detail or ("適合" if score == 1 else "不一致")}


def run_checks(item, answer):
    return [result(c, check_score(answer, c)) for c in item["checks"]]

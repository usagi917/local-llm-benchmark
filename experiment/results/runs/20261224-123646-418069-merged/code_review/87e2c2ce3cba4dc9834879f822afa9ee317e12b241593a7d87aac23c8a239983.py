import csv
import io
import re

_INT_RE = re.compile(r"[+-]?[0-9]+")


def _to_text(data):
    """bytes なら utf-8-sig で復号し、先頭 BOM を取り除いた str を返す。"""
    if isinstance(data, (bytes, bytearray, memoryview)):
        data = bytes(data).decode("utf-8-sig")
    elif not isinstance(data, str):
        raise TypeError("text must be str or bytes")
    if data.startswith("\ufeff"):
        data = data[1:]
    return data


def by_name(text):
    """name,count の CSV 文字列（または bytes）から名前ごとの合計を返す。"""
    totals = {}
    rows = list(csv.reader(io.StringIO(_to_text(text), newline="")))

    if rows:
        head = [cell.strip().lower() for cell in rows[0]]
        if head == ["name", "count"]:
            rows.pop(0)

    for row in rows:
        if len(row) != 2:
            continue
        name = row[0].strip()
        if not name:
            continue
        raw = row[1].strip()
        if _INT_RE.fullmatch(raw) is None:
            continue
        totals[name] = totals.get(name, 0) + int(raw)

    return totals
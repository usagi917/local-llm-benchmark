import csv
import io
import re


def by_name(text):
    if isinstance(text, (bytes, bytearray)):
        text = bytes(text).decode("utf-8-sig")
    elif isinstance(text, str):
        if text.startswith("\ufeff"):
            text = text[1:]
    else:
        return {}

    result = {}
    pattern = re.compile(r"^[+-]?[0-9]+$")

    reader = csv.reader(io.StringIO(text))
    rows = iter(reader)
    try:
        next(rows)
    except StopIteration:
        return result

    for row in rows:
        if len(row) != 2:
            continue
        name = row[0].strip()
        count_text = row[1].strip()
        if not name:
            continue
        if not pattern.match(count_text):
            continue
        try:
            value = int(count_text, 10)
        except ValueError:
            continue
        result[name] = result.get(name, 0) + value

    return result
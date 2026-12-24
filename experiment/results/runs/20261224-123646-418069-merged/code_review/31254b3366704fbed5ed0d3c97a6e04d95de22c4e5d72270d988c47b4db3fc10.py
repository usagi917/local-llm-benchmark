import csv
import io
import re


def by_name(text):
    if isinstance(text, (bytes, bytearray)):
        try:
            text = bytes(text).decode("utf-8-sig")
        except UnicodeDecodeError:
            return {}
    if not isinstance(text, str):
        return {}

    if text.startswith("\ufeff"):
        text = text[1:]

    if not text.strip():
        return {}

    result = {}
    header_skipped = False
    count_pattern = re.compile(r"[+-]?[0-9]+\Z")

    reader = csv.reader(io.StringIO(text, newline=""))

    for row in reader:
        if not header_skipped:
            if not row:
                continue
            header_skipped = True
            continue

        if len(row) != 2:
            continue

        name = row[0].strip()
        count_text = row[1].strip()

        if not name:
            continue
        if not count_pattern.fullmatch(count_text):
            continue

        try:
            value = int(count_text)
        except ValueError:
            continue

        result[name] = result.get(name, 0) + value

    return result
def merge(spans):
    cleaned = []
    for span in spans:
        start, end = span
        if start < end:
            cleaned.append((start, end))
    cleaned.sort(key=lambda item: (item[0], item[1]))
    merged = []
    for start, end in cleaned:
        if merged and start <= merged[-1][1]:
            if end > merged[-1][1]:
                merged[-1] = (merged[-1][0], end)
        else:
            merged.append((start, end))
    return merged
def merge(spans):
    filtered = []
    fmt = None
    for span in spans:
        start, end = span
        if start >= end:
            continue
        if fmt is None:
            fmt = type(span)
        filtered.append((start, end))
    if not filtered:
        return []
    filtered.sort(key=lambda x: (x[0], x[1]))
    merged = []
    cur_start, cur_end = filtered[0]
    for start, end in filtered[1:]:
        if start <= cur_end:
            if end > cur_end:
                cur_end = end
        else:
            merged.append((cur_start, cur_end))
            cur_start, cur_end = start, end
    merged.append((cur_start, cur_end))
    if fmt is list:
        return [list(interval) for interval in merged]
    return merged
def merge(spans):
    spans = list(spans)
    pairs = [(start, end) for start, end in spans if start < end]
    if not pairs:
        return []

    as_list = False
    for item in spans:
        start, end = item
        if start < end:
            as_list = isinstance(item, list)
            break

    def make(start, end):
        return [start, end] if as_list else (start, end)

    pairs.sort(key=lambda pair: (pair[0], pair[1]))

    result = []
    cur_start, cur_end = pairs[0]
    for start, end in pairs[1:]:
        if start <= cur_end:
            if end > cur_end:
                cur_end = end
        else:
            result.append(make(cur_start, cur_end))
            cur_start, cur_end = start, end
    result.append(make(cur_start, cur_end))
    return result
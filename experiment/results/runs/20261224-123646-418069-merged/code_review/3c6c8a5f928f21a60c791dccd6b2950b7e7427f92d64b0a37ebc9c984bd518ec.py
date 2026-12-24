def merge(spans):
    valid = []
    for span in spans:
        start, end = span
        if start < end:
            valid.append((start, end, type(span)))

    valid.sort(key=lambda item: (item[0], item[1]))

    def make(typ, start, end):
        if typ is list:
            return [start, end]
        if typ is tuple:
            return (start, end)
        try:
            return typ((start, end))
        except Exception:
            return (start, end)

    result = []
    cur_start = None
    cur_end = None
    cur_type = None

    for start, end, typ in valid:
        if cur_start is None:
            cur_start, cur_end, cur_type = start, end, typ
        elif start <= cur_end:
            if end > cur_end:
                cur_end = end
        else:
            result.append(make(cur_type, cur_start, cur_end))
            cur_start, cur_end, cur_type = start, end, typ

    if cur_start is not None:
        result.append(make(cur_type, cur_start, cur_end))

    return result
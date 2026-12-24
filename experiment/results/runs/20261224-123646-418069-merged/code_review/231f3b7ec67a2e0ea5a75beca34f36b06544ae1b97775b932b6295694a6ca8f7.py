def merge(spans):
    valid = []
    for span in spans:
        start, end = span
        if start < end:
            valid.append((start, end, type(span)))

    valid.sort(key=lambda item: (item[0], item[1]))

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
            if cur_type in (list, tuple):
                result.append(cur_type(cur_start, cur_end))
            else:
                result.append((cur_start, cur_end))
            cur_start, cur_end, cur_type = start, end, typ

    if cur_start is not None:
        if cur_type in (list, tuple):
            result.append(cur_type(cur_start, cur_end))
        else:
            result.append((cur_start, cur_end))

    return result
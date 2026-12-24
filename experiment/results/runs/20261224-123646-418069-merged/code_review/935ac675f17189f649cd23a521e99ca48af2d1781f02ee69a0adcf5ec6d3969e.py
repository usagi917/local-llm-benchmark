def history(keys, changes):
    current = dict.fromkeys(keys, 0)
    out = []
    for k, x in changes:
        if k in current:
            value = current[k] + x
            if value < 0:
                value = 0
            current[k] = value
        out.append(dict(current))
    return out
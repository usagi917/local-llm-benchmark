def history(keys, changes):
    current = dict.fromkeys(keys, 0)
    out = []
    for k, x in changes:
        if k in current:
            current[k] = max(0, current[k] + x)
        out.append(dict(current))
    return out
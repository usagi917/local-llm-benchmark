def history(keys, changes):
    current = {k: 0 for k in keys}
    out = []
    for k, x in changes:
        if k in current:
            current[k] = max(0, current[k] + x)
        out.append(current.copy())
    return out
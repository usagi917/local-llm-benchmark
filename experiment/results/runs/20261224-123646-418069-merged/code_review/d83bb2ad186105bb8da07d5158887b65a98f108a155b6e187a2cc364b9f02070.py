def history(keys, changes):
    current = dict.fromkeys(keys, 0)
    out = []
    for k, x in changes:
        if k in current:
            current[k] += x
            if current[k] < 0:
                current[k] = 0
        out.append(current.copy())
    return out
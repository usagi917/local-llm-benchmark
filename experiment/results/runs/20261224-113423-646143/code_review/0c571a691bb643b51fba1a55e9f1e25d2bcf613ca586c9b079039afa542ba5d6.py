def history(keys, changes):
    current = {k: 0 for k in keys}
    out = []
    for k, x in changes:
        if k in current:
            current[k] += x
            if current[k] < 0:
                current[k] = 0
            out.append(current.copy())
        else:
            out.append(current.copy())
    return out
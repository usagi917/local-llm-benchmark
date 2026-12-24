def merge(spans):
    """半開区間 [start, end) の未整列リストを統合し、開始順のリストで返す。

    start >= end の区間は破棄する。重なり合う区間および端が接する区間
    (前の区間の終点 == 次の区間の始点) は連鎖的に統合される。
    """
    valid = sorted((start, end) for start, end in spans if start < end)

    merged = []
    for start, end in valid:
        if merged and start <= merged[-1][1]:
            if end > merged[-1][1]:
                merged[-1] = (merged[-1][0], end)
        else:
            merged.append((start, end))
    return merged
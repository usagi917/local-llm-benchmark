def merge(spans):
    """整数の半開区間 [start, end) の未整列リストを統合して返す。

    start >= end の区間は破棄し、重なる区間および端が接する区間
    (例: [1,3) と [3,5)) も連鎖的に統合する。返り値は開始点の昇順。
    """
    valid = [(int(s), int(e)) for s, e in spans if s < e]
    valid.sort()

    merged = []
    for start, end in valid:
        if merged and start <= merged[-1][1]:
            if end > merged[-1][1]:
                merged[-1][1] = end
        else:
            merged.append([start, end])
    return merged
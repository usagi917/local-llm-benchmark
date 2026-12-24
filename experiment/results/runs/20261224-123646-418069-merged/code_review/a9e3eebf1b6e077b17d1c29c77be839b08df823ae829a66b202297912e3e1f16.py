def merge(spans):
    # 始点 >= 終点の区間を除外し、開始順にソート
    sorted_spans = sorted([s for s in spans if s[0] < s[1]], key=lambda x: x[0])
    
    if not sorted_spans:
        return []
    
    merged = []
    for start, end in sorted_spans:
        # 前の区間と重なる、または端が接している場合（start <= 前の終点）
        if merged and start <= merged[-1][1]:
            merged[-1][1] = max(merged[-1][1], end)
        else:
            merged.append([start, end])
            
    return merged
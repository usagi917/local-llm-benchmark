def merge(spans):
    if not spans:
        return []
    
    # 始点ごとにソート（同じ始点なら終点でソート）
    sorted_spans = sorted((s[0], s[1]) for s in spans if s[0] < s[1])
    
    if not sorted_spans:
        return []
    
    merged = []
    curr_start, curr_end = sorted_spans[0]
    
    for i in range(1, len(sorted_spans)):
        next_start, next_end = sorted_spans[i]
        if next_start <= curr_end:
            curr_end = max(curr_end, next_end)
        else:
            merged.append([curr_start, curr_end])
            curr_start, curr_end = next_start, next_end
            
    merged.append([curr_start, curr_end])
    return merged
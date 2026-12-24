def merge(spans):
    valid_spans = sorted([s for s in spans if s[0] < s[1]], key=lambda x: x[0])
    
    if not valid_spans:
        return []
    
    merged = []
    curr_start, curr_end = valid_spans[0]
    
    for i in range(1, len(valid_spans)):
        next_start, next_end = valid_spans[i]
        if next_start <= curr_end:
            curr_end = max(curr_end, next_end)
        else:
            merged.append([curr_start, curr_end])
            curr_start, curr_end = next_start, next_end
            
    merged.append([curr_start, curr_end])
    return merged
def merge(spans):
    valid_spans = [s for s in spans if s[0] < s[1]]
    if not valid_spans:
        return []
    
    valid_spans.sort(key=lambda x: x[0])
    
    merged = []
    for start, end in valid_spans:
        if not merged or start > merged[-1][1]:
            merged.append([start, end])
        else:
            merged[-1][1] = max(merged[-1][1], end)
            
    return merged
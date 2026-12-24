import csv
import io

def by_name(text):
    result = {}
    if text.startswith('\ufeff'):
        text = text[1:]
    
    f = io.StringIO(text)
    reader = csv.reader(f, quotechar='"', delimiter=',', quoting=csv.QUOTE_MINIMAL)
    
    try:
        header = next(reader)
    except StopIteration:
        return result

    name_idx = -1
    count_idx = -1
    for i, col in enumerate(header):
        clean_col = col.strip()
        if clean_col == 'name':
            name_idx = i
        elif clean_col == 'count':
            count_idx = i
            
    if name_idx == -1 or count_idx == -1:
        return result

    for row in reader:
        if len(row) <= max(name_idx, count_idx):
            continue
            
        name_raw = row[name_idx].strip()
        count_raw = row[count_idx].strip()
        
        if not name_raw:
            continue
            
        try:
            count_val = int(count_raw)
            result[name_raw] = result.get(name_raw, 0) + count_val
        except ValueError:
            continue
            
    return result
import csv
import io

def by_name(text):
    result = {}
    f = io.StringIO(text)
    # csv.readerは標準で引用符内の改行・カンマ・二重引用符を処理する
    reader = csv.reader(f, quotechar='"', delimiter=',', quoting=csv.QUOTE_MINIMAL)
    
    try:
        header = next(reader)
    except StopIteration:
        return result

    # ヘッダーのインデックス特定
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
            # 符号付き十進整数としてパース
            count_val = int(count_raw)
            result[name_raw] = result.get(name_raw, 0) + count_val
        except ValueError:
            continue
            
    return result
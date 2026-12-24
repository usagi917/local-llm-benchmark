import collections

def order(deps):
    graph = collections.defaultdict(set)
    in_degree = collections.defaultdict(int)
    all_nodes = set()

    for task, dependencies in deps.items():
        all_nodes.add(task)
        for dep in dependencies:
            graph[dep].add(task)
            in_degree[task] += 1
            all_nodes.add(dep)
            if dep not in in_degree:
                in_degree[dep] = 0

    # 実行可能な作業（依存関係のないもの）を初期化
    # 辞書順最小を維持するため、ソートされたリストまたはヒープを使用
    # 標準ライブラリのみで効率的に扱うため、sortedなリストを管理
    ready = [node for node in all_nodes if in_degree[node] == 0]
    ready.sort()
    
    # 効率的な取り出しと挿入のため、実際にはリストをソートし続けるか
    # 常に最小を探すが、1万件規模なら sorted list + pop(0) は O(N)
    # 完全に O(log N) にするには heapq があるが、標準ライブラリの heapq は
    # 最小値の抽出には適している。
    import heapq
    heap = ready
    
    result = []
    processed_count = 0
    total_nodes = len(all_nodes)

    while heap:
        u = heapq.heappop(heap)
        result.append(u)
        processed_count += 1
        
        for v in graph[u]:
            in_degree[v] -= 1
            if in_degree[v] == 0:
                heapq.heappush(heap, v)

    if processed_count == total_nodes:
        return result
    else:
        return None
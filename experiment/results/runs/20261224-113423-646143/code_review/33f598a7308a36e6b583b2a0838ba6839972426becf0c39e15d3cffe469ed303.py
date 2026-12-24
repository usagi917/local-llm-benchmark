import collections
import heapq

def order(deps):
    graph = collections.defaultdict(list)
    in_degree = collections.defaultdict(int)
    all_nodes = set()

    for task, dependencies in deps.items():
        all_nodes.add(task)
        for dep in dependencies:
            graph[dep].append(task)
            in_degree[task] += 1
            all_nodes.add(dep)
    
    for node in all_nodes:
        if node not in in_degree:
            in_degree[node] = 0

    # 重複する依存を一本として扱うための処理
    # depsの値をsetに変換して再構築
    graph = collections.defaultdict(list)
    in_degree = collections.defaultdict(int)
    for task, dependencies in deps.items():
        all_nodes.add(task)
        unique_deps = set(dependencies)
        for dep in unique_deps:
            graph[dep].append(task)
            in_degree[task] += 1
            all_nodes.add(dep)
    
    for node in all_nodes:
        if node not in in_degree:
            in_degree[node] = 0

    heap = [node for node in all_nodes if in_degree[node] == 0]
    heapq.heapify(heap)
    
    result = []
    while heap:
        u = heapq.heappop(heap)
        result.append(u)
        for v in graph[u]:
            in_degree[v] -= 1
            if in_degree[v] == 0:
                heapq.heappush(heap, v)
                
    if len(result) == len(all_nodes):
        return result
    return None
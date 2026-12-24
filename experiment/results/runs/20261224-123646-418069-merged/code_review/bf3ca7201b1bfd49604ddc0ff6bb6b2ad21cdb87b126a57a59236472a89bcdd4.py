import heapq


def order(deps):
    nodes = set(deps.keys())
    for prereqs in deps.values():
        nodes.update(prereqs)

    adjacency = {node: [] for node in nodes}
    indegree = {node: 0 for node in nodes}

    for node, prereqs in deps.items():
        seen = set()
        for prereq in prereqs:
            if prereq in seen:
                continue
            seen.add(prereq)
            adjacency[prereq].append(node)
            indegree[node] += 1

    heap = [node for node, degree in indegree.items() if degree == 0]
    heapq.heapify(heap)

    result = []
    while heap:
        node = heapq.heappop(heap)
        result.append(node)
        for nxt in adjacency[node]:
            indegree[nxt] -= 1
            if indegree[nxt] == 0:
                heapq.heappush(heap, nxt)

    if len(result) != len(nodes):
        return None
    return result
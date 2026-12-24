import heapq


def order(deps):
    indegree = {}
    dependents = {}

    for node in deps:
        indegree[node] = 0

    for node, prereqs in deps.items():
        for prereq in set(prereqs):
            if prereq not in indegree:
                indegree[prereq] = 0
            indegree[node] += 1
            dependents.setdefault(prereq, []).append(node)

    heap = [node for node, degree in indegree.items() if degree == 0]
    heapq.heapify(heap)

    result = []
    while heap:
        node = heapq.heappop(heap)
        result.append(node)
        for dependent in dependents.get(node, ()):
            indegree[dependent] -= 1
            if indegree[dependent] == 0:
                heapq.heappush(heap, dependent)

    if len(result) != len(indegree):
        return None
    return result
import heapq
from typing import Dict, Iterable, List, Optional


def order(deps: Dict[str, Iterable[str]]) -> Optional[List[str]]:
    """先行必須作業の辞書から、辞書順最小のトポロジカル順序を求める。

    deps[作業名] はその作業より前に完了しなければならない作業名の集まり。
    値にしか現れない名前も作業として数える。依存の重複は無視し、
    循環が存在する場合は None を返す。
    計算量は O(V + E log V) で、実行可能作業の全件再走査は行わない。
    """
    successors: Dict[str, List[str]] = {}   # 先行 -> 後続
    remaining: Dict[str, int] = {}          # 後続ごとに残っている先行の数

    for task, prereqs in deps.items():
        successors.setdefault(task, [])
        remaining.setdefault(task, 0)
        seen = set()
        for pre in prereqs:
            if pre in seen:          # 重複依存は一本扱い
                continue
            seen.add(pre)
            successors.setdefault(pre, [])
            remaining.setdefault(pre, 0)
            successors[pre].append(task)
            remaining[task] += 1     # 自己依存も残数に入り、循環として検出される

    heap = [name for name, count in remaining.items() if count == 0]
    heapq.heapify(heap)

    result: List[str] = []
    while heap:
        task = heapq.heappop(heap)    # 実行可能中の辞書順最小
        result.append(task)
        for nxt in successors[task]:
            remaining[nxt] -= 1
            if remaining[nxt] == 0:
                heapq.heappush(heap, nxt)

    return result if len(result) == len(remaining) else None
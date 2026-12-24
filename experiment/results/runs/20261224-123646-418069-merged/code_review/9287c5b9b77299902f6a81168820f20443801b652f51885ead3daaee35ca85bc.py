def history(keys, changes):
    """keys の各キーについて、changes を順に適用した累積値のスナップショットを返す。

    - current は各キーごとに独立した累積値を 0 から開始して保持する
    - 未知のキーは無視するが、その行（現在の状態）は履歴に残す
    - 累積値が負になった場合は 0 に丸めてから次の変更へ進む
    - 初期状態の行は含めない
    """
    current = {k: 0 for k in keys}
    out = []

    for entry in changes:
        key, delta = entry
        if key in current:
            value = current[key] + delta
            if value < 0:
                value = 0
            current[key] = value
        # 各行は必ず独立した辞書として保存する（参照共有による同値化を防ぐ）
        out.append(dict(current))

    return out
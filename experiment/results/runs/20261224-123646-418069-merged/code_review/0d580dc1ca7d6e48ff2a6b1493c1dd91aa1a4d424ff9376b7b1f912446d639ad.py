def history(keys, changes):
    """文字列キー群の累積値を、変更のたびに行単位で記録する。

    - 各行は独立した辞書（その時点のスナップショット）として保存する。
    - 監視対象にないキーは無視するが、その行自体は記録に含む。
    - 負になった値は 0 に丸めてから次の変更へ進む。
    - 初期行（すべて 0）は記録しない。
    """
    current = dict.fromkeys(keys, 0)
    rows = []
    for key, delta in changes:
        if key in current:
            value = current[key] + delta
            current[key] = value if value > 0 else 0
        rows.append(dict(current))
    return rows
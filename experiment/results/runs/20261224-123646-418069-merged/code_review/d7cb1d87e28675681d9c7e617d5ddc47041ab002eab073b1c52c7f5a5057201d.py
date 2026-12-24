from datetime import date, timedelta


def shift(day, n, closed, opened):
    """起点日付から n 営業日先(または後)の営業日を YYYY-MM-DD で返す。

    - 月〜金は営業日。
    - closed に含まれる日は営業日ではない。
    - opened に含まれる日は closed  maupun 週末よりも優先して営業日。
    - n > 0 なら起点の翌日から数えて n 番目の営業日。
    - n < 0 なら起点の前日から数えて |n| 番目の営業日。
    - n == 0 なら起点を含む、それ以降で最初の営業日。
    - closed / opened に重複や順不同があっても問題ない。
    """
    if not isinstance(n, int) or isinstance(n, bool):
        raise TypeError("n は整数である必要があります")

    def _to_date(value):
        if isinstance(value, date):
            return value
        if isinstance(value, str):
            return date.fromisoformat(value.strip())
        raise TypeError("日付は date または 'YYYY-MM-DD' 形式の文字列で指定してください")

    def _to_iso(value):
        if isinstance(value, str):
            return value.strip()
        if isinstance(value, date):
            return value.isoformat()
        raise TypeError("日付は date または 'YYYY-MM-DD' 形式の文字列で指定してください")

    closed_set = {_to_iso(v) for v in (closed or ())}
    opened_set = {_to_iso(v) for v in (opened or ())}

    def is_business(d):
        key = d.isoformat()
        if key in opened_set:      # opened が最優先
            return True
        if key in closed_set:      # 次に closed が休み
            return False
        return d.weekday() < 5     # 平日のみ営業

    current = _to_date(day)

    if n == 0:
        while not is_business(current):
            current += timedelta(days=1)
        return current.isoformat()

    step = 1 if n > 0 else -1
    remaining = abs(n)
    current += timedelta(days=step)

    while True:
        if is_business(current):
            remaining -= 1
            if remaining == 0:
                break
        current += timedelta(days=step)

    return current.isoformat()
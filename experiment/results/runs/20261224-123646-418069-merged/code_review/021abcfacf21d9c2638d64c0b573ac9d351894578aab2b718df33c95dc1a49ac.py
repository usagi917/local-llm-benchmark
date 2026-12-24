from datetime import date, timedelta


def shift(day, n, closed, opened):
    start = date.fromisoformat(day)
    closed_set = set(closed) if closed else set()
    opened_set = set(opened) if opened else set()

    def is_business(d):
        iso = d.isoformat()
        if iso in opened_set:
            return True
        if iso in closed_set:
            return False
        return d.weekday() < 5

    if n == 0:
        d = start
        while not is_business(d):
            d += timedelta(days=1)
        return d.isoformat()

    step = timedelta(days=1 if n > 0 else -1)
    remaining = abs(n)
    d = start
    while remaining > 0:
        d += step
        if is_business(d):
            remaining -= 1
    return d.isoformat()
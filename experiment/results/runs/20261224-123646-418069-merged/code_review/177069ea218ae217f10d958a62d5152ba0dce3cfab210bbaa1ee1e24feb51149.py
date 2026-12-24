from datetime import date, timedelta


def shift(day, n, closed=None, opened=None):
    current = date.fromisoformat(day)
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
        while not is_business(current):
            current += timedelta(days=1)
        return current.isoformat()

    step = timedelta(days=1) if n > 0 else timedelta(days=-1)
    remaining = abs(n)
    while True:
        current += step
        if is_business(current):
            remaining -= 1
            if remaining == 0:
                return current.isoformat()
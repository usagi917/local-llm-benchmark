from datetime import datetime, timedelta

def shift(day, n, closed, opened):
    start_date = datetime.strptime(day, "%Y-%m-%d")
    
    def is_business_day(date):
        date_str = date.strftime("%Y-%m-%d")
        if date_str in opened:
            return True
        if date_str in closed:
            return False
        return date.weekday() < 5

    if n == 0:
        current = start_date + timedelta(days=1)
        while not is_business_day(current):
            current += timedelta(days=1)
        return current.strftime("%Y-%m-%d")

    if n > 0:
        count = 0
        current = start_date + timedelta(days=1)
        while True:
            if is_business_day(current):
                count += 1
                if count == n:
                    return current.strftime("%Y-%m-%d")
            current += timedelta(days=1)
    else:
        count = 0
        target_count = abs(n)
        current = start_date
        while True:
            current -= timedelta(days=1)
            if is_business_day(current):
                count += 1
                if count == target_count:
                    return current.strftime("%Y-%m-%d")
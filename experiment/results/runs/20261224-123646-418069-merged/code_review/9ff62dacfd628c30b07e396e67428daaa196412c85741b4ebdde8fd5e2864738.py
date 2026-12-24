def fee(prices, member, coupon):
    rate = 9 if member else 10
    base = sum(max(0, p) * rate // 10 for p in prices)
    v = max(0, base - coupon)
    return v + (300 if 0 < v < 2000 else 0)
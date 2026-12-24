def fee(prices, member, coupon):
    if member:
        v = max(0, sum(max(0, p) * 9 // 10 for p in prices) - coupon)
    else:
        v = max(0, sum(max(0, p) for p in prices) - coupon)
    return v + (300 if 0 < v < 2000 else 0)
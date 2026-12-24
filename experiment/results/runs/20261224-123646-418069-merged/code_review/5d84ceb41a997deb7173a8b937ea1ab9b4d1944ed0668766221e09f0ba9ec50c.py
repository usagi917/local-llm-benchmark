def fee(prices, member, coupon):
    subtotal = sum(
        max(0, p) * 9 // 10 if member else max(0, p)
        for p in prices
    )
    v = max(0, subtotal - coupon)
    return v + (300 if 0 < v < 2000 else 0)
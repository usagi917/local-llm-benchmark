SELECT team, amount, rn AS "rank", cum_amount, total_amount
FROM (
    SELECT
        team,
        amount,
        ROW_NUMBER() OVER (PARTITION BY team ORDER BY amount DESC) AS rn,
        SUM(amount) OVER (PARTITION BY team ORDER BY amount DESC ROWS BETWEEN UNBOUNDED PRECEDING AND CURRENT ROW) AS cum_amount,
        SUM(amount) OVER (PARTITION BY team) AS total_amount
    FROM (
        SELECT DISTINCT team, amount
        FROM sales
        WHERE amount IS NOT NULL
    )
)
WHERE rn <= 2
ORDER BY team ASC, rn ASC;
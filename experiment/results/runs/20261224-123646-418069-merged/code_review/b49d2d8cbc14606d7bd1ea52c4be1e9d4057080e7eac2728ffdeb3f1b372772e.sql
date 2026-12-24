WITH deduped AS (
  SELECT DISTINCT team, amount
  FROM sales
  WHERE amount IS NOT NULL
),
ranked AS (
  SELECT
    team,
    amount,
    ROW_NUMBER() OVER (PARTITION BY team ORDER BY amount DESC) AS rank,
    SUM(amount) OVER (PARTITION BY team ORDER BY amount DESC ROWS BETWEEN UNBOUNDED PRECEDING AND CURRENT ROW) AS cumulative_sum,
    SUM(amount) OVER (PARTITION BY team) AS total_sum
  FROM deduped
)
SELECT team, amount, rank, cumulative_sum, total_sum
FROM ranked
WHERE rank <= 2
ORDER BY team ASC, rank ASC;
SELECT
  team,
  amount,
  rank,
  running_total,
  total_sum
FROM (
  SELECT
    team,
    amount,
    RANK() OVER (PARTITION BY team ORDER BY amount DESC) AS rank,
    SUM(amount) OVER (PARTITION BY team ORDER BY amount DESC) AS running_total,
    SUM(amount) OVER (PARTITION BY team) AS total_sum
  FROM (
    SELECT DISTINCT team, amount
    FROM sales
    WHERE amount IS NOT NULL
  )
)
WHERE rank <= 2
ORDER BY team, rank;
SELECT
  team,
  amount,
  rank_val,
  SUM(amount) OVER (PARTITION BY team ORDER BY amount DESC) AS running_total,
  SUM(amount) OVER (PARTITION BY team) AS total_team_sum
FROM (
  SELECT
    team,
    amount,
    RANK() OVER (PARTITION BY team ORDER BY amount DESC) as rank_val
  FROM sales
  WHERE amount IS NOT NULL
  GROUP BY team, amount
) AS ranked_sales
WHERE rank_val <= 2
ORDER BY team ASC, rank_val ASC;